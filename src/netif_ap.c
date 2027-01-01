#include "netif_ap.h"
#include "settings.h"

#include "esp_wifi.h"
#include "esp_netif.h"
#include "esp_event.h"
#include "esp_log.h"

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/semphr.h"

#include <string.h>
#include <stdio.h>
#include <stdlib.h>     /* calloc / free / qsort（扫描结果临时缓冲） */

static const char *TAG = "netif_ap";

/* STA 单个网络的等待上限。路由器重启/弱信号时留足余量，但也不能太久，
   否则列表里 3 个网络要等 36 s。 */
#define STA_CONNECT_TIMEOUT_MS 12000
/* 全部网络都失败后的退避重试间隔。 */
#define STA_RETRY_BACKOFF_MS   15000

static esp_netif_t *s_sta = NULL;

/* ---- STA 运行态 ----
   s_sta_up / s_sta_result 由事件回调写、连接任务与 HTTP 读；
   bool/int 的读写在本平台是原子的，最坏情况读到上一拍的值，不影响正确性。 */
static volatile bool s_sta_up   = false;
static volatile int  s_sta_result = 0;      /* 1 = 已拿到 IP，0 = 失败 */
static volatile int  s_try_idx  = -1;       /* 正在尝试的列表下标，-1 = 空闲 */
static volatile int  s_last_reason = 0;     /* 最近一次断开原因（wifi_err_reason_t），页面用来提示 */
static char s_sta_ssid[SETT_SSID_MAX];
static char s_sta_ip[16];
static bool s_task_started = false;
static TaskHandle_t s_sta_task = NULL;      /* 连接任务句柄，用于提前唤醒 */
static SemaphoreHandle_t s_sta_done = NULL; /* 二值信号量：事件 → 连接任务 */

/* ---------------- 事件 ---------------- */

static void wifi_event_handler(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    (void)arg;

    if (base == WIFI_EVENT) {
        if (id == WIFI_EVENT_STA_DISCONNECTED) {
            wifi_event_sta_disconnected_t *e = (wifi_event_sta_disconnected_t *)data;
            ESP_LOGW(TAG, "sta: disconnected (reason %d)", e->reason);
            s_last_reason = (int)e->reason;
            s_sta_up = false;
            s_sta_ip[0] = '\0';
            s_sta_result = 0;
            if (s_sta_done) xSemaphoreGive(s_sta_done);
            return;
        }
        return;
    }

    if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        ip_event_got_ip_t *e = (ip_event_got_ip_t *)data;
        snprintf(s_sta_ip, sizeof(s_sta_ip), IPSTR, IP2STR(&e->ip_info.ip));

        wifi_ap_record_t ap;
        if (esp_wifi_sta_get_ap_info(&ap) == ESP_OK)
            strlcpy(s_sta_ssid, (const char *)ap.ssid, sizeof(s_sta_ssid));

        s_sta_up = true;
        s_sta_result = 1;

        uint8_t primary = 0;
        wifi_second_chan_t second = WIFI_SECOND_CHAN_NONE;
        esp_wifi_get_channel(&primary, &second);
        ESP_LOGI(TAG, "sta: got ip %s on '%s' (ch %u)", s_sta_ip, s_sta_ssid, primary);

        if (s_sta_done) xSemaphoreGive(s_sta_done);
        return;
    }
}

/* ---------------- STA 连接任务 ---------------- */

static bool sta_try_all(void)
{
    int n = settings_wifi_count();
    if (n <= 0) return false;

    /* 上次成功的优先试：唤醒场景下大概率第一个就命中。 */
    int start = settings_get()->wifi_last;
    if (start < 0 || start >= n) start = 0;

    for (int k = 0; k < n; k++) {
        if (s_sta_up) return true;

        int idx = (start + k) % n;
        const sett_wifi_t *w = settings_wifi_at(idx);
        if (!w || !w->ssid[0]) continue;

        wifi_config_t sc = { 0 };
        strlcpy((char *)sc.sta.ssid, w->ssid, sizeof(sc.sta.ssid));
        strlcpy((char *)sc.sta.password, w->pass, sizeof(sc.sta.password));
        /* threshold = OPEN：允许连接开放网络与 WEP/WPA 老加密。
           安全性由上游决定，这里放宽以提高兼容性（NAS/老旧路由器场景）。 */
        sc.sta.threshold.authmode = WIFI_AUTH_OPEN;
        sc.sta.pmf_cfg.capable  = true;
        sc.sta.pmf_cfg.required = false;

        esp_err_t e = esp_wifi_set_config(WIFI_IF_STA, &sc);
        if (e != ESP_OK) {
            ESP_LOGW(TAG, "sta: set_config failed: %s", esp_err_to_name(e));
            continue;
        }

        s_try_idx = idx;
        s_sta_result = 0;
        xSemaphoreTake(s_sta_done, 0);      /* 清掉上一轮残留的信号 */

        ESP_LOGI(TAG, "sta: trying '%s' (%d/%d)", w->ssid, k + 1, n);
        e = esp_wifi_connect();
        if (e != ESP_OK) {
            ESP_LOGW(TAG, "sta: connect() failed: %s", esp_err_to_name(e));
            continue;
        }

        if (xSemaphoreTake(s_sta_done, pdMS_TO_TICKS(STA_CONNECT_TIMEOUT_MS)) == pdTRUE &&
            s_sta_result) {
            settings_wifi_mark_ok(idx);
            s_try_idx = -1;
            ESP_LOGI(TAG, "sta: connected to '%s' (%s)", w->ssid, s_sta_ip);
            return true;
        }

        ESP_LOGW(TAG, "sta: '%s' failed or timeout, trying next", w->ssid);
        esp_wifi_disconnect();
        vTaskDelay(pdMS_TO_TICKS(300));
    }

    s_try_idx = -1;
    return false;
}

static void sta_task(void *arg)
{
    (void)arg;
    s_sta_task = xTaskGetCurrentTaskHandle();
    int fails = 0;

    for (;;) {
        const moink_settings_t *s = settings_get();

        if (!s->net_on || settings_wifi_count() == 0) {
            /* 用通知等待而不是死等：页面改设置后 netif_sta_reconnect() 能立刻叫醒。 */
            ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(2000));
            continue;
        }
        if (s_sta_up) {
            ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(1000));
            continue;
        }

        if (!sta_try_all()) {
            fails++;
            ESP_LOGW(TAG, "sta: all %d network(s) failed (round %d), retry in %d s",
                     settings_wifi_count(), fails, STA_RETRY_BACKOFF_MS / 1000);

            /* 连续两轮全失败 → 把 WiFi 栈整个重启一次。
               现场表现是「一直卡在正在连接第 1 个网络，然后失败」：
               射频/驱动停在半连接状态时，单纯 esp_wifi_connect() 救不回来，
               只有 stop/start 能清干净（连接逻辑本身没问题）。 */
            if (fails >= 2) {
                ESP_LOGW(TAG, "sta: restarting wifi stack");
                esp_wifi_disconnect();
                esp_wifi_stop();
                vTaskDelay(pdMS_TO_TICKS(300));
                /* 只恢复共享 STA 驱动，不重新创建热点或门户。 */
                esp_err_t err = esp_wifi_start();
                if (err != ESP_OK) {
                    ESP_LOGE(TAG, "sta: wifi restart failed: %s", esp_err_to_name(err));
                } else {
                    netif_ap_apply_tx_power();
                }
                fails = 0;
            }
            ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(STA_RETRY_BACKOFF_MS));
        } else {
            fails = 0;
        }
    }
}

/* ---------------- 对外 API ---------------- */

void netif_ap_apply_tx_power(void)
{
    /* esp_wifi_set_max_tx_power 单位 0.25dBm：高 18dBm=72 / 中 10dBm=40 /
       低 8.5dBm=34。低档针对天线阻抗失配批次——反射失真随功率升高而加重，
       社区实测降功率反而改善连接（FB-001）。phy 层上限已在 sdkconfig 收到 18。 */
    static const int PWR_QDBM[] = { 72, 40, 34 };
    const moink_settings_t *s = settings_get();
    uint8_t lvl = s->wifi_pwr;
    if (lvl > SETT_WIFI_PWR_LOW) lvl = SETT_WIFI_PWR_HIGH;

    esp_err_t err = esp_wifi_set_max_tx_power((int8_t)PWR_QDBM[lvl]);
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "set_max_tx_power(%d) failed: %s", PWR_QDBM[lvl], esp_err_to_name(err));
        return;
    }
    int8_t actual = 0;
    if (esp_wifi_get_max_tx_power(&actual) == ESP_OK)
        ESP_LOGI(TAG, "wifi tx power level %u (%d qdBm, actual %d)", lvl, PWR_QDBM[lvl], (int)actual);
}

void netif_sta_init(void)
{
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());

    /* 保留共享 STA 初始化与事件链；不创建 AP 网卡，也不启动 DHCP 门户。 */
    s_sta = esp_netif_create_default_wifi_sta();
    configASSERT(s_sta);

    ESP_ERROR_CHECK(esp_event_handler_instance_register(
        WIFI_EVENT, ESP_EVENT_ANY_ID, &wifi_event_handler, NULL, NULL));
    ESP_ERROR_CHECK(esp_event_handler_instance_register(
        IP_EVENT, IP_EVENT_STA_GOT_IP, &wifi_event_handler, NULL, NULL));

    s_sta_done = xSemaphoreCreateBinary();
    configASSERT(s_sta_done);

    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&cfg));
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));

    ESP_ERROR_CHECK(esp_wifi_start());
    netif_ap_apply_tx_power();
}

void netif_ap_apply(void)
{
    /* 旧 Web 尚待下一轮退出；暂留兼容符号，但绝不恢复已停用的热点。 */
    ESP_LOGE(TAG, "AP retired; settings not applied");
}

int netif_ap_client_count(void)
{
    return 0;
}

const char *netif_ap_ssid(void) { return ""; }

/* ---------------- STA 对外 API ---------------- */

void netif_sta_start(void)
{
    if (s_task_started) return;
    s_task_started = true;
    /* 栈 3.5 KB：里面只有 esp_wifi_* 调用与日志，不解析协议。 */
    if (xTaskCreate(sta_task, "sta_conn", 3584, NULL, 4, NULL) != pdPASS) {
        s_task_started = false;
        ESP_LOGE(TAG, "create sta task failed");
    }
}

void netif_sta_reconnect(void)
{
    ESP_LOGI(TAG, "sta: reconnect requested");
    if (s_sta_up) esp_wifi_disconnect();   /* 触发 DISCONNECTED → 任务重新尝试 */
    if (s_sta_task) xTaskNotifyGive(s_sta_task);   /* 从退避等待里立刻醒来 */
}

bool netif_sta_connected(void) { return s_sta_up; }
int  netif_sta_reason(void)    { return s_last_reason; }

const char *netif_sta_ssid(void) { return s_sta_up ? s_sta_ssid : ""; }
const char *netif_sta_ip(void)   { return s_sta_up ? s_sta_ip   : ""; }
int netif_sta_trying(void)       { return s_try_idx; }
bool netif_napt_active(void)     { return false; }

int netif_sta_rssi(void)
{
    if (!s_sta_up) return 0;
    wifi_ap_record_t ap;
    if (esp_wifi_sta_get_ap_info(&ap) == ESP_OK) return ap.rssi;
    return 0;
}

void netif_napt_refresh(void)
{
    ESP_LOGE(TAG, "NAPT retired; forwarding remains disabled");
}

bool netif_upstream_dns(uint32_t *ip_be)
{
    if (!ip_be || !s_sta || !s_sta_up) return false;

    esp_netif_dns_info_t up = { 0 };
    if (esp_netif_get_dns_info(s_sta, ESP_NETIF_DNS_MAIN, &up) != ESP_OK) return false;
    if (up.ip.type != ESP_IPADDR_TYPE_V4) return false;
    if (up.ip.u_addr.ip4.addr == 0) return false;

    *ip_be = up.ip.u_addr.ip4.addr;
    return true;
}

void netif_shutdown_before_sleep(void)
{
    /* 本轮不改电源调用链；NAPT 已退出，无转发状态需要撤销。 */
}

/* ---------------- 扫描附近 AP（配网用） ----------------
 *
 * 只在用户点「扫描」时调用一次。为什么不做定时扫描：扫描要逐信道跳，
 * 射频逐信道跳转时，已连的 STA 可能瞬断，由连接任务重连。
 *
 * 内存：wifi_ap_record_t 约 112 B/条，最多取 32 条 ⇒ 3.6 KB 临时堆，
 * 扫完立刻释放；不占静态 RAM，也不放在 httpd 的 4 KB 栈上。
 */
#define SCAN_MAX_REC 32

static int cmp_rssi_desc(const void *a, const void *b)
{
    const netif_scan_t *x = (const netif_scan_t *)a;
    const netif_scan_t *y = (const netif_scan_t *)b;
    return (int)y->rssi - (int)x->rssi;      /* 强信号在前 */
}

int netif_sta_scan(netif_scan_t *out, int max)
{
    if (!out || max <= 0) return -1;

    wifi_scan_config_t cfg = { 0 };
    cfg.ssid        = NULL;
    cfg.bssid       = NULL;
    cfg.channel     = 0;                     /* 0 = 全信道 */
    cfg.show_hidden = false;                 /* 隐藏 SSID 无法选中，不列 */
    cfg.scan_type   = WIFI_SCAN_TYPE_ACTIVE;
    cfg.scan_time.active.min = 80;           /* ms/信道：13 信道约 1.0~1.6 s */
    cfg.scan_time.active.max = 120;

    esp_err_t e = esp_wifi_scan_start(&cfg, true);   /* true = 阻塞到扫完 */
    if (e != ESP_OK) {
        ESP_LOGW(TAG, "scan start failed: %s", esp_err_to_name(e));
        return -2;
    }

    uint16_t n = 0;
    if (esp_wifi_scan_get_ap_num(&n) != ESP_OK || n == 0) {
        esp_wifi_clear_ap_list();
        return 0;
    }
    if (n > SCAN_MAX_REC) n = SCAN_MAX_REC;

    wifi_ap_record_t *rec = calloc(n, sizeof(wifi_ap_record_t));
    if (!rec) {
        esp_wifi_clear_ap_list();
        return -3;
    }

    uint16_t got = n;
    e = esp_wifi_scan_get_ap_records(&got, rec);
    esp_wifi_clear_ap_list();                /* 释放驱动内部列表 */
    if (e != ESP_OK) {
        free(rec);
        return -3;
    }

    int cnt = 0;
    for (int i = 0; i < (int)got && cnt < max; i++) {
        const char *ssid = (const char *)rec[i].ssid;
        if (!ssid[0]) continue;                       /* 空 SSID（隐藏网络） */

        /* 同一 SSID 可能有多个 AP（mesh / 双频同名），只留最强的那条。 */
        int dup = -1;
        for (int k = 0; k < cnt; k++) {
            if (strcmp(out[k].ssid, ssid) == 0) { dup = k; break; }
        }
        if (dup >= 0) {
            if (rec[i].rssi > out[dup].rssi) out[dup].rssi = rec[i].rssi;
            continue;
        }

        strlcpy(out[cnt].ssid, ssid, sizeof(out[cnt].ssid));
        out[cnt].rssi = rec[i].rssi;
        out[cnt].lock = (rec[i].authmode != WIFI_AUTH_OPEN) ? 1 : 0;
        cnt++;
    }

    free(rec);
    qsort(out, (size_t)cnt, sizeof(netif_scan_t), cmp_rssi_desc);

    ESP_LOGI(TAG, "scan: %u ap(s), %d listed", (unsigned)got, cnt);
    return cnt;
}
