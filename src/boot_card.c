#include "boot_card.h"

#include <stdio.h>
#include <time.h>

#include "esp_log.h"
#include "esp_mac.h"
#include "display_driver.h"
#include "manual_canvas.h"

static const char *TAG = "boot_card";
static manual_canvas_t s_canvas;
static char s_id[9];
static char s_time[20];

static void draw_strip(int32_t y0, int32_t rows)
{
    manual_canvas_clip_rows(&s_canvas, y0, rows);
    manual_canvas_clear(&s_canvas, MANUAL_COLOR_WHITE);
    manual_canvas_text(&s_canvas, 48, 196, "started", MANUAL_COLOR_BLACK, 1);
    manual_canvas_text(&s_canvas, 48, 292, s_id, MANUAL_COLOR_BLACK, 1);
    manual_canvas_text(&s_canvas, 48, 388, "Device time:", MANUAL_COLOR_BLACK, 1);
    manual_canvas_text(&s_canvas, 48, 444, s_time, MANUAL_COLOR_BLACK, 1);
}

int boot_card_show(void)
{
    uint8_t chip_id[6];
    esp_err_t err = esp_efuse_mac_get_default(chip_id);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "chip ID read failed: %s", esp_err_to_name(err));
        return -1;
    }
    /* 出厂身份只读一次：两遍条带重绘共用同一ID，不受STA地址或网络状态影响。
       末四位按owner规则显示，不承诺截断后的ID在所有设备间全局唯一。 */
    int n = snprintf(s_id, sizeof(s_id), "ID: %02X%02X",
                     (unsigned)chip_id[4], (unsigned)chip_id[5]);
    if (n != (int)sizeof(s_id) - 1 ||
        !manual_canvas_init(&s_canvas, ROTATION_0)) {
        ESP_LOGE(TAG, "boot card preparation failed");
        return -1;
    }
    /* 启动就绪时只取一次设备本地时间，两遍条带共用快照，避免跨秒导致CRC不一致。
       未联网也显示，不校时、不暗示网络时间准确；这是提交前时间而非刷完时间。 */
    const time_t now = time(NULL);
    struct tm local;
    if (now == (time_t)-1 || localtime_r(&now, &local) == NULL ||
        strftime(s_time, sizeof(s_time), "%Y-%m-%d %H:%M:%S", &local) != sizeof(s_time) - 1) {
        ESP_LOGE(TAG, "device time formatting failed");
        return -1;
    }
    /* CRC/落帧的多次回调不是业务二刷；唯一整帧提交由fb完成，不预清屏或去重。 */
    int r = fb_render_frame(draw_strip);
    if (r != 0) ESP_LOGE(TAG, "boot card display failed: %d", r);
    return r;
}
