#ifndef MOINK_NETIF_AP_H
#define MOINK_NETIF_AP_H

#include <stdbool.h>
#include "esp_err.h"
#include "settings.h"   /* SETT_SSID_MAX（扫描结果的 SSID 缓冲） */

/*
 * 网络层：保留已有 STA（设备连上游 WiFi），AP / 门户 / NAPT 已退出。
 * 文件名暂留以避免扩散共享依赖改动，后续联网任务再决定归属。
 *
 * STA 侧：
 *   - 设备记住最多 SETT_WIFI_MAX 个上游 WiFi，唤醒/开机后按
 *     「上次成功的优先，其余按保存顺序」依次尝试，任一成功即停；
 *   - 全部失败则记录原因并退避重试，不启动热点或转发。
 */

/* 初始化共享 netif + 事件循环 + WiFi（STA 模式），不创建 AP 网卡。
 * STA 不会自动开始，需再调 netif_sta_start()。 */
void netif_sta_init(void);

/* 旧 Web 兼容入口：仅记录热点已退出，不应用热点设置。 */
void netif_ap_apply(void);

/* 按当前设置的功率档位调整发射功率（高 18dBm / 中 10dBm / 低 8.5dBm）。
 * 启动时与页面改档后调用，幂等。 */
void netif_ap_apply_tx_power(void);

/* 旧 Web 兼容查询：热点客户端数恒为 0。 */
int netif_ap_client_count(void);

/* 旧 Web 兼容查询：热点 SSID 恒为空串。 */
const char *netif_ap_ssid(void);

/* ---------------- STA（R1.3.5） ---------------- */

/* 启动 STA 连接任务。幂等：重复调用只保证任务存在。 */
void netif_sta_start(void);

/* 设置变更后重新尝试连接（会先断开当前连接）。 */
void netif_sta_reconnect(void);

/* 已连上且拿到 IP。 */
bool netif_sta_connected(void);
/* 最近一次断开原因（wifi_err_reason_t，0 = 还没断过） */
int  netif_sta_reason(void);

/* 当前连接的 SSID；未连上返回空串。 */
const char *netif_sta_ssid(void);

/* 点分十进制 IP；未连上返回空串。 */
const char *netif_sta_ip(void);

/* 信号强度 dBm；未连上返回 0。 */
int netif_sta_rssi(void);

/* 当前正尝试的第几个网络（-1 = 未在尝试），供页面显示进度。 */
int netif_sta_trying(void);

/* 旧 Web 兼容查询：NAPT 已退出，恒为 false。 */
bool netif_napt_active(void);

/* 旧 Web 兼容入口：仅记录 NAPT 已退出，不启用转发。 */
void netif_napt_refresh(void);

/* 上游 DNS（网络字节序 IPv4）。未联网返回 false；保留 STA 查询底座。 */
bool netif_upstream_dns(uint32_t *ip_be);

/* 电源兼容入口：NAPT 已退出，无转发状态需要撤销；深睡路径留待后续轮次。 */
void netif_shutdown_before_sleep(void);

/* ---------------- 扫描附近 AP（R1.3.5 配网用） ---------------- */

/* 一条扫描结果。SSID 已按「同 SSID 取最强信号」去重。 */
typedef struct {
    char    ssid[SETT_SSID_MAX];   /* 33 字节 */
    int8_t  rssi;
    uint8_t lock;                  /* 1 = 加密网络，需要密码 */
} netif_scan_t;

/* 主动扫描 2.4G 全信道，结果按 RSSI 降序写入 out（最多 max 条）。
 * 返回条数；0 = 没扫到；<0 = 失败（-1 参数错，-2 扫描启动失败，-3 内存不足）。
 *
 * ★ 阻塞约 1~2 s：httpd 工作线程会等在这里，页面需显示加载态。
 * ★ 扫描期间射频要逐信道跳，已连的 STA 可能瞬断，由 sta_task 自动重连。
 *   因此只在用户手动点「扫描」时调用，不做定时扫描。 */
int netif_sta_scan(netif_scan_t *out, int max);

#endif /* MOINK_NETIF_AP_H */
