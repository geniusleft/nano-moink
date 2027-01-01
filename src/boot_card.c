#include "boot_card.h"

#include <stdio.h>
#include <time.h>

#include "esp_log.h"
#include "esp_mac.h"
#include "display_driver.h"
#include "manual_canvas.h"
#include "store.h"

static const char *TAG = "boot_card";
static manual_canvas_t s_canvas;
static char s_id[9];
static char s_time[20];
static const uint8_t *s_wallpaper;

#define WALLPAPER_FOOTER_Y 520

static void draw_strip(int32_t y0, int32_t rows)
{
    manual_canvas_clip_rows(&s_canvas, y0, rows);
    manual_canvas_clear(&s_canvas, MANUAL_COLOR_WHITE);
    manual_canvas_text(&s_canvas, 48, 196, "started", MANUAL_COLOR_BLACK, 1);
    manual_canvas_text(&s_canvas, 48, 292, s_id, MANUAL_COLOR_BLACK, 1);
    manual_canvas_text(&s_canvas, 48, 388, "Device time:", MANUAL_COLOR_BLACK, 1);
    manual_canvas_text(&s_canvas, 48, 444, s_time, MANUAL_COLOR_BLACK, 1);
}

static int prepare_info(void)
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
    return 0;
}

int boot_card_show(void)
{
    if (prepare_info() != 0) return -1;
    /* CRC/落帧的多次回调不是业务二刷；唯一整帧提交由fb完成，不预清屏或去重。 */
    int r = fb_render_frame(draw_strip);
    if (r != 0) ESP_LOGE(TAG, "boot card display failed: %d", r);
    return r;
}

static void draw_wallpaper_strip(int32_t y0, int32_t rows)
{
    manual_canvas_clip_rows(&s_canvas, y0, rows);
    /* 原payload按180°打包：先还原原生像素，fb统一重新打包并计算合成后的新CRC。
       不复制原头/原CRC，四色及白条之外每一个像素均保持；两遍读取同一只读映射。 */
    for (int32_t y = y0; y < y0 + rows; y++) {
        for (int32_t x = 0; x < DISPLAY_EPD_WIDTH; x++) {
            const int32_t col = DISPLAY_EPD_WIDTH - 1 - x;
            const size_t offset = (size_t)(DISPLAY_EPD_HEIGHT - 1 - y) *
                                  (DISPLAY_EPD_WIDTH / 4) + (size_t)col / 4;
            const uint8_t color = (s_wallpaper[offset] >> (6 - 2 * (col & 3))) & 3u;
            epd_fb_set_pixel(x, y, color);
        }
    }
    /* owner批准底部白条且不显示started；32px白条搭配现有18px em字形减少遮挡。
       rect_fill只覆盖有限区域，禁止manual_canvas_clear清掉整幅壁纸。 */
    manual_canvas_rect_fill(&s_canvas, 0, WALLPAPER_FOOTER_Y,
                           DISPLAY_EPD_WIDTH, DISPLAY_EPD_HEIGHT - WALLPAPER_FOOTER_Y,
                           MANUAL_COLOR_WHITE);
    manual_canvas_text_midline(&s_canvas, 12, 536, s_id, 18, MANUAL_COLOR_BLACK);
    manual_canvas_text_midline(&s_canvas, 120, 536, "Device time:", 18, MANUAL_COLOR_BLACK);
    manual_canvas_text_midline(&s_canvas, 250, 536, s_time, 18, MANUAL_COLOR_BLACK);
}

int boot_wallpaper_show(int slot, bool *started)
{
    if (started) *started = false;
    if (prepare_info() != 0) return -1;
    const esp_partition_t *part = store_part();
    const int phys = store_slot_phys(slot);
    const size_t total = 16u + DISPLAY_EPD_WIDTH / 4u * DISPLAY_EPD_HEIGHT;
    if (!part || phys < 0 || phys >= (int)STORE_SLOT_MAX ||
        (size_t)phys * STORE_SLOT_SZ > part->size ||
        total > part->size - (size_t)phys * STORE_SLOT_SZ) {
        ESP_LOGE(TAG, "wallpaper source out of range");
        return -1;
    }
    const void *base = NULL;
    esp_partition_mmap_handle_t handle;
    if (esp_partition_mmap(part, (size_t)phys * STORE_SLOT_SZ, total,
                           ESP_PARTITION_MMAP_DATA, &base, &handle) != ESP_OK) {
        ESP_LOGE(TAG, "wallpaper source mapping failed");
        return -1;
    }
    /* store与scratch是不同分区，源映射贯穿两遍合成；启动未启用图库写消费者。
       回调只读源并写RAM条带，Flash写入从RAM发起，不把映射指针用作写入源。 */
    s_wallpaper = (const uint8_t *)base + 16;
    const int result = fb_render_frame_started(draw_wallpaper_strip, started);
    s_wallpaper = NULL;
    esp_partition_munmap(handle);
    if (result != 0) ESP_LOGE(TAG, "wallpaper composition/display failed: %d", result);
    return result;
}
