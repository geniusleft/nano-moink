#include "local_rule.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "esp_err.h"
#define LOG_LOCAL_LEVEL ESP_LOG_WARN
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "store.h"
#include "frame.h"

#define MINUTE_US INT64_C(60000000)
#define NOTIFY_US INT64_C(1000000)

static const char *TAG = "local_rule";
static const struct {
    const char *title;
    const char *cron;
    const char *type;
    const char *task_name;
    const char *task_params;
} s_rule = {"local-rotate-1", "* *", "local", "rotate_wallpapers", ""};

static TaskHandle_t s_worker;
static esp_timer_handle_t s_timer;
static int s_cron_minute, s_cron_hour;
static uint64_t s_last_minute;
static int s_cursor;

static bool cron_field(const char **input, int limit, int *value)
{
    const char *p = *input;
    int result = 0;
    if (*p == '*') {
        result = -1;
        p++;
    } else {
        if (*p < '0' || *p > '9') return false;
        while (*p >= '0' && *p <= '9') {
            result = result * 10 + (*p++ - '0');
            if (result > limit) return false;
        }
    }
    *input = p;
    *value = result;
    return true;
}

static bool cron_parse(const char *input, int *minute, int *hour)
{
    if (!input) return false;
    while (*input == ' ' || *input == '\t') input++;
    int m, h;
    if (!cron_field(&input, 59, &m) || (*input != ' ' && *input != '\t'))
        return false;
    while (*input == ' ' || *input == '\t') input++;
    if (!cron_field(&input, 23, &h)) return false;
    while (*input == ' ' || *input == '\t') input++;
    if (*input != '\0') return false;
    *minute = m;
    *hour = h;
    return true;
}

static bool minute_due(uint64_t minute)
{
    if (minute <= s_last_minute) return false;
    /* 首图成功后以当时分钟封住启动门；执行前即标已尝试，失败也不在同分钟重试。
       分钟键来自本次上电的单调微秒，不使用未校准time(NULL)冒充现实时间。 */
    s_last_minute = minute;
    return (s_cron_minute < 0 || s_cron_minute == (int)(minute % 60u)) &&
           (s_cron_hour < 0 || s_cron_hour == (int)((minute / 60u) % 24u));
}

static int execute_rule(void)
{
    uint8_t valid = 0;
    /* 每次有限重扫复用只读原CRC/洞映射及已有mutex，不调用自愈写入的store_init。
       本入口及首图之后没有图库写消费者，扫描结束先释放store锁，再取frame锁。 */
    const store_boot_result_t found = store_rotate_discover(&valid);
    if (found == STORE_BOOT_ERROR) return ESP_FAIL;
    if (found == STORE_BOOT_EMPTY || !valid) return ESP_ERR_NOT_FOUND;

    for (unsigned step = 1; step <= STORE_SLOT_MAX; step++) {
        const int slot = (s_cursor + (int)step) % (int)STORE_SLOT_MAX;
        if (!(valid & (1u << slot))) continue;
        /* 单候选也显示原图以去掉首图白条；空库不补默认。
           驱动及面板收尾都成功才推进RAM游标，任一失败本分钟不换候选/不补刷。 */
        if (frame_display_rotate_slot(slot) != 0) return ESP_FAIL;
        s_cursor = slot;
        return ESP_OK;
    }
    return ESP_ERR_NOT_FOUND;
}

static void worker(void *arg)
{
    (void)arg;
    for (;;) {
        ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
        /* catchup_once：忙时通知只留一个位，恢复后最多尝试当前分钟一次。
           不遍历遗漏分钟、不积累刷屏队列；同分钟的后续通知由分钟门丢弃。 */
        const uint64_t minute = (uint64_t)(esp_timer_get_time() / MINUTE_US);
        if (!minute_due(minute)) continue;
        const int result = execute_rule();
        if (result != ESP_OK)
            ESP_LOGE(TAG, "rule %s (%s/%s) failed: %s",
                     s_rule.title, s_rule.type, s_rule.task_name, esp_err_to_name(result));
    }
}

static void timer_notify(void *arg)
{
    /* ESP_TIMER_TASK回调只置通知位，不读图、不刷屏，也不递增无界通知计数。 */
    xTaskNotify((TaskHandle_t)arg, 1u, eSetBits);
}

int local_rule_start(int displayed_slot)
{
    if (s_worker || s_timer) {
        ESP_LOGE(TAG, "local rule already initialized");
        return -1;
    }
    if (displayed_slot < -1 || displayed_slot >= (int)STORE_SLOT_MAX) {
        ESP_LOGE(TAG, "local rule initial slot out of range: %d", displayed_slot);
        return -1;
    }
    if (!cron_parse(s_rule.cron, &s_cron_minute, &s_cron_hour)) {
        ESP_LOGE(TAG, "rule %s invalid cron: %s", s_rule.title, s_rule.cron);
        return -1;
    }
    s_last_minute = (uint64_t)(esp_timer_get_time() / MINUTE_US);
    s_cursor = displayed_slot;
    if (xTaskCreate(worker, "local_rule", 3072, NULL, 5, &s_worker) != pdPASS) {
        ESP_LOGE(TAG, "local rule worker creation failed");
        return -1;
    }
    const esp_timer_create_args_t args = {
        .callback = timer_notify,
        .arg = s_worker,
        .dispatch_method = ESP_TIMER_TASK,
        .name = "local_rule",
        .skip_unhandled_events = true,
    };
    esp_err_t err = esp_timer_create(&args, &s_timer);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "local rule timer creation failed: %s", esp_err_to_name(err));
        goto failed;
    }
    /* 每秒通知只用于发现分钟边界（最多约1秒延迟），不表示每秒执行规则。 */
    err = esp_timer_start_periodic(s_timer, NOTIFY_US);
    if (err == ESP_OK) return 0;
    ESP_LOGE(TAG, "local rule timer start failed: %s", esp_err_to_name(err));
failed:
    if (s_timer) {
        err = esp_timer_delete(s_timer);
        if (err == ESP_OK) s_timer = NULL;
        else ESP_LOGE(TAG, "local rule timer cleanup failed: %s", esp_err_to_name(err));
    }
    vTaskDelete(s_worker);
    s_worker = NULL;
    return -1;
}
