#!/usr/bin/env python3
"""P01/P02/P03 host checks: rendering, startup gates, candidates and minute worker."""
import binascii
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"

LOG_HEADER = """
#include <stdio.h>
#define ESP_LOGE(tag, ...) ((void)(tag))
#define ESP_LOGW(tag, ...) ((void)(tag))
#define ESP_LOGI(tag, ...) ((void)(tag))
"""
ERR_HEADER = """
#ifndef TEST_ESP_ERR_H
#define TEST_ESP_ERR_H
typedef int esp_err_t;
#define ESP_OK 0
#define ESP_ERR_NVS_NOT_FOUND 1
static inline const char *esp_err_to_name(int err) { (void)err; return "test"; }
#endif
"""

CARD_TEST = r"""
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include "boot_card.h"
#include "display_driver.h"
#include "frame.h"
#include "font_bitmap.h"
#include "manual_canvas.h"
#include "store.h"

static unsigned char blob[106000], previous[106000];
static int used, begins, commits, aborts, reads, appends;
static int read_fail, begin_fail, append_fail, commit_fail;
static int source_map_fail, source_maps, source_unmaps, prepare_commit_fail;
static unsigned char source_frame[106000], source_before[106000];
static esp_partition_t source_partition;
const esp_partition_t *store_part(void) { return &source_partition; }
int store_slot_phys(int slot) { assert(slot == 1); return 5; }
int esp_partition_mmap(const esp_partition_t *p, size_t off, size_t n, int type,
                       const void **out, esp_partition_mmap_handle_t *handle) {
    assert(p == &source_partition && off == 5 * STORE_SLOT_SZ && n == 106000);
    assert(type == ESP_PARTITION_MMAP_DATA); source_maps++;
    if (source_map_fail) return -1;
    *out = source_frame; *handle = 77; return 0;
}
void esp_partition_munmap(esp_partition_mmap_handle_t handle) {
    assert(handle == 77); source_unmaps++;
}
static unsigned char mac[6] = {0x10, 0x20, 0x30, 0xA1, 0xB2, 0xC3};
static time_t clock_value = 45296;
static int clock_reads;
time_t time(time_t *out) {
    clock_reads++;
    if (out) *out = clock_value;
    return clock_value;
}
static manual_canvas_t expected_canvas;
static int expected_wallpaper;
static void expected_strip(int32_t y0, int32_t rows) {
    manual_canvas_clip_rows(&expected_canvas, y0, rows);
    if (expected_wallpaper) {
        for (int y = y0; y < y0 + rows; y++) for (int x = 0; x < 768; x++)
            epd_fb_set_pixel(x, y, (x / 17 + y / 13) % 4);
        manual_canvas_rect_fill(&expected_canvas, 0, 520, 768, 32, MANUAL_COLOR_WHITE);
        manual_canvas_text_midline(&expected_canvas, 12, 536, "ID: B2C3", 18, MANUAL_COLOR_BLACK);
        manual_canvas_text_midline(&expected_canvas, 120, 536, "Device time:", 18, MANUAL_COLOR_BLACK);
        manual_canvas_text_midline(&expected_canvas, 250, 536, "1970-01-01 12:34:56", 18, MANUAL_COLOR_BLACK);
        return;
    }
    manual_canvas_clear(&expected_canvas, MANUAL_COLOR_WHITE);
    manual_canvas_text(&expected_canvas, 48, 196, "started", MANUAL_COLOR_BLACK, 1);
    manual_canvas_text(&expected_canvas, 48, 292, "ID: B2C3", MANUAL_COLOR_BLACK, 1);
    manual_canvas_text(&expected_canvas, 48, 388, "Device time:", MANUAL_COLOR_BLACK, 1);
    manual_canvas_text(&expected_canvas, 48, 444, "1970-01-01 12:34:56", MANUAL_COLOR_BLACK, 1);
}

int esp_efuse_mac_get_default(unsigned char *out) {
    reads++;
    memcpy(out, mac, 6);
    return read_fail;
}
int frame_blob_begin(size_t n) {
    begins++;
    assert(n == sizeof(blob));
    used = 0;
    return begin_fail;
}
int frame_blob_append(const void *p, int n) {
    if (++appends == append_fail) return -1;
    assert(used + n <= (int)sizeof(blob));
    memcpy(blob + used, p, n);
    used += n;
    return 0;
}
void frame_blob_abort(void) { aborts++; }
int frame_blob_commit_display(uint16_t w, uint16_t h) {
    commits++;
    assert(w == 768 && h == 552 && used == sizeof(blob));
    return commit_fail;
}
int frame_blob_commit_display_started(uint16_t w, uint16_t h, bool *started) {
    if (prepare_commit_fail) return -1;
    if (started) *started = true;
    return frame_blob_commit_display(w, h);
}
static void reset(void) {
    begins = commits = aborts = reads = appends = 0;
    read_fail = begin_fail = append_fail = commit_fail = 0;
    clock_reads = 0;
    source_map_fail = source_maps = source_unmaps = prepare_commit_fail = 0;
}
int main(int argc, char **argv) {
    assert(argc == 2);
    for (const char *p = "startedID: B2C3Device time:0123456789-"; *p; p++)
        assert(manual_font_lookup((unsigned char)*p));
    reset();
    assert(boot_card_show() == 0);
    assert(reads == 1 && begins == 1 && commits == 1 && aborts == 0);
    assert(clock_reads == 1);
    memcpy(previous, blob, sizeof(blob));
    FILE *f = fopen(argv[1], "wb");
    assert(f && fwrite(blob, 1, sizeof(blob), f) == sizeof(blob));
    assert(fclose(f) == 0);
    reset();
    assert(manual_canvas_init(&expected_canvas, ROTATION_0));
    assert(fb_render_frame(expected_strip) == 0);
    assert(!memcmp(previous, blob, sizeof(blob)));
    mac[3] = 0xFF;
    reset();
    assert(boot_card_show() == 0 && reads == 1 && commits == 1);
    assert(!memcmp(previous, blob, sizeof(blob))); /* 被截断的第三字节不改变画面。 */
    mac[3] = 0xA1;
    reset();
    assert(boot_card_show() == 0);
    assert(reads == 1 && commits == 1 && !memcmp(previous, blob, sizeof(blob)));
    clock_value++;
    reset();
    assert(boot_card_show() == 0 && clock_reads == 1 && commits == 1);
    assert(memcmp(previous, blob, sizeof(blob)));
    clock_value = -1;
    reset();
    assert(boot_card_show() != 0 && begins == 0 && commits == 0 && clock_reads == 1);
    clock_value = 45296;
    mac[5] = 0xC4;
    reset();
    assert(boot_card_show() == 0 && commits == 1);
    assert(memcmp(previous, blob, sizeof(blob)));
    mac[5] = 0xC3;
    reset(); read_fail = -1;
    assert(boot_card_show() != 0 && reads == 1 && begins == 0 && commits == 0);
    reset(); begin_fail = -1;
    assert(boot_card_show() != 0 && begins == 1 && commits == 0 && aborts == 0);
    reset(); append_fail = 1;
    assert(boot_card_show() != 0 && commits == 0 && aborts == 1);
    reset(); append_fail = 100;
    assert(boot_card_show() != 0 && commits == 0 && aborts == 1);
    reset(); commit_fail = -1;
    assert(boot_card_show() != 0 && commits == 1 && aborts == 0);
    reset();
    assert(boot_card_show() == 0 && commits == 1);
    assert(!memcmp(previous, blob, sizeof(blob)));
    assert(fb_render_frame(NULL) != 0);
    source_partition.size = 8 * STORE_SLOT_SZ;
    memset(source_frame, 0xAA, sizeof(source_frame));
    for (int y = 0; y < 552; y++) for (int x = 0; x < 768; x++) {
        int col = 767 - x, off = 16 + (551 - y) * 192 + col / 4;
        unsigned color = (x / 17 + y / 13) % 4, shift = 6 - 2 * (col % 4);
        source_frame[off] = (source_frame[off] & ~(3u << shift)) | (color << shift);
    }
    const unsigned char source_header[16] = {
        0xA5, 0x5A, 1, 1, 3, 0, 2, 40, 0, 1, 158, 0, 0xEC, 0x9C, 0, 0
    };
    memcpy(source_frame, source_header, sizeof(source_header));
    memcpy(source_before, source_frame, sizeof(source_frame));
    bool started = false;
    reset();
    assert(boot_wallpaper_show(1, &started) == 0 && started);
    assert(reads == 1 && clock_reads == 1 && begins == 1 && commits == 1 && aborts == 0);
    assert(source_maps == 1 && source_unmaps == 1 && !memcmp(source_before, source_frame, sizeof(source_frame)));
    char output[1024]; assert(snprintf(output, sizeof(output), "%s.wallpaper", argv[1]) > 0);
    f = fopen(output, "wb");
    assert(f && fwrite(blob, 1, sizeof(blob), f) == sizeof(blob) && fclose(f) == 0);
    memcpy(previous, blob, sizeof(blob));
    expected_wallpaper = 1; reset();
    assert(fb_render_frame(expected_strip) == 0 && !memcmp(previous, blob, sizeof(blob)));
    reset(); assert(boot_wallpaper_show(1, &started) == 0);
    assert(!memcmp(previous, blob, sizeof(blob)));
    clock_value++;
    reset(); assert(boot_wallpaper_show(1, &started) == 0);
    assert(memcmp(previous, blob, sizeof(blob)) && clock_reads == 1);
    clock_value--;
    for (int failure = 0; failure < 6; failure++) {
        reset(); started = true;
        read_fail = failure == 0;
        source_map_fail = failure == 1;
        begin_fail = failure == 2;
        append_fail = failure == 3;
        prepare_commit_fail = failure == 4;
        commit_fail = failure == 5;
        assert(boot_wallpaper_show(1, &started) != 0);
        assert(started == (failure == 5));
        assert(source_unmaps == (failure >= 2));
        assert(aborts == (failure == 3));
        assert(!memcmp(source_before, source_frame, sizeof(source_frame)));
    }
    reset(); clock_value = -1; started = true;
    assert(boot_wallpaper_show(1, &started) != 0 && !started && !source_maps && !begins);
    reset(); clock_value = 45296; append_fail = 100;
    assert(boot_wallpaper_show(1, &started) != 0 && !started && aborts == 1);
    assert(source_maps == 1 && source_unmaps == 1 && !memcmp(source_before, source_frame, sizeof(source_frame)));
    reset(); source_partition.size = 5 * STORE_SLOT_SZ + 105999;
    assert(boot_wallpaper_show(1, &started) != 0 && !started && !source_maps && !begins);
    puts("real canvas/fb: stable ID, changed ID, one commit, failure cleanup PASS");
}
"""

STARTUP_TEST = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#define ESP_OK 0
#define ESP_LOG_WARN 2
#define EPD_PANEL_A1 1
#define MOINK_HW_MARKER "MOINK_HW_VARIANT:fly"
#define WAKE_SRC_POWER_ON 0
typedef int esp_err_t;
typedef int epd_panel_t;
static const char *TAG = "test";
static int s_wake_bits, s_wake_src;
static struct { int panel, vrot, wake_s, wake_show, net_on, auto_on; } cfg;
static int nvs_error, settings_error, power_error, epd_error, panel_error, frame_error, card_error;
static int card_calls, frame_calls, warns, errors, lock_calls, monitor_calls;
static int rule_calls, rule_error;
static int selected_panel, selected_vrot, wake_bits;
typedef enum { STORE_BOOT_ERROR = -1, STORE_BOOT_READY = 0, STORE_BOOT_EMPTY = 1 } store_boot_result_t;
#define STORE_SLOT_MAX 8u
static store_boot_result_t discovery_result = STORE_BOOT_EMPTY;
static uint8_t valid_bits;
static uint32_t random_value;
static int discovery_calls, random_calls, stored_calls, stored_slot, stored_error, display_started;
#define ESP_LOGE(tag, ...) ((void)(tag), errors++)
#define ESP_LOGW(tag, ...) ((void)(tag), warns++)
static void power_lock_gpio_init(void) {}
static void esp_log_level_set(const char *tag, int level) { (void)tag; (void)level; }
static void frame_prealloc(void) {}
static int nvs_flash_init(void) { return nvs_error; }
static const char *esp_err_to_name(int e) { (void)e; return "test"; }
static int settings_init(void) { return settings_error; }
static int power_lock_boot(void) { lock_calls++; return 0; }
static int power_wakeup_causes(void) { return wake_bits; }
static int wake_src_from_bits(int bits) { return bits; }
static int power_take_soft_restart(void) { return 0; }
static int power_init(void) { return power_error; }
static void status_led_init(void) {}
static void power_usb_monitor_start(void) { monitor_calls++; }
static int epd_init(void) { return epd_error; }
#define settings_get() (&cfg)
static int epd_set_panel(int p) { selected_panel = p; return panel_error; }
static void epd_set_vrot(bool on) { selected_vrot = on; }
static int frame_init(void) { frame_calls++; return frame_error; }
static int boot_card_show(void) { card_calls++; return card_error; }
static store_boot_result_t store_boot_discover(uint8_t *valid) {
    discovery_calls++; *valid = valid_bits; return discovery_result;
}
static uint32_t esp_random(void) { random_calls++; return random_value; }
static int boot_wallpaper_show(int slot, bool *started) {
    stored_calls++; stored_slot = slot; *started = display_started; return stored_error;
}
static int local_rule_start(int displayed_slot) {
    assert(card_calls + stored_calls > 0 && card_error == 0);
    assert(stored_error == 0 || card_calls == 1);
    assert(displayed_slot == (card_calls ? -1 : stored_slot));
    rule_calls++;
    if (rule_error) errors++;
    return rule_error;
}
"""

STARTUP_CASES = r"""
static void reset(void) {
    nvs_error = settings_error = power_error = epd_error = panel_error = frame_error = card_error = 0;
    card_calls = frame_calls = warns = errors = lock_calls = monitor_calls = 0;
    rule_calls = rule_error = 0;
    discovery_result = STORE_BOOT_EMPTY;
    valid_bits = 0; random_value = 0;
    discovery_calls = random_calls = stored_calls = stored_error = display_started = 0;
}
int main(void) {
    cfg.panel = 1; cfg.vrot = 1;
    cfg.wake_s = 60; cfg.wake_show = cfg.net_on = cfg.auto_on = 1;
    for (wake_bits = 0; wake_bits < 3; wake_bits++) {
        reset(); app_main();
        assert(card_calls == 1 && frame_calls == 1 && lock_calls == 1);
        assert(monitor_calls == 1 && selected_panel == 1 && selected_vrot == 1);
        assert(warns == 0 && errors == 0);
        assert(rule_calls == 1);
    }
    cfg.panel = 0;
    reset(); app_main();
    assert(warns == 1 && card_calls == 1 && selected_panel == 0 && cfg.panel == 0);
    assert(rule_calls == 1);
    cfg.panel = 1;
    for (int e = 1; e <= 3; e++) {
        reset(); nvs_error = e; app_main();
        assert(card_calls == 0 && frame_calls == 0 && errors == 1 && rule_calls == 0);
    }
    reset(); settings_error = -1; app_main();
    assert(card_calls == 0 && frame_calls == 0 && rule_calls == 0);
    reset(); power_error = -1; app_main();
    assert(card_calls == 0 && frame_calls == 0 && monitor_calls == 0 && lock_calls == 1);
    assert(rule_calls == 0);
    reset(); epd_error = -1; app_main();
    assert(card_calls == 0 && frame_calls == 0 && monitor_calls == 1 && errors == 1);
    assert(rule_calls == 0);
    reset(); panel_error = -1; app_main();
    assert(card_calls == 0 && frame_calls == 0 && errors == 1);
    assert(rule_calls == 0);
    reset(); frame_error = -1; app_main();
    assert(card_calls == 0 && frame_calls == 1 && monitor_calls == 1);
    assert(rule_calls == 0);
    reset(); card_error = -1; app_main();
    assert(card_calls == 1 && frame_calls == 1);
    assert(rule_calls == 0);
    for (unsigned pick = 0; pick < 6; pick++) {
        reset(); discovery_result = STORE_BOOT_READY; valid_bits = 0x85; random_value = pick;
        app_main();
        const int slots[] = {0, 2, 7};
        assert(stored_slot == slots[pick % 3] && stored_calls == 1 && card_calls == 0);
        assert(discovery_calls == 1 && random_calls == 1 && errors == 0);
        assert(rule_calls == 1);
    }
    reset(); discovery_result = STORE_BOOT_READY; valid_bits = 0x80; random_value = UINT32_MAX;
    app_main(); assert(stored_slot == 7 && stored_calls == 1 && card_calls == 0);
    assert(rule_calls == 1);
    reset(); discovery_result = STORE_BOOT_ERROR; valid_bits = 1;
    app_main();
    assert(errors == 1 && card_calls == 1 && stored_calls == 0 && random_calls == 0);
    assert(rule_calls == 1);
    reset(); discovery_result = STORE_BOOT_READY; valid_bits = 1; stored_error = -1;
    app_main(); assert(errors == 1 && card_calls == 1 && stored_calls == 1);
    assert(rule_calls == 1);
    reset(); discovery_result = STORE_BOOT_READY; valid_bits = 1; stored_error = -1; display_started = 1;
    app_main(); assert(errors == 1 && card_calls == 0 && stored_calls == 1);
    assert(rule_calls == 0);
    reset(); discovery_result = STORE_BOOT_READY; valid_bits = 1;
    stored_error = card_error = -1; app_main();
    assert(rule_calls == 0 && stored_calls == 1 && card_calls == 1);
    reset(); discovery_result = STORE_BOOT_ERROR; card_error = -1; app_main();
    assert(rule_calls == 0 && stored_calls == 0 && card_calls == 1);
    reset(); rule_error = -1; app_main();
    assert(rule_calls == 1 && errors == 1 && card_calls == 1);
    reset(); rule_error = -1; discovery_result = STORE_BOOT_READY; valid_bits = 1;
    app_main();
    assert(rule_calls == 1 && errors == 1 && stored_calls == 1 && card_calls == 0);
}
"""


def write_png(path, pixels):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(
            ">I", binascii.crc32(kind + data) & 0xFFFFFFFF)
    rgb = ((0, 0, 0), (255, 255, 255), (255, 210, 0), (220, 0, 0))
    rows = b"".join(b"\0" + bytes(v for p in row for v in rgb[p]) for row in pixels)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(
        b"IHDR", struct.pack(">IIBBBBB", 768, 552, 8, 2, 0, 0, 0)) +
        chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


class BootCardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.compiler = shutil.which("cc")
        self.assertIsNotNone(self.compiler, "host C compiler is required")

    def compile_run(self, code, sources=(), args=(), flags=()):
        harness = self.work / "test.c"
        harness.write_text(code)
        binary = self.work / "test"
        subprocess.run([self.compiler, "-std=c11", "-Werror=implicit-function-declaration",
                        *flags, "-I", str(self.work), "-I", str(SRC), str(harness),
                        *(str(SRC / name) for name in sources), "-lm",
                        "-o", str(binary)], check=True)
        subprocess.run([str(binary), *map(str, args)], check=True)

    def test_real_render_and_failures(self):
        old_tz = os.environ.get("TZ")
        os.environ["TZ"] = "UTC0"
        self.addCleanup(lambda: os.environ.pop("TZ", None) if old_tz is None
                        else os.environ.__setitem__("TZ", old_tz))
        (self.work / "esp_err.h").write_text(ERR_HEADER)
        (self.work / "esp_log.h").write_text(LOG_HEADER)
        (self.work / "esp_mac.h").write_text(
            '#include "esp_err.h"\nint esp_efuse_mac_get_default(unsigned char *out);\n')
        (self.work / "esp_http_server.h").write_text(
            '#include <stdbool.h>\n#include "esp_err.h"\ntypedef struct httpd_req httpd_req_t;\n')
        (self.work / "esp_partition.h").write_text("""
#pragma once
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"
typedef struct { uint32_t size; } esp_partition_t;
typedef unsigned esp_partition_mmap_handle_t;
#define ESP_PARTITION_MMAP_DATA 0
int esp_partition_mmap(const esp_partition_t *p, size_t off, size_t n, int type,
                       const void **out, esp_partition_mmap_handle_t *handle);
void esp_partition_munmap(esp_partition_mmap_handle_t handle);
""")
        frame = self.work / "card.bin"
        self.compile_run(CARD_TEST, ("boot_card.c", "fb.c", "manual_canvas.c",
                                    "rotation.c", "font_bitmap.c"), (frame,),
                         ("-DESP_PLATFORM", "-D_POSIX_C_SOURCE=200809L",
                          "-include", "stddef.h"))
        data = frame.read_bytes()
        self.assertEqual(len(data), 106000)
        self.assertEqual(data[:3], b"\xA5\x5A\x01")
        self.assertEqual(struct.unpack(">HHI", data[4:12]), (768, 552, 105984))
        self.assertEqual(int.from_bytes(data[12:14], "big"),
                         binascii.crc_hqx(data[16:], 0xFFFF))
        pixels = []
        for y in range(552):
            row = []
            for x in range(768):
                r, col = 551 - y, 767 - x
                row.append((data[16 + r * 192 + col // 4] >> (6 - 2 * (col % 4))) & 3)
            pixels.append(row)
        self.assertEqual(set(p for row in pixels for p in row), {0, 1})
        self.assertTrue(any(p == 0 for row in pixels[196:244] for p in row[48:400]))
        self.assertTrue(any(p == 0 for row in pixels[292:340] for p in row[48:400]))
        self.assertTrue(any(p == 0 for row in pixels[388:436] for p in row[48:600]))
        self.assertTrue(any(p == 0 for row in pixels[444:492] for p in row[48:400]))
        self.assertTrue(all(p == 1 for row in pixels[:190] for p in row))
        wallpaper = Path(str(frame) + ".wallpaper").read_bytes()
        self.assertEqual(len(wallpaper), 106000)
        self.assertEqual(wallpaper[:12], data[:12])
        self.assertEqual(int.from_bytes(wallpaper[12:14], "big"),
                         binascii.crc_hqx(wallpaper[16:], 0xFFFF))
        source_payload = bytearray(105984)
        wallpaper_pixels = []
        for y in range(552):
            row = []
            for x in range(768):
                r, col = 551 - y, 767 - x
                offset, shift = r * 192 + col // 4, 6 - 2 * (col % 4)
                original = (x // 17 + y // 13) % 4
                source_payload[offset] |= original << shift
                pixel = (wallpaper[16 + offset] >> shift) & 3
                if y < 520:
                    self.assertEqual(pixel, original)
                row.append(pixel)
            wallpaper_pixels.append(row)
        self.assertNotEqual(binascii.crc_hqx(source_payload, 0xFFFF),
                            int.from_bytes(wallpaper[12:14], "big"))
        self.assertEqual({p for row in wallpaper_pixels[:520] for p in row}, {0, 1, 2, 3})
        self.assertEqual({p for row in wallpaper_pixels[520:] for p in row}, {0, 1})
        self.assertTrue(all(p == 1 for row in wallpaper_pixels[520:526] for p in row))
        for left, right in ((12, 100), (120, 240), (250, 500)):
            self.assertTrue(any(p == 0 for row in wallpaper_pixels[526:550] for p in row[left:right]))
        output = os.environ.get("P01_TEST_OUTPUT_DIR")
        if output:
            directory = Path(output)
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "p01-card.bin").write_bytes(data)
            write_png(directory / "p01-card.png", pixels)
            (directory / "p02-wallpaper.bin").write_bytes(wallpaper)
            write_png(directory / "p02-wallpaper.png", wallpaper_pixels)

    def test_actual_startup_with_old_settings_and_failures(self):
        main = (SRC / "main.c").read_text()
        self.assertLess(main.index("#define LOG_LOCAL_LEVEL ESP_LOG_WARN"),
                        main.index('#include "esp_log.h"'))
        startup = main[main.index("void app_main(void)"):]
        self.compile_run(STARTUP_TEST + startup + STARTUP_CASES)

    def test_actual_local_rule_cron_worker_and_creation_failures(self):
        (self.work / "esp_err.h").write_text(
            ERR_HEADER + "\n#define ESP_FAIL -1\n#define ESP_ERR_NOT_FOUND 2\n")
        (self.work / "esp_partition.h").write_text("""
#pragma once
#include <stdint.h>
typedef struct { uint32_t size; } esp_partition_t;
""")
        (self.work / "esp_log.h").write_text(
            "#define ESP_LOG_WARN 2\n"
            "#define ESP_LOGE(tag, ...) ((void)(tag), record_error(__VA_ARGS__))\n")
        (self.work / "esp_timer.h").write_text("""
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"
typedef void *esp_timer_handle_t;
typedef struct {
    void (*callback)(void *);
    void *arg;
    int dispatch_method;
    const char *name;
    bool skip_unhandled_events;
} esp_timer_create_args_t;
#define ESP_TIMER_TASK 0
int64_t esp_timer_get_time(void);
int esp_timer_create(const esp_timer_create_args_t *args, esp_timer_handle_t *out);
int esp_timer_start_periodic(esp_timer_handle_t timer, int64_t us);
int esp_timer_delete(esp_timer_handle_t timer);
""")
        (self.work / "freertos").mkdir()
        (self.work / "freertos/FreeRTOS.h").write_text("""
#pragma once
#include <stdint.h>
#define pdTRUE 1
#define pdPASS 1
#define portMAX_DELAY UINT32_MAX
""")
        (self.work / "freertos/task.h").write_text("""
#pragma once
#include <stdint.h>
typedef void *TaskHandle_t;
typedef enum { eSetBits } eNotifyAction;
int xTaskCreate(void (*entry)(void *), const char *name, unsigned stack,
                void *arg, unsigned priority, TaskHandle_t *out);
void vTaskDelete(TaskHandle_t task);
int xTaskNotify(TaskHandle_t task, uint32_t value, eNotifyAction action);
uint32_t ulTaskNotifyTake(int clear, uint32_t ticks);
""")
        self.compile_run(r"""
#include <assert.h>
#include <setjmp.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
static void record_error(const char *fmt, ...);
#define MOINK_FRAME_H
int frame_display_rotate_slot(int slot);
#include "local_rule.c"

static int errors, tasks, timers, starts, task_deletes, timer_deletes;
static int task_fail, timer_fail, start_fail, delete_fail, task_object, timer_object;
static uint32_t notification;
static void (*entry)(void *);
static esp_timer_create_args_t timer_args;
static int64_t clock_us;
static int waits, attempts;
static int discoveries, display_result;
static bool recover_after_busy;
static uint8_t candidate_bits = 0x85;
static store_boot_result_t discovery_result = STORE_BOOT_READY;
static int displayed[8];
static uint64_t attempted[4];
static jmp_buf finished;

int64_t esp_timer_get_time(void) { return clock_us; }
int xTaskCreate(void (*fn)(void *), const char *name, unsigned stack,
                void *arg, unsigned priority, TaskHandle_t *out) {
    tasks++; assert(!strcmp(name, "local_rule") && stack == 3072 && !arg && priority == 5);
    if (task_fail) return 0;
    entry = fn; *out = &task_object; return pdPASS;
}
void vTaskDelete(TaskHandle_t task) {
    assert(task == &task_object); task_deletes++;
}
int esp_timer_create(const esp_timer_create_args_t *args, esp_timer_handle_t *out) {
    timers++; assert(args->dispatch_method == ESP_TIMER_TASK && args->skip_unhandled_events);
    assert(args->arg == &task_object);
    if (timer_fail) return -1;
    timer_args = *args; *out = &timer_object; return ESP_OK;
}
int esp_timer_start_periodic(esp_timer_handle_t timer, int64_t us) {
    starts++; assert(timer == &timer_object && us == 1000000);
    return start_fail ? -1 : ESP_OK;
}
int esp_timer_delete(esp_timer_handle_t timer) {
    timer_deletes++; assert(timer == &timer_object); return delete_fail ? -1 : ESP_OK;
}
int xTaskNotify(TaskHandle_t task, uint32_t value, eNotifyAction action) {
    assert(task == &task_object && value == 1 && action == eSetBits);
    notification |= value; return pdPASS;
}
static void notify_many(void) {
    const int before = attempts;
    for (int i = 0; i < 100; i++) timer_args.callback(timer_args.arg);
    assert(notification == 1 && attempts == before);
}
uint32_t ulTaskNotifyTake(int clear, uint32_t ticks) {
    assert(clear == pdTRUE && ticks == portMAX_DELAY);
    const int64_t times[] = {
        7 * MINUTE_US + 59 * NOTIFY_US, 8 * MINUTE_US, -1,
        11 * MINUTE_US + 20 * NOTIFY_US, 12 * MINUTE_US, 12 * MINUTE_US + NOTIFY_US
    };
    if (waits == (int)(sizeof(times) / sizeof(times[0]))) longjmp(finished, 1);
    const int64_t now = times[waits++];
    if (now >= 0) { clock_us = now; notify_many(); }
    else if (!notification) {
        clock_us = 11 * MINUTE_US + 10 * NOTIFY_US; notify_many();
    }
    if (waits == 3 && recover_after_busy) display_result = 0;
    assert(notification == 1); notification = 0; return 1;
}
store_boot_result_t store_rotate_discover(uint8_t *valid) {
    discoveries++; *valid = candidate_bits; return discovery_result;
}
int frame_display_rotate_slot(int slot) {
    assert(attempts < 8);
    displayed[attempts] = slot; attempted[attempts++] = s_last_minute;
    if (attempts == 1) {
        /* 用通知模拟worker执行期间跨过三分钟；回调不得调用执行体。 */
        for (int minute = 9; minute <= 11; minute++) {
            clock_us = minute * MINUTE_US + 10 * NOTIFY_US;
            notify_many();
        }
    }
    return display_result;
}
static void record_error(const char *fmt, ...) { (void)fmt; errors++; }
static void reset(void) {
    s_worker = NULL; s_timer = NULL;
    errors = tasks = timers = starts = task_deletes = timer_deletes = 0;
    task_fail = timer_fail = start_fail = delete_fail = 0;
    notification = 0; waits = attempts = 0; clock_us = 7 * MINUTE_US + 58 * NOTIFY_US;
    discoveries = display_result = 0;
    recover_after_busy = false;
    candidate_bits = 0x85; discovery_result = STORE_BOOT_READY;
}
int main(void) {
    const char *valid[] = {"* *", "0 0", "59 23", "* 23", "59 *", " 007\t08 "};
    const int minutes[] = {-1, 0, 59, -1, 59, 7}, hours[] = {-1, 0, 23, 23, -1, 8};
    for (unsigned i = 0; i < sizeof(valid) / sizeof(valid[0]); i++) {
        int m = 99, h = 99;
        assert(cron_parse(valid[i], &m, &h) && m == minutes[i] && h == hours[i]);
    }
    const char *invalid[] = {NULL, "", "*", "** *", "* **", "60 *", "* 24",
        "-1 0", "+1 0", "1.0 0", "*/2 *", "1,2 *", "1-2 *", "* * *",
        "* *\n", "1\n2", "9999999999999999999999 0"};
    for (unsigned i = 0; i < sizeof(invalid) / sizeof(invalid[0]); i++) {
        int m = 99, h = 99;
        assert(!cron_parse(invalid[i], &m, &h) && m == 99 && h == 99);
    }
    assert(cron_parse("0 0", &s_cron_minute, &s_cron_hour));
    s_last_minute = 1438;
    assert(!minute_due(1439) && minute_due(1440) && !minute_due(1440));
    assert(cron_parse("59 23", &s_cron_minute, &s_cron_hour));
    s_last_minute = 1438; assert(minute_due(1439) && !minute_due(1440));
    assert(cron_parse("* 23", &s_cron_minute, &s_cron_hour));
    s_last_minute = 1378;
    assert(!minute_due(1379) && minute_due(1380) && minute_due(1439) && !minute_due(1440));
    assert(cron_parse("0 *", &s_cron_minute, &s_cron_hour));
    s_last_minute = 58;
    assert(!minute_due(59) && minute_due(60) && !minute_due(61));
    assert(cron_parse("* *", &s_cron_minute, &s_cron_hour));
    s_last_minute = 7;
    assert(!minute_due(7) && !minute_due(6) && minute_due(8) && !minute_due(8));
    assert(minute_due(UINT64_C(1) << 32) && !minute_due(UINT64_C(1) << 32));

    reset(); task_fail = 1;
    assert(local_rule_start(-1) != 0 && errors == 1 && !timers && !s_worker && !s_timer);
    reset(); timer_fail = 1;
    assert(local_rule_start(-1) != 0 && errors == 1 && task_deletes == 1);
    assert(!starts && !timer_deletes && !s_worker && !s_timer);
    reset(); start_fail = 1;
    assert(local_rule_start(-1) != 0 && errors == 1 && task_deletes == 1 && timer_deletes == 1);
    assert(!s_worker && !s_timer);
    reset(); start_fail = delete_fail = 1;
    assert(local_rule_start(-1) != 0 && errors == 2 && task_deletes == 1 && timer_deletes == 1);
    assert(!s_worker && s_timer == &timer_object);
    assert(local_rule_start(-1) != 0 && tasks == 1 && timers == 1);

    reset(); assert(local_rule_start(0) == 0 && s_last_minute == 7 && s_cursor == 0);
    assert(local_rule_start(0) != 0 && tasks == 1 && timers == 1);
    display_result = -1;
    errors = 0;
    if (setjmp(finished) == 0) entry(NULL);
    assert(attempts == 3 && errors == 3);
    assert(attempted[0] == 8 && attempted[1] == 11 && attempted[2] == 12);
    assert(displayed[0] == 2 && displayed[1] == 2 && displayed[2] == 2 && s_cursor == 0);
    assert(discoveries == 3);
    assert(tasks == 1 && !task_deletes && !timer_deletes && !notification);

    reset(); assert(local_rule_start(0) == 0);
    display_result = -1; recover_after_busy = true;
    if (setjmp(finished) == 0) entry(NULL);
    assert(attempts == 3 && errors == 1 && s_cursor == 7);
    assert(displayed[0] == 2 && displayed[1] == 2 && displayed[2] == 7);

    reset(); assert(local_rule_start(0) == 0);
    if (setjmp(finished) == 0) entry(NULL);
    assert(attempts == 3 && !errors && s_cursor == 0);
    assert(displayed[0] == 2 && displayed[1] == 7 && displayed[2] == 0);
    assert(attempted[0] == 8 && attempted[1] == 11 && attempted[2] == 12);

    reset(); assert(local_rule_start(-1) == 0 && s_cursor == -1);
    if (setjmp(finished) == 0) entry(NULL);
    assert(displayed[0] == 0 && displayed[1] == 2 && displayed[2] == 7 && s_cursor == 7);

    reset(); candidate_bits = 0x80; assert(local_rule_start(7) == 0);
    if (setjmp(finished) == 0) entry(NULL);
    assert(attempts == 3 && !errors && s_cursor == 7);
    assert(displayed[0] == 7 && displayed[1] == 7 && displayed[2] == 7);

    for (int state = 0; state < 3; state++) {
        reset(); candidate_bits = 0;
        discovery_result = state == 0 ? STORE_BOOT_EMPTY :
                           state == 1 ? STORE_BOOT_ERROR : STORE_BOOT_READY;
        assert(local_rule_start(2) == 0);
        if (setjmp(finished) == 0) entry(NULL);
        assert(discoveries == 3 && errors == 3 && !attempts && s_cursor == 2);
        discoveries = 0;
        assert(execute_rule() != ESP_OK && discoveries == 1 && !attempts && s_cursor == 2);
        candidate_bits = 0x85; discovery_result = STORE_BOOT_READY;
        display_result = -1;
        assert(execute_rule() != ESP_OK && attempts == 1 && displayed[0] == 7 && s_cursor == 2);
        display_result = 0;
        assert(execute_rule() == ESP_OK && attempts == 2 && displayed[1] == 7 && s_cursor == 7);
    }
    reset(); assert(local_rule_start(-2) != 0 && errors == 1 && !tasks && !timers);
    reset(); assert(local_rule_start(8) != 0 && errors == 1 && !tasks && !timers);
    puts("actual local rule: cron, dedup, coalesced catchup, cursor/empty/single/failures PASS");
}
""")

    def test_actual_readonly_store_candidates(self):
        (self.work / "esp_err.h").write_text(ERR_HEADER)
        (self.work / "esp_log.h").write_text("""
#define ESP_LOG_WARN 2
#define ESP_LOGE(tag, ...) ((void)(tag), errors++)
#define ESP_LOGW(tag, ...) ((void)(tag), warns++)
#define ESP_LOGI(tag, ...) ((void)(tag))
""")
        (self.work / "esp_partition.h").write_text("""
#pragma once
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"
typedef struct { uint32_t size, address; } esp_partition_t;
#define ESP_PARTITION_TYPE_DATA 1
#define ESP_PARTITION_SUBTYPE_ANY 0
const esp_partition_t *esp_partition_find_first(int type, int subtype, const char *name);
esp_err_t esp_partition_read(const esp_partition_t *p, size_t off, void *data, size_t n);
esp_err_t esp_partition_write(const esp_partition_t *p, size_t off, const void *data, size_t n);
esp_err_t esp_partition_erase_range(const esp_partition_t *p, size_t off, size_t n);
""")
        (self.work / "nvs_flash.h").write_text('#include "esp_err.h"\n')
        (self.work / "nvs.h").write_text("""
#pragma once
#include <stdint.h>
#include "esp_err.h"
typedef int nvs_handle_t;
#define NVS_READONLY 0
#define NVS_READWRITE 1
esp_err_t nvs_open(const char *name, int mode, nvs_handle_t *handle);
esp_err_t nvs_get_u8(nvs_handle_t handle, const char *key, uint8_t *value);
void nvs_close(nvs_handle_t handle);
esp_err_t nvs_set_u8(nvs_handle_t handle, const char *key, uint8_t value);
esp_err_t nvs_commit(nvs_handle_t handle);
""")
        (self.work / "freertos").mkdir()
        (self.work / "freertos/FreeRTOS.h").write_text(
            '#define pdTRUE 1\n#define pdMS_TO_TICKS(n) (n)\n')
        (self.work / "freertos/semphr.h").write_text("""
typedef void *SemaphoreHandle_t;
SemaphoreHandle_t xSemaphoreCreateMutex(void);
int xSemaphoreTake(SemaphoreHandle_t lock, int timeout);
void xSemaphoreGive(SemaphoreHandle_t lock);
""")
        payload = bytes((i * 37 + i // 192) & 255 for i in range(105984))
        fixture = self.work / "stored.bin"
        fixture.write_bytes(struct.pack(">BBBBHHIHH", 0xA5, 0x5A, 1, 1,
                                        768, 552, len(payload),
                                        binascii.crc_hqx(payload, 0xFFFF), 0) + payload)
        alternate_payload = bytes(value ^ 0x55 for value in payload)
        alternate = self.work / "stored-alternate.bin"
        alternate.write_bytes(struct.pack(">BBBBHHIHH", 0xA5, 0x5A, 1, 1,
                                          768, 552, len(alternate_payload),
                                          binascii.crc_hqx(alternate_payload, 0xFFFF), 0)
                              + alternate_payload)
        portrait_payload = bytearray(105984)
        for y in range(768):
            for x in range(552):
                dx, dy = 767 - y, x
                color = (payload[dy * 192 + dx // 4] >> (6 - dx % 4 * 2)) & 3
                portrait_payload[y * 138 + x // 4] |= color << (6 - x % 4 * 2)
        portrait = self.work / "stored-portrait.bin"
        portrait.write_bytes(struct.pack(">BBBBHHIHH", 0xA5, 0x5A, 1, 1,
                                         552, 768, len(portrait_payload),
                                         binascii.crc_hqx(portrait_payload, 0xFFFF), 0)
                             + portrait_payload)
        code = r"""
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "store.h"
#include "nvs.h"
#include "freertos/FreeRTOS.h"
static int errors, warns, absent, open_error, count_error, alive_error;
static int creates, takes, gives, held, opens, closes, reads, read_fail, mutex_fail, lock_fail;
static uint8_t count_value, alive_value;
static uint8_t flash[8 * STORE_SLOT_SZ], before[sizeof(flash)], fixture[106000], alternate[106000], portrait[106000];
static esp_partition_t part;
static int mutex_object, frame_lock;
static void *active_lock;
static int frame_lock_fail, frame_read_fail, frame_map_fail, frame_reads;
const esp_partition_t *esp_partition_find_first(int type, int subtype, const char *name) {
    assert(type == ESP_PARTITION_TYPE_DATA && subtype == ESP_PARTITION_SUBTYPE_ANY);
    assert(!strcmp(name, "store")); return absent ? NULL : &part;
}
esp_err_t esp_partition_read(const esp_partition_t *p, size_t off, void *data, size_t n) {
    assert(held && p == &part && off <= part.size && n <= part.size - off && n <= 1024);
    reads++; if (reads == read_fail) return -8;
    if (active_lock == &frame_lock) {
        assert(n == 16); frame_reads++;
        if (frame_read_fail) return -8;
    }
    memcpy(data, flash + off, n); return ESP_OK;
}
esp_err_t esp_partition_write(const esp_partition_t *p, size_t off, const void *data, size_t n) {
    (void)p; (void)off; (void)data; (void)n; abort();
}
esp_err_t esp_partition_erase_range(const esp_partition_t *p, size_t off, size_t n) {
    (void)p; (void)off; (void)n; abort();
}
esp_err_t nvs_open(const char *name, int mode, nvs_handle_t *handle) {
    assert(held && !strcmp(name, "store") && mode == NVS_READONLY);
    opens++; *handle = 1; return open_error;
}
esp_err_t nvs_get_u8(nvs_handle_t handle, const char *key, uint8_t *value) {
    assert(held && handle == 1);
    if (!strcmp(key, "cnt")) {
        if (!count_error) *value = count_value;
        return count_error;
    }
    assert(!strcmp(key, "alive"));
    if (!alive_error) *value = alive_value;
    return alive_error;
}
void nvs_close(nvs_handle_t handle) { assert(held && handle == 1); closes++; }
esp_err_t nvs_set_u8(nvs_handle_t handle, const char *key, uint8_t value) {
    (void)handle; (void)key; (void)value; abort();
}
esp_err_t nvs_commit(nvs_handle_t handle) { (void)handle; abort(); }
void *xSemaphoreCreateMutex(void) { creates++; return mutex_fail ? NULL : &mutex_object; }
int xSemaphoreTake(void *lock, int timeout) {
    assert((lock == &mutex_object || lock == &frame_lock) && timeout == 5000 && !held);
    takes++;
    if (lock_fail || (lock == &frame_lock && frame_lock_fail)) return 0;
    held = 1; active_lock = lock; return pdTRUE;
}
void xSemaphoreGive(void *lock) {
    assert((lock == &mutex_object || lock == &frame_lock) && held && active_lock == lock);
    held = 0; active_lock = NULL; gives++;
}
#include "store.c"
static void reset(void) {
    errors = warns = absent = open_error = count_error = alive_error = 0;
    creates = takes = gives = held = opens = closes = reads = read_fail = mutex_fail = lock_fail = 0;
    frame_lock_fail = frame_read_fail = frame_map_fail = frame_reads = 0; active_lock = NULL;
    s_lock = NULL; count_value = 1; alive_value = 1;
    part.size = sizeof(flash);
    memset(flash, 0xFF, sizeof(flash));
    for (unsigned i = 0; i < 8; i++) memcpy(flash + i * STORE_SLOT_SZ, fixture, sizeof(fixture));
    memcpy(before, flash, sizeof(flash));
}
static void check(store_boot_result_t expected, uint8_t bits) {
    uint8_t valid = 0xFF;
    assert(store_boot_discover(&valid) == expected && valid == bits);
    assert(!held && gives == takes - !!lock_fail);
    assert(closes == opens - !!open_error);
    assert(!memcmp(flash, before, sizeof(flash)));
}
int main(int argc, char **argv) {
    assert(argc == 4);
    FILE *f = fopen(argv[1], "rb");
    assert(f && fread(fixture, 1, sizeof(fixture), f) == sizeof(fixture));
    assert(fclose(f) == 0);
    f = fopen(argv[2], "rb");
    assert(f && fread(alternate, 1, sizeof(alternate), f) == sizeof(alternate));
    assert(fclose(f) == 0 && memcmp(fixture + 16, alternate + 16, 105984));
    f = fopen(argv[3], "rb");
    assert(f && fread(portrait, 1, sizeof(portrait), f) == sizeof(portrait));
    assert(fclose(f) == 0);
    reset(); check(STORE_BOOT_READY, 1); assert(reads == 105 && errors == 0 && warns == 0);
    assert(store_slot_phys(0) == 0 && store_slot_phys(1) == -1);
    for (int repeat = 0; repeat < 3; repeat++) check(STORE_BOOT_READY, 1);
    assert(creates == 1 && reads == 420);
    reset(); absent = 1; check(STORE_BOOT_EMPTY, 0); assert(!takes && !opens && !reads);
    reset(); part.size = STORE_SLOT_SZ - 1; check(STORE_BOOT_EMPTY, 0); assert(!reads && !opens);
    reset(); open_error = ESP_ERR_NVS_NOT_FOUND;
    check(STORE_BOOT_EMPTY, 0); assert(!reads && !errors);
    reset(); count_error = alive_error = ESP_ERR_NVS_NOT_FOUND;
    check(STORE_BOOT_EMPTY, 0); assert(!reads && !errors);
    reset(); count_value = 8; alive_value = 0;
    check(STORE_BOOT_EMPTY, 0); assert(!reads && !errors && warns);
    reset(); count_value = 3; alive_error = ESP_ERR_NVS_NOT_FOUND;
    check(STORE_BOOT_READY, 7); assert(store_slot_phys(2) == 2 && reads == 315);
    reset(); count_value = 9; alive_error = ESP_ERR_NVS_NOT_FOUND;
    check(STORE_BOOT_EMPTY, 0); assert(!reads && warns && !errors);
    reset(); count_value = 255; alive_value = 4;
    check(STORE_BOOT_READY, 1); assert(store_slot_phys(0) == 2 && warns && !errors);
    reset(); alive_value = 0xA4;
    check(STORE_BOOT_READY, 7);
    assert(store_slot_phys(0) == 2 && store_slot_phys(1) == 5 && store_slot_phys(2) == 7 && warns);
    reset(); alive_value = 0xA4; flash[2 * STORE_SLOT_SZ] = 0;
    memcpy(before, flash, sizeof(flash));
    check(STORE_BOOT_READY, 6); assert(store_slot_phys(1) == 5 && warns && !errors);
    reset(); part.size = 2 * STORE_SLOT_SZ + 100; alive_value = 0xFF; count_value = 8;
    check(STORE_BOOT_READY, 3); assert(store_slots() == 2 && reads == 210 && warns);
    reset(); part.size = 2 * STORE_SLOT_SZ; count_value = 3; alive_error = ESP_ERR_NVS_NOT_FOUND;
    check(STORE_BOOT_READY, 3); assert(warns && reads == 210);
    reset(); part.size = sizeof(flash) + STORE_SLOT_SZ; count_value = 8; alive_value = 0xFF;
    check(STORE_BOOT_READY, 0xFF); assert(store_slots() == 8 && reads == 840);
    const int bad_fields[] = {0, 1, 2, 3, 4, 6, 8, 14, 15};
    for (unsigned i = 0; i < sizeof(bad_fields) / sizeof(bad_fields[0]); i++) {
        reset(); flash[bad_fields[i]] ^= 0x80; memcpy(before, flash, sizeof(flash));
        check(STORE_BOOT_EMPTY, 0); assert(reads == 1 && warns && !errors);
    }
    reset(); flash[2] = 2; memcpy(before, flash, sizeof(flash));
    check(STORE_BOOT_EMPTY, 0); assert(reads == 1 && warns);
    const int bad_payload[] = {16, 16 + 50000, 105999};
    for (unsigned i = 0; i < sizeof(bad_payload) / sizeof(bad_payload[0]); i++) {
        reset(); flash[bad_payload[i]] ^= 1; memcpy(before, flash, sizeof(flash));
        check(STORE_BOOT_EMPTY, 0); assert(reads == 105 && warns && !errors);
    }
    reset(); mutex_fail = 1; check(STORE_BOOT_ERROR, 0); assert(errors && !takes && !opens);
    reset(); lock_fail = 1; check(STORE_BOOT_ERROR, 0); assert(errors && !gives && !opens);
    reset(); open_error = -8; check(STORE_BOOT_ERROR, 0); assert(errors && !reads);
    reset(); count_error = -8; check(STORE_BOOT_ERROR, 0); assert(errors && !reads);
    reset(); alive_error = -8; check(STORE_BOOT_ERROR, 0); assert(errors && !reads);
    const int failures[] = {1, 2, 105, 106};
    for (unsigned i = 0; i < sizeof(failures) / sizeof(failures[0]); i++) {
        reset(); alive_value = 3; count_value = 2; read_fail = failures[i];
        check(STORE_BOOT_ERROR, 0); assert(errors && reads == failures[i]);
    }
    puts("real store: readonly metadata, holes/capacity, complete CRC, bad slots and I/O separation PASS");
}
"""
        # Exercise the real execution -> store/CRC -> frame/mmap path in the same
        # flash harness; only SDK primitives and the physical panel are mocked.
        frame = (SRC / "frame.c").read_text()
        display = '#include <stdlib.h>\n' + frame[frame.index("static int frame_display_slot_common("):]
        rule = (SRC / "local_rule.c").read_text()
        execute = rule[rule.index("static bool minute_due("):
                       rule.index("static void worker(void *arg)")]
        display_mocks = r"""
#include <stdbool.h>
#define ESP_FAIL -1
#define ESP_ERR_NOT_FOUND 2
#define ESP_PARTITION_MMAP_DATA 0
typedef unsigned esp_partition_mmap_handle_t;
static void *s_fb_mutex = &frame_lock;
static uint16_t s_fw, s_fh;
static int s_cursor, maps, unmaps, displays, sleeps, display_fail, sleep_fail;
static int s_cron_minute = -1, s_cron_hour = -1;
static uint64_t s_last_minute;
static bool distinct_images;
static bool portrait_display;
static int alloc_fail, allocations, frees;
static void *rotate_alloc(size_t n) {
    assert(n == 105984); allocations++; return alloc_fail ? NULL : malloc(n);
}
static void rotate_free(void *p) { if (p) frees++; free(p); }
#define malloc rotate_alloc
#define free rotate_free
static const uint8_t *mapped_source;
static bool epd_frame_geom_ok(uint16_t w, uint16_t h, uint32_t len) {
    return w == 768 && h == 552 && len == 105984;
}
static int esp_partition_mmap(const esp_partition_t *p, uint32_t off, uint32_t n,
                             int type, const void **out, unsigned *handle) {
    assert(held && p == &part && n == STORE_SLOT_SZ && type == ESP_PARTITION_MMAP_DATA);
    assert(off <= part.size && n <= part.size - off);
    maps++;
    if (frame_map_fail) return -8;
    mapped_source = flash + off + 16; *out = flash + off; *handle = 123;
    return ESP_OK;
}
static void esp_partition_munmap(unsigned handle) {
    assert(held && handle == 123); unmaps++;
}
static int epd_display_2bpp_wh(const uint8_t *p, uint16_t w, uint16_t h) {
    assert(held && (portrait_display ? p != mapped_source : p == mapped_source) && w == 768 && h == 552);
    const uint8_t *expected = distinct_images && p == flash + 7 * STORE_SLOT_SZ + 16
                              ? alternate + 16 : fixture + 16;
    assert(!memcmp(p, expected, 105984));
    displays++; return display_fail;
}
static int epd_display_2bpp_wh_once(const uint8_t *p, uint16_t w, uint16_t h) {
    return epd_display_2bpp_wh(p, w, h);
}
static int epd_panel_deep_sleep(void) { assert(!held); sleeps++; return sleep_fail; }
"""
        integrated_cases = r"""
    reset(); alive_value = 0xA4; count_value = 3; s_cursor = 0;
    flash[2 * STORE_SLOT_SZ] = 0; memcpy(before, flash, sizeof(flash));
    maps = unmaps = displays = sleeps = display_fail = sleep_fail = 0;
    assert(execute_rule() == ESP_OK && s_cursor == 1 && mapped_source == flash + 5 * STORE_SLOT_SZ + 16);
    assert(execute_rule() == ESP_OK && s_cursor == 2 && mapped_source == flash + 7 * STORE_SLOT_SZ + 16);
    assert(execute_rule() == ESP_OK && s_cursor == 1);
    assert(creates == 1 && maps == 3 && unmaps == 3 && displays == 3 && sleeps == 3);
    display_fail = -1;
    assert(execute_rule() != ESP_OK && s_cursor == 1 && displays == 4 && sleeps == 3);
    display_fail = 0; sleep_fail = -1;
    assert(execute_rule() != ESP_OK && s_cursor == 1 && displays == 5 && sleeps == 4);
    sleep_fail = 0;
    assert(execute_rule() == ESP_OK && s_cursor == 2 && displays == 6 && sleeps == 5);
    assert(unmaps == maps && !held && gives == takes && !memcmp(flash, before, sizeof(flash)));
    read_fail = reads + 1;
    assert(execute_rule() != ESP_OK && s_cursor == 2 && displays == 6);
    read_fail = 0; alive_value = 0;
    assert(execute_rule() == ESP_ERR_NOT_FOUND && s_cursor == 2 && displays == 6);
    alive_value = 0x80; count_value = 1; s_cursor = -1;
    assert(execute_rule() == ESP_OK && s_cursor == 0);
    assert(execute_rule() == ESP_OK && s_cursor == 0);
    assert(mapped_source == flash + 7 * STORE_SLOT_SZ + 16 && displays == 8);
    assert(!held && gives == takes && maps == unmaps && creates == 1);
    assert(!memcmp(flash, before, sizeof(flash)));
    /* 故障只在完整CRC扫描成功后的frame准备阶段；同分钟不重试，下一分钟才恢复。 */
    for (int failure = 0; failure < 3; failure++) {
        reset(); alive_value = 0xA4; count_value = 3; s_cursor = 0; s_last_minute = 10;
        maps = unmaps = displays = sleeps = display_fail = sleep_fail = 0;
        frame_lock_fail = failure == 0;
        frame_read_fail = failure == 1;
        frame_map_fail = failure == 2;
        assert(minute_due(11) && execute_rule() == ESP_FAIL && s_cursor == 0);
        assert(errors == 1 && creates == 1 && opens == 1 && closes == 1);
        assert(!held && !active_lock && !displays && !sleeps && !unmaps);
        assert(frame_reads == (failure != 0) && maps == (failure == 2));
        assert(takes == 2 && gives == (failure == 0 ? 1 : 2));
        const int failed_reads = reads, failed_takes = takes;
        assert(!minute_due(11) && reads == failed_reads && takes == failed_takes);
        assert(!memcmp(flash, before, sizeof(flash)));

        frame_lock_fail = frame_read_fail = frame_map_fail = 0;
        assert(minute_due(12) && execute_rule() == ESP_OK && s_cursor == 1);
        assert(mapped_source == flash + 5 * STORE_SLOT_SZ + 16);
        assert(displays == 1 && sleeps == 1 && unmaps == 1 && maps == 1 + (failure == 2));
        assert(creates == 1 && !held && !active_lock);
        assert(gives == takes - (failure == 0) && !memcmp(flash, before, sizeof(flash)));
    }
    puts("P03 actual scan/frame preparation: lock/header/map failures, dedup and recovery PASS");
    reset(); alive_value = 0xA0; count_value = 2; s_cursor = -1; s_last_minute = 20;
    maps = unmaps = displays = sleeps = display_fail = sleep_fail = 0;
    distinct_images = true;
    memcpy(flash + 7 * STORE_SLOT_SZ, alternate, sizeof(alternate));
    memcpy(before, flash, sizeof(flash));
    /* 两张不同原图独立CRC，通过洞映射轮播；整payload断言包括首图白条所在区域。 */
    for (uint64_t minute = 21; minute <= 24; minute++) {
        assert(minute_due(minute) && execute_rule() == ESP_OK);
        assert(s_cursor == (int)((minute - 21) % 2));
        assert(mapped_source == flash + (s_cursor ? 7 : 5) * STORE_SLOT_SZ + 16);
        assert(!minute_due(minute) && displays == (int)(minute - 20));
    }
    display_fail = -1;
    assert(minute_due(25) && execute_rule() == ESP_FAIL && s_cursor == 1);
    assert(displays == 5 && sleeps == 4);
    display_fail = 0;
    assert(minute_due(26) && execute_rule() == ESP_OK && s_cursor == 0);
    assert(displays == 6 && sleeps == 5 && !memcmp(flash, before, sizeof(flash)));

    /* 模拟下一次扫描前另一张图尾部损坏，不重算CRC；只允许仍有效的原图。 */
    flash[7 * STORE_SLOT_SZ + 105999] ^= 1;
    memcpy(before, flash, sizeof(flash));
    assert(minute_due(27) && execute_rule() == ESP_OK && s_cursor == 0);
    assert(displays == 7 && sleeps == 6 && mapped_source == flash + 5 * STORE_SLOT_SZ + 16);
    assert(!memcmp(flash, before, sizeof(flash)));
    memcpy(flash + 7 * STORE_SLOT_SZ, alternate, sizeof(alternate));
    memcpy(before, flash, sizeof(flash));
    assert(minute_due(28) && execute_rule() == ESP_OK && s_cursor == 1);
    assert(displays == 8 && sleeps == 7 && mapped_source == flash + 7 * STORE_SLOT_SZ + 16);
    assert(maps == unmaps && takes == gives && creates == 1 && !held && !active_lock);
    assert(!memcmp(flash, before, sizeof(flash)));
    puts("P03 distinct original images: full pixels, minutes/wrap, failure and CRC exclusion PASS");
    reset(); distinct_images = false; portrait_display = true;
    alive_value = 0x80; count_value = 1; s_cursor = -1; s_last_minute = 30;
    maps = unmaps = displays = sleeps = display_fail = sleep_fail = 0;
    memcpy(flash + 7 * STORE_SLOT_SZ, portrait, sizeof(portrait));
    memcpy(before, flash, sizeof(flash));
    check(STORE_BOOT_EMPTY, 0); /* P02首图仍拒绝竖帧，不改变原格式门。 */
    uint8_t valid;
    assert(store_rotate_discover(&valid) == STORE_BOOT_READY && valid == 1);
    assert(minute_due(31) && execute_rule() == ESP_OK && s_cursor == 0);
    assert(displays == 1 && sleeps == 1 && allocations == 1 && frees == 1);
    s_cursor = -1; alloc_fail = 1;
    assert(minute_due(32) && execute_rule() == ESP_FAIL && s_cursor == -1);
    assert(displays == 1 && sleeps == 1 && allocations == 2 && frees == 1);
    assert(!minute_due(32));
    alloc_fail = 0; display_fail = -1;
    assert(minute_due(33) && execute_rule() == ESP_FAIL && s_cursor == -1);
    assert(displays == 2 && sleeps == 1 && allocations == 3 && frees == 2);
    display_fail = 0;
    assert(minute_due(34) && execute_rule() == ESP_OK && s_cursor == 0);
    assert(displays == 3 && sleeps == 2 && allocations == 4 && frees == 3);
    s_cursor = -1; sleep_fail = -1;
    assert(minute_due(35) && execute_rule() == ESP_FAIL && s_cursor == -1);
    assert(displays == 4 && sleeps == 3 && allocations == 5 && frees == 4);
    sleep_fail = 0;
    assert(minute_due(36) && execute_rule() == ESP_OK && s_cursor == 0);
    assert(displays == 5 && sleeps == 4 && allocations == 6 && frees == 5);
    assert(maps == unmaps && takes == gives && !held && !memcmp(flash, before, sizeof(flash)));
    flash[7 * STORE_SLOT_SZ + 105999] ^= 1;
    assert(store_rotate_discover(&valid) == STORE_BOOT_EMPTY && valid == 0);
    memcpy(flash + 7 * STORE_SLOT_SZ, portrait, sizeof(portrait));
    flash[7 * STORE_SLOT_SZ + 5] ^= 1; /* 553x768仍拒绝，不扩大到任意尺寸。 */
    assert(store_rotate_discover(&valid) == STORE_BOOT_EMPTY && valid == 0);
    puts("P03 portrait: full clockwise pixels, original CRC, allocation/failure cleanup and P02 gate PASS");
    puts("actual rotate -> readonly store/CRC/holes -> original frame/panel, cursor and failures PASS");
"""
        code = code.replace('#include "store.c"',
                            '#include "store.c"\n' + display_mocks + display + execute)
        code = code.replace('    puts("real store:', integrated_cases + '    puts("real store:')
        self.compile_run(code, args=(fixture, alternate, portrait))

    def test_actual_stored_display_failure_phase(self):
        frame = (SRC / "frame.c").read_text()
        display = '#include <stdlib.h>\n' + frame[frame.index("static int frame_display_slot_common("):]
        mocks = r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <stdint.h>
#define ESP_OK 0
#define pdTRUE 1
#define pdMS_TO_TICKS(n) (n)
#define STORE_MAGIC0 0xA5
#define STORE_MAGIC1 0x5A
#define STORE_SLOT_SZ 131072u
#define STORE_SLOT_MAX 8u
#define ESP_PARTITION_MMAP_DATA 0
typedef struct { unsigned size; } esp_partition_t;
typedef unsigned esp_partition_mmap_handle_t;
static esp_partition_t partition = {8 * STORE_SLOT_SZ};
static const char *TAG = "frame";
static void *s_fb_mutex = &partition;
static uint16_t s_fw, s_fh;
static uint8_t header[16] = {0xA5, 0x5A, 1, 1, 3, 0, 2, 40, 0, 1, 158, 0};
static int errors, takes, gives, maps, unmaps, displays, sleeps, held, reads, physical_slot = 5;
static int lock_error, missing, read_error, map_error, driver_error, sleep_error;
#define ESP_LOGE(tag, ...) ((void)(tag), errors++)
static int xSemaphoreTake(void *lock, int timeout) {
    assert(lock == &partition && timeout == 5000 && !held);
    takes++; if (lock_error) return 0; held = 1; return pdTRUE;
}
static void xSemaphoreGive(void *lock) { assert(lock == &partition && held); held = 0; gives++; }
static const esp_partition_t *store_part(void) { return missing ? NULL : &partition; }
static int store_slot_phys(int slot) { assert(slot == 1); return physical_slot; }
static int esp_partition_read(const esp_partition_t *p, uint32_t off, void *out, size_t n) {
    assert(held && p == &partition && off == 5 * STORE_SLOT_SZ && n == 16);
    reads++;
    if (read_error) return -1; __builtin_memcpy(out, header, n); return 0;
}
static bool epd_frame_geom_ok(uint16_t w, uint16_t h, uint32_t len) {
    return w == 768 && h == 552 && len == 105984;
}
static int esp_partition_mmap(const esp_partition_t *p, uint32_t off, uint32_t n,
                             int type, const void **out, unsigned *handle) {
    assert(held && p == &partition && off == 5 * STORE_SLOT_SZ && n == STORE_SLOT_SZ);
    assert(type == ESP_PARTITION_MMAP_DATA); maps++;
    if (map_error) return -1; *out = header; *handle = 123; return 0;
}
static void esp_partition_munmap(unsigned handle) { assert(held && handle == 123); unmaps++; }
static int epd_display_2bpp_wh(const uint8_t *p, uint16_t w, uint16_t h) {
    assert(held && p == header + 16 && w == 768 && h == 552);
    displays++; return driver_error;
}
static int epd_display_2bpp_wh_once(const uint8_t *p, uint16_t w, uint16_t h) {
    return epd_display_2bpp_wh(p, w, h);
}
static int epd_panel_deep_sleep(void) { assert(!held); sleeps++; return sleep_error; }
"""
        cases = r"""
static void reset(void) {
    errors = takes = gives = maps = unmaps = displays = sleeps = held = 0;
    reads = 0; physical_slot = 5; partition.size = 8 * STORE_SLOT_SZ;
    lock_error = missing = read_error = map_error = driver_error = sleep_error = 0;
}
int main(void) {
    bool started = true;
    reset(); lock_error = 1;
    assert(frame_display_boot_slot(1, &started) != 0 && !started && errors && !gives && !displays);
    reset(); missing = 1;
    assert(frame_display_boot_slot(1, &started) != 0 && !started && gives == 1 && !displays);
    reset(); read_error = 1;
    assert(frame_display_boot_slot(1, &started) != 0 && !started && gives == 1 && !maps);
    reset(); map_error = 1;
    assert(frame_display_boot_slot(1, &started) != 0 && !started && maps == 1 && !unmaps && gives == 1);
    reset(); driver_error = -1;
    assert(frame_display_boot_slot(1, &started) != 0 && started && displays == 1 && !sleeps);
    assert(unmaps == 1 && gives == 1);
    reset(); sleep_error = -1;
    assert(frame_display_boot_slot(1, &started) != 0 && started && displays == 1 && sleeps == 1);
    assert(unmaps == 1 && gives == 1);
    reset();
    assert(frame_display_boot_slot(1, &started) == 0 && started && displays == 1 && sleeps == 1);
    assert(unmaps == 1 && gives == 1 && !errors);
    reset();
    assert(frame_display_slot(1) == 0 && displays == 1 && sleeps == 1 && gives == 1);
    const int bad_physical[] = {-1, 8, 2147483647};
    for (unsigned i = 0; i < sizeof(bad_physical) / sizeof(bad_physical[0]); i++) {
        reset(); physical_slot = bad_physical[i];
        assert(frame_display_rotate_slot(1) != 0 && errors == 1 && gives == 1);
        assert(!held && !reads && !maps && !displays && !sleeps);
    }
    const unsigned short_partitions[] = {0, 5 * STORE_SLOT_SZ, 6 * STORE_SLOT_SZ - 1};
    for (unsigned i = 0; i < sizeof(short_partitions) / sizeof(short_partitions[0]); i++) {
        reset(); partition.size = short_partitions[i];
        assert(frame_display_rotate_slot(1) != 0 && errors == 1 && gives == 1);
        assert(!held && !reads && !maps && !displays && !sleeps);
    }
    reset(); partition.size = 6 * STORE_SLOT_SZ;
    assert(frame_display_rotate_slot(1) == 0 && reads == 1 && maps == 1 && displays == 1);
    assert(unmaps == 1 && gives == 1 && sleeps == 1 && !held && !errors);
    reset(); partition.size = 6 * STORE_SLOT_SZ - 1;
    assert(frame_display_boot_slot(1, &started) == 0 && started && displays == 1);
    reset(); partition.size = 6 * STORE_SLOT_SZ - 1;
    assert(frame_display_slot(1) == 0 && displays == 1);
    puts("real stored display: prepare/display phase, single map release and panel sleep PASS");
}
"""
        self.compile_run(mocks + display + cases)

    def test_actual_power_wake_gpio_failure(self):
        power = (SRC / "power.c").read_text()
        init = power[power.index("int power_init(void)"):
                     power.index("void power_activity(void)")]
        code = r"""
#include <assert.h>
#include <stdint.h>
#define ESP_OK 0
#define PIN_IDX_WAKE 1
#define PIN_IDX_ADC 0
#define GPIO_MODE_INPUT 0
#define GPIO_PULLUP_ENABLE 1
#define GPIO_PULLDOWN_DISABLE 0
#define GPIO_INTR_DISABLE 0
typedef int esp_err_t;
typedef struct { uint8_t v[8]; } pin_cfg_t;
typedef struct {
    uint64_t pin_bit_mask;
    int mode, pull_up_en, pull_down_en, intr_type;
} gpio_config_t;
static const char *TAG = "power";
static uint8_t s_wake_pin;
static int s_adc_ch, gpio_error, gpio_calls, adc_calls, activities, errors;
#define ESP_LOGE(tag, ...) ((void)(tag), errors++)
#define ESP_LOGI(tag, ...) ((void)(tag))
static const pin_cfg_t *settings_pins(void) {
    static const pin_cfg_t pins = {{0,5,4,6,7,1,3,10}};
    return &pins;
}
static int gpio_config(const gpio_config_t *cfg) {
    assert(cfg->pin_bit_mask == (1ULL << 5) && cfg->mode == GPIO_MODE_INPUT);
    assert(cfg->pull_up_en == GPIO_PULLUP_ENABLE &&
           cfg->pull_down_en == GPIO_PULLDOWN_DISABLE &&
           cfg->intr_type == GPIO_INTR_DISABLE);
    gpio_calls++; return gpio_error;
}
static void power_adc_init(void) { adc_calls++; }
static void power_activity(void) { activities++; }
"""
        cases = r"""
int main(void) {
    gpio_error = -1;
    assert(power_init() != 0 && gpio_calls == 1 && errors == 1);
    assert(adc_calls == 0 && activities == 0 && s_wake_pin == 5);
    gpio_error = 0;
    assert(power_init() == 0 && gpio_calls == 2 && errors == 1);
    assert(adc_calls == 1 && activities == 1 && s_wake_pin == 5);
}
"""
        self.compile_run(code + init + cases)

    def test_fpc_old_error_exit_keeps_adc_and_usb_monitor(self):
        power = (SRC / "power.c").read_text()
        main = (SRC / "main.c").read_text()
        startup = main[main.index("void app_main(void)"):]
        declarations_and_init = power[power.index("static const char *TAG"):
                                      power.index("void power_activity(void)")]
        lock_and_monitor = power[power.index("void power_lock_gpio_init(void)"):
                                 power.index("#else /* !MOINK_HAS_SELF_LOCK")]
        mocks = STARTUP_TEST
        for obsolete in (
            '#define MOINK_HW_MARKER "MOINK_HW_VARIANT:fly"\n',
            'static const char *TAG = "test";\n',
            'static void power_lock_gpio_init(void) {}\n',
            'static int power_lock_boot(void) { lock_calls++; return 0; }\n',
            'static int power_init(void) { return power_error; }\n',
            'static void power_usb_monitor_start(void) { monitor_calls++; }\n',
        ):
            self.assertIn(obsolete, mocks)
            mocks = mocks.replace(obsolete, "")
        mocks = mocks.replace("net_on, auto_on;", "net_on, auto_on, setup_done;")
        mocks = mocks.replace(
            'static int epd_init(void) { return epd_error; }',
            'static int epd_calls;\nstatic int epd_init(void) { epd_calls++; return epd_error; }')
        sdk = r"""
#include <stddef.h>
#include <string.h>
#include "board_variant.h"
#define RTC_DATA_ATTR
#define ESP_LOGI(tag, ...) ((void)(tag))
#define ESP_ERROR_CHECK(result) assert((result) == ESP_OK)
#define PIN_IDX_ADC 0
#define PIN_IDX_WAKE 1
#define GPIO_MODE_INPUT 0
#define GPIO_MODE_OUTPUT 1
#define GPIO_PULLUP_ENABLE 1
#define GPIO_PULLUP_DISABLE 0
#define GPIO_PULLDOWN_DISABLE 0
#define GPIO_INTR_DISABLE 0
#define ADC_UNIT_1 1
#define ADC_CHANNEL_0 0
#define ADC_ULP_MODE_DISABLE 0
#define ADC_ATTEN_DB_12 12
#define ADC_BITWIDTH_12 12
#define ESP_TIMER_TASK 0
#define ESP_RST_DEEPSLEEP 5
typedef int TickType_t;
typedef int adc_channel_t;
typedef int gpio_num_t;
typedef int esp_reset_reason_t;
typedef struct { int unit_id, ulp_mode; } adc_oneshot_unit_init_cfg_t;
typedef struct { int atten, bitwidth; } adc_oneshot_chan_cfg_t;
typedef void *adc_oneshot_unit_handle_t;
typedef struct { uint8_t v[8]; } pin_cfg_t;
typedef struct {
    uint64_t pin_bit_mask;
    int mode, pull_up_en, pull_down_en, intr_type;
} gpio_config_t;
typedef struct {
    void (*callback)(void *);
    void *arg;
    int dispatch_method;
    const char *name;
} esp_timer_create_args_t;
typedef struct {
    void (*callback)(void *);
    void *arg;
    bool active;
} timer_t;
typedef timer_t *esp_timer_handle_t;
static timer_t key_timer, usb_timer;
static int adc_object, adc_units, adc_channels, reads, gpio_calls, activities;
static int lock_level, boot_key, usb_inserted;
static const pin_cfg_t *settings_pins(void) {
    static const pin_cfg_t pins = {{MOINK_PIN_ADC, MOINK_PIN_WAKE}};
    return &pins;
}
static int gpio_config(const gpio_config_t *cfg) {
    gpio_calls++;
    if (gpio_calls == 3) {
        assert(cfg->mode == GPIO_MODE_INPUT &&
               cfg->pin_bit_mask == (1ULL << MOINK_PIN_WAKE));
        return -1; /* 错误注入只针对power_init，前置自锁判据正常运行。 */
    }
    return ESP_OK;
}
static int gpio_set_level(gpio_num_t pin, int level) {
    assert(pin == MOINK_PIN_SELF_LOCK);
    lock_level = level;
    return ESP_OK;
}
static int gpio_set_direction(gpio_num_t pin, int mode) {
    assert(pin == MOINK_PIN_SELF_LOCK && mode == GPIO_MODE_OUTPUT);
    return ESP_OK;
}
static int gpio_hold_dis(gpio_num_t pin) {
    assert(pin == MOINK_PIN_SELF_LOCK); return ESP_OK;
}
static void gpio_deep_sleep_hold_dis(void) {}
static int gpio_get_level(gpio_num_t pin) {
    assert(pin == MOINK_PIN_WAKE); return boot_key;
}
static esp_reset_reason_t esp_reset_reason(void) { return 1; }
static void esp_rom_delay_us(int us) { (void)us; }
static int64_t esp_timer_get_time(void) { return 0; }
static int esp_timer_create(const esp_timer_create_args_t *args,
                            esp_timer_handle_t *out) {
    *out = strcmp(args->name, "key_watch") == 0 ? &key_timer : &usb_timer;
    (*out)->callback = args->callback; (*out)->arg = args->arg;
    return ESP_OK;
}
static int esp_timer_stop(esp_timer_handle_t timer) {
    timer->active = false; return ESP_OK;
}
static int esp_timer_start_periodic(esp_timer_handle_t timer, int64_t us) {
    if (timer == &usb_timer) {
        assert(adc_units == 1 && adc_channels == 1 && us == 200000);
        monitor_calls++;
    } else assert(us == 20000);
    timer->active = true; return ESP_OK;
}
static int adc_oneshot_new_unit(const adc_oneshot_unit_init_cfg_t *cfg,
                                adc_oneshot_unit_handle_t *out) {
    assert(cfg->unit_id == ADC_UNIT_1 && cfg->ulp_mode == ADC_ULP_MODE_DISABLE);
    adc_units++; *out = &adc_object; return ESP_OK;
}
static int adc_oneshot_config_channel(adc_oneshot_unit_handle_t adc,
                                     adc_channel_t ch,
                                     const adc_oneshot_chan_cfg_t *cfg) {
    assert(adc == &adc_object && ch == MOINK_PIN_ADC);
    assert(cfg->atten == ADC_ATTEN_DB_12 && cfg->bitwidth == ADC_BITWIDTH_12);
    adc_channels++; return ESP_OK;
}
static int adc_oneshot_read(adc_oneshot_unit_handle_t adc, adc_channel_t ch, int *raw) {
    assert(adc == &adc_object && ch == MOINK_PIN_ADC);
    reads++; *raw = usb_inserted ? 3400 : 2500; return ESP_OK;
}
static void power_activity(void) { activities++; }
"""
        cases = r"""
static void poll_usb(void) {
    assert(usb_timer.active);
    usb_timer.callback(usb_timer.arg);
}
int main(void) {
    cfg.panel = 1; cfg.setup_done = 1;
    for (int pending = 0; pending <= 1; pending++) {
        s_lock_magic = 0; s_lock_want = 0; s_usb_pwr = false; s_usb_hits = 0;
        s_adc = NULL; s_key_timer = s_usb_timer = NULL;
        key_timer = (timer_t){0}; usb_timer = (timer_t){0};
        adc_units = adc_channels = reads = gpio_calls = activities = 0;
        monitor_calls = epd_calls = frame_calls = card_calls = 0;
        lock_level = 0; boot_key = pending ? 1 : 0; usb_inserted = 0;
        app_main();
        assert(gpio_calls == 3 && adc_units == 1 && adc_channels == 1);
        assert(monitor_calls == 1 && usb_timer.active && activities == 0);
        assert(epd_calls == 0 && frame_calls == 0 && card_calls == 0 && rule_calls == 0);
        if (pending) {
            assert(!power_self_locked() && lock_level == 0 && key_timer.active);
            poll_usb(); assert(reads == 0);
            boot_key = 0;
            key_timer.callback(key_timer.arg);
            assert(!key_timer.active);
        } else assert(!key_timer.active);
        assert(power_self_locked() && lock_level == 1 && !power_usb_powered());
        poll_usb(); assert(reads == 1 && power_self_locked());
        usb_inserted = 1;
        poll_usb(); poll_usb();
        assert(power_self_locked() && lock_level == 1);
        poll_usb();
        assert(!power_self_locked() && lock_level == 0 && power_usb_powered());
        assert(reads == 4 && usb_timer.active);
    }
}
"""
        self.compile_run(mocks + sdk + declarations_and_init + lock_and_monitor +
                         startup + cases, flags=("-DMOINK_HW=2",))

    def test_actual_frame_begin_capacity_gate(self):
        frame = (SRC / "frame.c").read_text()
        begin = frame[frame.index("int frame_blob_begin(size_t total)"):
                      frame.index("int frame_blob_append(")]
        mocks = r"""
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#define ESP_OK 0
#define pdTRUE 1
#define pdMS_TO_TICKS(n) (n)
typedef struct { size_t size; } partition_t;
static partition_t partition;
static const partition_t *s_scr = &partition;
static void *s_fb_mutex = &partition;
static uint32_t s_wr = 7, s_io_n = 9;
static int takes, gives, unmaps, erases, errors, erase_error;
static size_t erased;
static const char *TAG = "frame";
#define ESP_LOGE(tag, ...) ((void)(tag), errors++)
static int xSemaphoreTake(void *mutex, int timeout) {
    assert(mutex == &partition && timeout == 8000); takes++; return pdTRUE;
}
static void xSemaphoreGive(void *mutex) { assert(mutex == &partition); gives++; }
static void scr_unmap(void) { unmaps++; }
static int esp_partition_erase_range(const void *p, size_t offset, size_t size) {
    assert(p == &partition && offset == 0 && size <= partition.size);
    erased = size; erases++; return erase_error;
}
"""
        cases = r"""
int main(void) {
    partition.size = 131072;
    assert(frame_blob_begin(0) != 0);
    assert(frame_blob_begin(131073) != 0);
    partition.size = SIZE_MAX;
    assert(frame_blob_begin(SIZE_MAX) != 0);
    partition.size = 106000;
    assert(frame_blob_begin(106000) != 0); /* 整帧能放入但擦除对齐范围不足。 */
    assert(takes == 0 && unmaps == 0 && erases == 0 && gives == 0 && errors == 4);
    assert(s_wr == 7 && s_io_n == 9);
    partition.size = 131072;
    assert(frame_blob_begin(106000) == 0 && erased == 106496);
    assert(takes == 1 && unmaps == 1 && erases == 1 && gives == 0);
    assert(s_wr == 0 && s_io_n == 0);
    assert(frame_blob_begin(131072) == 0 && erased == 131072);
    s_wr = 7; s_io_n = 9; erase_error = -1;
    assert(frame_blob_begin(106000) != 0);
    assert(takes == 3 && unmaps == 3 && erases == 3 && gives == 1 && errors == 5);
    assert(s_wr == 7 && s_io_n == 9);
}
"""
        self.compile_run(mocks + begin + cases)

    def test_actual_frame_init_allocation_failures(self):
        frame = (SRC / "frame.c").read_text()
        init = frame[frame.index("int frame_init(void)"):
                     frame.index("void frame_wait(void)")]
        mocks = r"""
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
typedef void *SemaphoreHandle_t;
static SemaphoreHandle_t s_fb_mutex, s_frame_ready;
static const void *s_scr;
static uint16_t s_fw, s_fh;
static int missing_scratch, fail_allocation, allocations, deletes, errors, preallocs;
static const char *TAG = "frame";
#define ESP_LOGE(tag, ...) ((void)(tag), errors++)
#define ESP_LOGI(tag, ...) ((void)(tag))
static int mutex_object, ready_object;
static void frame_prealloc(void) {
    preallocs++;
    if (!missing_scratch) s_scr = &mutex_object;
    else errors++;
}
static SemaphoreHandle_t xSemaphoreCreateMutex(void) {
    allocations++;
    return fail_allocation == 1 ? NULL : &mutex_object;
}
static SemaphoreHandle_t xSemaphoreCreateBinary(void) {
    allocations++;
    return fail_allocation == 2 ? NULL : &ready_object;
}
static void vSemaphoreDelete(SemaphoreHandle_t handle) {
    assert(handle == &mutex_object);
    assert(s_fb_mutex == NULL && s_frame_ready == NULL);
    deletes++;
}
typedef struct { uint16_t w, h; } test_profile_t;
static const test_profile_t *epd_profile(void) {
    static const test_profile_t profile = {768, 552};
    return &profile;
}
"""
        cases = r"""
static void reset(void) {
    s_scr = s_fb_mutex = s_frame_ready = NULL;
    s_fw = s_fh = 0;
    missing_scratch = fail_allocation = allocations = deletes = errors = preallocs = 0;
}
int main(void) {
    reset(); missing_scratch = 1;
    assert(frame_init() != 0 && allocations == 0 && deletes == 0 && errors == 1);
    assert(s_fb_mutex == NULL && s_frame_ready == NULL && s_fw == 0 && s_fh == 0);
    for (int failure = 1; failure <= 2; failure++) {
        reset(); fail_allocation = failure;
        assert(frame_init() != 0 && allocations == failure && errors == 1);
        assert(deletes == (failure == 2));
        assert(s_fb_mutex == NULL && s_frame_ready == NULL && s_fw == 0 && s_fh == 0);
        /* 测试恢复调用只验证清理；实际app_main失败后直接停，不自动重试。 */
        fail_allocation = 0;
        assert(frame_init() == 0 && s_fb_mutex && s_frame_ready);
        assert(s_fw == 768 && s_fh == 552);
    }
    reset();
    assert(frame_init() == 0 && allocations == 2 && deletes == 0 && errors == 0);
    assert(s_fb_mutex == &mutex_object && s_frame_ready == &ready_object);
    assert(s_fw == 768 && s_fh == 552 && preallocs == 1);
}
"""
        self.compile_run(mocks + init + cases)

    def test_actual_commit_releases_resources_on_failure(self):
        frame = (SRC / "frame.c").read_text()
        commit = frame[frame.index("int frame_blob_commit_display_started("):
                       frame.index("/* ---------------- 生命周期")]
        mocks = r"""
#include <assert.h>
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
#define FRAME_HDR_LEN 16
static uint16_t s_fw, s_fh;
static int s_fb_mutex, flush_error, map_error, driver_error, sleep_error;
static int maps, displays, unmaps, releases, sleeps;
static uint8_t buffer[106000];
static int scr_flush(void) { return flush_error; }
static const uint8_t *frame_blob_map(void) {
    maps++; return map_error ? NULL : buffer;
}
static int epd_display_2bpp_wh(const uint8_t *p, int w, int h) {
    assert(p == buffer + FRAME_HDR_LEN && w == 768 && h == 552);
    displays++; return driver_error;
}
static void scr_unmap(void) { unmaps++; }
static void xSemaphoreGive(int mutex) { (void)mutex; releases++; }
static int epd_panel_deep_sleep(void) { sleeps++; return sleep_error; }
"""
        cases = r"""
int main(void) {
    for (int failure = 0; failure < 5; failure++) {
        maps = displays = unmaps = releases = sleeps = 0;
        flush_error = failure == 1;
        map_error = failure == 2;
        driver_error = failure == 3;
        sleep_error = failure == 4;
        bool started = true;
        int r = frame_blob_commit_display_started(768, 552, &started);
        assert(started == (failure == 0 || failure == 3 || failure == 4));
        assert((r == 0) == (failure == 0));
        assert(unmaps == 1 && releases == 1 && sleeps == (failure == 0 || failure == 4));
        assert(maps == (failure != 1));
        assert(displays == (failure == 0 || failure == 3 || failure == 4));
    }
}
"""
        self.compile_run(mocks + commit + cases)

    def test_real_driver_command_faults_reach_frame(self):
        for directory in ("driver", "freertos"):
            (self.work / directory).mkdir()
        (self.work / "esp_err.h").write_text(
            ERR_HEADER + "\n#include <assert.h>\n#define ESP_ERROR_CHECK(e) assert((e) == ESP_OK)\n")
        (self.work / "esp_log.h").write_text(
            LOG_HEADER + "\n#define ESP_LOGD(tag, ...) ((void)(tag))\n")
        (self.work / "driver/gpio.h").write_text("""
#ifndef TEST_GPIO_H
#define TEST_GPIO_H
#include <stdint.h>
typedef struct {
    uint64_t pin_bit_mask;
    int mode, pull_up_en, pull_down_en, intr_type;
} gpio_config_t;
#define GPIO_MODE_OUTPUT 1
#define GPIO_MODE_INPUT 0
#define GPIO_PULLUP_DISABLE 0
#define GPIO_PULLDOWN_DISABLE 0
#define GPIO_INTR_DISABLE 0
int gpio_set_level(int pin, int level);
int gpio_get_level(int pin);
int gpio_config(const gpio_config_t *config);
#endif
""")
        (self.work / "driver/spi_master.h").write_text("""
#include <stddef.h>
#include "esp_err.h"
typedef int spi_device_handle_t;
typedef struct { size_t length; const void *tx_buffer; } spi_transaction_t;
typedef struct {
    int mosi_io_num, miso_io_num, sclk_io_num, quadwp_io_num, quadhd_io_num, max_transfer_sz;
} spi_bus_config_t;
typedef struct { int clock_speed_hz, mode, spics_io_num, queue_size; } spi_device_interface_config_t;
#define SPI2_HOST 2
#define SPI_DMA_CH_AUTO 0
int spi_device_polling_transmit(spi_device_handle_t handle, spi_transaction_t *transaction);
int spi_bus_initialize(int host, const spi_bus_config_t *config, int dma);
int spi_bus_add_device(int host, const spi_device_interface_config_t *config, spi_device_handle_t *handle);
int spi_bus_free(int host);
""")
        (self.work / "esp_timer.h").write_text(
            "#include <stdint.h>\nint64_t esp_timer_get_time(void);\n")
        (self.work / "esp_rom_sys.h").write_text("void esp_rom_delay_us(unsigned us);\n")
        (self.work / "freertos/FreeRTOS.h").write_text("#define pdMS_TO_TICKS(ms) (ms)\n")
        (self.work / "freertos/task.h").write_text("void vTaskDelay(unsigned ticks);\n")
        frame = (SRC / "frame.c").read_text()
        commit = frame[frame.index("int frame_blob_commit_display_started("):
                       frame.index("/* ---------------- 生命周期")]
        display = '#include <stdlib.h>\n' + frame[frame.index("static int frame_display_slot_common("):]
        rule = (SRC / "local_rule.c").read_text()
        gate_and_execute = rule[rule.index("static bool minute_due("):
                                rule.index("static void worker(void *arg)")]
        code = r"""
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "epd_drv.c"
static int dc, cs = 1, current_cmd = -1, busy_reads, fail_cmd = -1, fail_data;
static int fail_at, cmd_counts[256], injected, busy_cmd = -2, no_edge;
static bool fail_first_only;
static int row_fail, rows, reset_count;
static int gpio_configs, gpio_fail_at, level_sets, level_fail_at;
static int bus_error, device_error, free_error, bus_calls, device_calls, free_calls;
static int rst_fail_level = -1, rst_calls;
static int gate_pin = -1, gate_level, gate_calls, release_calls, spi_calls;
static int release_error, gate_cmd = -1, gate_skip;
static int64_t clock_us;
static uint8_t blob[106000];
static uint16_t s_fw, s_fh;
static int s_fb_mutex, unmaps, releases, frame_maps;
#define FRAME_HDR_LEN 16

const pin_cfg_t *settings_pins(void) {
    static const pin_cfg_t pins = {{0, 5, 4, 6, 7, 1, 3, 10}};
    return &pins;
}
int gpio_config(const gpio_config_t *config) {
    (void)config; return ++gpio_configs == gpio_fail_at ? -1 : 0;
}
int gpio_set_level(int pin, int level) {
    if (++level_sets == level_fail_at) return -1;
    if (pin == 3) {
        rst_calls++;
        if (level == rst_fail_level) return -1;
    }
    if (pin == 7 && level == 1) {
        release_calls++;
        if (release_error && (gate_cmd < 0 || current_cmd == gate_cmd)) return release_error;
    }
    if (pin == gate_pin && level == gate_level &&
        (gate_cmd < 0 || current_cmd == gate_cmd)) {
        if (++gate_calls > gate_skip) return -7;
    }
    if (pin == 1) dc = level;
    if (pin == 7) cs = level;
    if (pin == 3 && level == 0) {
        reset_count++; current_cmd = -1; busy_reads = 0;
    }
    return 0;
}
int gpio_get_level(int pin) {
    assert(pin == 10);
    if (current_cmd == busy_cmd) return 0;
    if (current_cmd == 0x12) return no_edge ? 1 : (++busy_reads == 1 ? 0 : 1);
    return 1;
}
void vTaskDelay(unsigned ticks) { clock_us += (int64_t)ticks * 1000; }
void esp_rom_delay_us(unsigned us) { clock_us += us; }
int64_t esp_timer_get_time(void) { clock_us += 1000; return clock_us; }
int spi_bus_initialize(int host, const spi_bus_config_t *config, int dma) {
    (void)host; (void)config; (void)dma; bus_calls++; return bus_error;
}
int spi_bus_add_device(int host, const spi_device_interface_config_t *config, spi_device_handle_t *handle) {
    (void)host; (void)config; device_calls++;
    if (device_error) return device_error;
    *handle = 1; return 0;
}
int spi_bus_free(int host) { assert(host == SPI2_HOST); free_calls++; return free_error; }
int spi_device_polling_transmit(spi_device_handle_t handle, spi_transaction_t *t) {
    (void)handle;
    spi_calls++;
    assert(cs == 0);
    if (dc == 0) {
        assert(t->length == 8);
        current_cmd = *(const uint8_t *)t->tx_buffer;
        cmd_counts[current_cmd]++;
        busy_reads = 0;
    } else if (current_cmd == 0x10) {
        rows++;
        if (row_fail) { injected++; return -1; }
    }
    if (current_cmd == fail_cmd && dc == fail_data &&
        cmd_counts[current_cmd] >= fail_at && (!fail_first_only || injected == 0)) {
        injected++;
        return -1;
    }
    return 0;
}
static int scr_flush(void) { return 0; }
static const uint8_t *frame_blob_map(void) { frame_maps++; return blob; }
static void scr_unmap(void) { unmaps++; }
static void xSemaphoreGive(int mutex) { (void)mutex; releases++; }
static void reset_test(void) {
    memset(cmd_counts, 0, sizeof(cmd_counts));
    dc = 0; cs = 1; current_cmd = fail_cmd = -1;
    fail_data = 0; fail_at = 1; busy_cmd = -2; no_edge = 0;
    injected = busy_reads = rows = row_fail = reset_count = 0;
    clock_us = 0; unmaps = releases = frame_maps = 0;
    gpio_configs = gpio_fail_at = level_sets = level_fail_at = 0;
    bus_error = device_error = free_error = bus_calls = device_calls = free_calls = 0;
    rst_fail_level = -1; rst_calls = 0;
    gate_pin = -1; gate_level = gate_calls = release_calls = spi_calls = release_error = 0;
    gate_cmd = -1; gate_skip = 0;
    fail_first_only = false;
}
"""
        cases = r"""
static void assert_frame_failure(void) {
    assert(frame_blob_commit_display(768, 552) != 0);
    assert(unmaps == 1 && releases == 1 && frame_maps == 1 && cs == 1);
}
int main(void) {
    for (int failure = 1; failure <= 2; failure++) {
        reset_test(); gpio_fail_at = failure;
        assert(epd_init() != 0 && gpio_configs == failure);
        assert(bus_calls == 0 && device_calls == 0 && free_calls == 0);
    }
    for (int failure = 1; failure <= 3; failure++) {
        reset_test(); level_fail_at = failure;
        assert(epd_init() != 0 && level_sets == failure && gpio_configs == 1);
        assert(bus_calls == 0 && device_calls == 0 && free_calls == 0);
    }
    reset_test(); bus_error = -1;
    assert(epd_init() != 0 && bus_calls == 1 && device_calls == 0 && free_calls == 0);
    for (int cleanup_failure = 0; cleanup_failure <= 1; cleanup_failure++) {
        reset_test(); device_error = -1; free_error = -cleanup_failure;
        assert(epd_init() != 0 && bus_calls == 1 && device_calls == 1 && free_calls == 1);
    }
    reset_test();
    assert(epd_init() == 0);
    assert(gpio_configs == 2 && level_sets == 3 && bus_calls == 1);
    assert(device_calls == 1 && free_calls == 0);
    puts("real EPD init: 8 GPIO/SPI failure cases + success PASS");
    uint8_t command_data = 0x00;
    const int gates[][2] = {{1, 0}, {7, 0}, {1, 1}};
    for (unsigned i = 0; i < sizeof(gates) / sizeof(gates[0]); i++) {
        reset_test(); gate_pin = gates[i][0]; gate_level = gates[i][1];
        assert(epd_cmd(0x02, &command_data, 1) == -7);
        assert(gate_calls == 1 && release_calls == 1 && cs == 1);
        assert(spi_calls == (i == 2 ? 1 : 0));
        reset_test(); gate_pin = gates[i][0]; gate_level = gates[i][1]; release_error = -8;
        assert(epd_cmd(0x02, &command_data, 1) == -7);
        assert(gate_calls == 1 && release_calls == 1);
    }
    reset_test(); release_error = -8;
    assert(epd_cmd(0x02, &command_data, 1) == -8);
    assert(spi_calls == 2 && release_calls == 1);
    reset_test();
    assert(epd_cmd(0x02, &command_data, 1) == 0);
    assert(spi_calls == 2 && release_calls == 1 && cs == 1);
    puts("real command GPIO: 7 failure paths + success, first error retained PASS");
    int cases = 0;
    for (int panel = 0; panel <= 1; panel++) {
        assert(epd_set_panel(panel) == 0);
        const int pixel_gates[][2] = {{1, 1}, {7, 0}, {7, 1}};
        for (unsigned i = 0; i < sizeof(pixel_gates) / sizeof(pixel_gates[0]); i++) {
            reset_test(); gate_cmd = 0x10;
            gate_pin = pixel_gates[i][0]; gate_level = pixel_gates[i][1];
            gate_skip = i == 2 ? 1 : 0; /* 0x10命令自身先释放一次CS，不是像素收尾。 */
            assert(epd_write_frame_2bpp(blob + 16) != 0);
            assert(rows == (i == 2 ? (panel ? 552 : 1) : 0));
            assert(cmd_counts[0x12] == 0 && cmd_counts[0x02] == 0);
            reset_test(); gate_cmd = 0x10;
            gate_pin = pixel_gates[i][0]; gate_level = pixel_gates[i][1];
            gate_skip = i == 2 ? 1 : 0;
            assert(frame_blob_commit_display(768, 552) != 0);
            assert(unmaps == 1 && releases == 1);
            assert(cmd_counts[0x12] == 0 && cmd_counts[0x07] == 0);
            if (i != 2) assert(rows == 0 && cs == 1);
        }
        for (unsigned i = 0; i < sizeof(gates) / sizeof(gates[0]); i++) {
            reset_test(); gate_pin = gates[i][0]; gate_level = gates[i][1];
            assert_frame_failure();
            assert(gate_calls == 3 && rows == 0 && cmd_counts[0x12] == 0);
        }
        reset_test(); release_error = -8;
        assert(frame_blob_commit_display(768, 552) != 0);
        assert(unmaps == 1 && releases == 1 && rows == 0 && cmd_counts[0x12] == 0);
        const int finishing_commands[] = {0x02, 0x07};
        for (unsigned i = 0; i < sizeof(finishing_commands) / sizeof(finishing_commands[0]); i++) {
            for (int release = 0; release <= 1; release++) {
                reset_test(); gate_cmd = finishing_commands[i];
                if (release) release_error = -8;
                else { gate_pin = 1; gate_level = 1; }
                assert(frame_blob_commit_display(768, 552) != 0);
                assert(unmaps == 1 && releases == 1);
                assert(cmd_counts[0x12] == 1 && cmd_counts[0x02] == 1);
                assert(cmd_counts[0x07] == (gate_cmd == 0x07));
            }
        }
        for (int level = 0; level <= 1; level++) {
            reset_test(); rst_fail_level = level;
            assert(epd_panel_init() != 0 && rst_calls == level + 1);
            for (int command = 0; command < 256; command++) assert(cmd_counts[command] == 0);
            reset_test(); rst_fail_level = level;
            assert_frame_failure();
            assert(rst_calls == 3 * (level + 1) && rows == 0 && reset_count == 3 * level);
            for (int command = 0; command < 256; command++) assert(cmd_counts[command] == 0);
        }
        reset_test();
        assert(frame_blob_commit_display(768, 552) == 0);
        assert(cmd_counts[0x12] == 1 && cmd_counts[0x02] == 1 && cmd_counts[0x07] == 1);
        assert(unmaps == 1 && releases == 1 && rows == 552);
        int baseline[256];
        memcpy(baseline, cmd_counts, sizeof(baseline));
        reset_test();
        prepare_geom(768, 552);
        assert(epd_panel_init() == 0);
        int init_commands[256];
        memcpy(init_commands, cmd_counts, sizeof(init_commands));
        /* 单独调用真实初始化函数，避免后续同名命令的失败掩盖初始化吞错。 */
        for (int command = 0; command < 256; command++) {
            if (!init_commands[command]) continue;
            for (int data = 0; data <= 1; data++) {
                if (data && command == 0x04) continue;
                reset_test(); fail_cmd = command; fail_data = data;
                assert(epd_panel_init() != 0 && injected == 1 && cs == 1);
                cases++;
            }
        }
        const int write_commands[] = {0x04, 0x83, 0x10};
        for (unsigned i = 0; i < sizeof(write_commands) / sizeof(write_commands[0]); i++) {
            int command = write_commands[i];
            for (int data = 0; data <= 1; data++) {
                if (data && command != 0x83) continue;
                reset_test(); fail_cmd = command; fail_data = data;
                assert(epd_write_frame_2bpp(blob + 16) != 0);
                assert(injected == 1 && rows == 0 && cs == 1);
                cases++;
            }
        }
        /* 每个真实命令的命令/数据事务都注入；0x10只有命令事务，像素数据另测。 */
        for (int command = 0; command < 256; command++) {
            if (!baseline[command]) continue;
            for (int data = 0; data <= 1; data++) {
                if (data && (command == 0x04 || command == 0x10)) continue;
                reset_test(); fail_cmd = command; fail_data = data;
                assert_frame_failure();
                assert(injected > 0);
                if (command == 0x02 || command == 0x07) {
                    assert(cmd_counts[0x12] == 1 && cmd_counts[0x02] == 1);
                    assert(cmd_counts[0x07] == (command == 0x07));
                } else {
                    assert(cmd_counts[0x12] == (command == 0x12 ? 3 : 0));
                    assert(cmd_counts[0x02] == 0 && cmd_counts[0x07] == 0);
                }
                cases++;
            }
        }
        /* 多次上电/窗口的最后一次也必须被检查，不能仅覆盖初始化的同名命令。 */
        const int repeated[] = {0x04, 0x83, 0x10};
        for (unsigned i = 0; i < sizeof(repeated) / sizeof(repeated[0]); i++) {
            int command = repeated[i];
            for (int data = 0; data <= (command == 0x83); data++) {
                reset_test(); fail_cmd = command; fail_data = data;
                fail_at = baseline[command];
                assert_frame_failure();
                assert(injected > 0 && cmd_counts[0x12] == 0);
                cases++;
            }
        }
        reset_test(); row_fail = 1;
        assert_frame_failure();
        assert(injected > 0 && cmd_counts[0x12] == 0);
        cases++;
        /* 初始化、上电、刷新释放、关电释放及刷新无下降沿都不是成功。 */
        const int busy_phases[] = {-1, 0x04, 0x12, 0x02};
        for (unsigned i = 0; i < sizeof(busy_phases) / sizeof(busy_phases[0]); i++) {
            reset_test(); busy_cmd = busy_phases[i];
            assert_frame_failure();
            if (busy_cmd == 0x02)
                assert(cmd_counts[0x12] == 1 && cmd_counts[0x02] == 1 && cmd_counts[0x07] == 0);
            cases++;
        }
        reset_test(); no_edge = 1;
        assert_frame_failure();
        assert(cmd_counts[0x02] == 0 && cmd_counts[0x07] == 0);
        cases++;
    }
    /* A1专属函数第二次复位后的BUSY检查，以真实函数直接验证。 */
    reset_test(); busy_cmd = -1;
    assert(epd_panel_init_a1() != 0 && cmd_counts[0xAA] == 0);
    for (int level = 0; level <= 1; level++) {
        reset_test(); rst_fail_level = level;
        assert(epd_panel_init_a1() != 0 && rst_calls == level + 1);
        assert(cmd_counts[0xAA] == 0 && rows == 0);
    }
    puts("real RST: 10 A0/A1 reset failure paths, no command/refresh PASS");
    puts("real command GPIO/frame: 8 early failures + 8 finishing failures PASS");
    puts("real full-frame GPIO: 12 A0/A1 direct/frame pixel failure paths PASS");
    printf("real driver/SPI: %d command/data/BUSY cases + A1 init BUSY PASS\n", cases);
}
"""
        rotate_mocks = r"""
#define ESP_FAIL -1
#define ESP_ERR_NOT_FOUND 2
#define STORE_SLOT_MAX 8u
#define STORE_SLOT_SZ 131072u
#define STORE_MAGIC0 0xA5
#define STORE_MAGIC1 0x5A
#define ESP_PARTITION_MMAP_DATA 0
#define pdTRUE 1
typedef struct { unsigned size; } esp_partition_t;
typedef unsigned esp_partition_mmap_handle_t;
typedef enum { STORE_BOOT_ERROR = -1, STORE_BOOT_READY = 0, STORE_BOOT_EMPTY = 1 } store_boot_result_t;
static esp_partition_t rotate_partition = {8 * STORE_SLOT_SZ};
static int s_cursor, s_cron_minute = -1, s_cron_hour = -1;
static uint64_t s_last_minute;
static bool rotate_locked;
static store_boot_result_t store_rotate_discover(uint8_t *valid) {
    assert(!rotate_locked); *valid = 3; return STORE_BOOT_READY;
}
static const esp_partition_t *store_part(void) { return &rotate_partition; }
static int store_slot_phys(int slot) { assert(slot == 0 || slot == 1); return slot + 2; }
static int xSemaphoreTake(int mutex, int ticks) {
    (void)mutex; assert(ticks == 5000 && !rotate_locked); rotate_locked = true; return pdTRUE;
}
static int esp_partition_read(const esp_partition_t *p, uint32_t off, void *out, size_t n) {
    assert(rotate_locked && p == &rotate_partition && off == 3 * STORE_SLOT_SZ && n == 16);
    const uint8_t header[16] = {0xA5, 0x5A, 1, 1, 3, 0, 2, 40, 0, 1, 158, 0};
    memcpy(out, header, n); return 0;
}
static int esp_partition_mmap(const esp_partition_t *p, uint32_t off, uint32_t n,
                             int type, const void **out, unsigned *handle) {
    assert(rotate_locked && p == &rotate_partition && off == 3 * STORE_SLOT_SZ);
    assert(n == STORE_SLOT_SZ && type == ESP_PARTITION_MMAP_DATA);
    frame_maps++; *out = blob; *handle = 123; return 0;
}
static void esp_partition_munmap(unsigned handle) {
    assert(rotate_locked && handle == 123); unmaps++;
}
"""
        code = code.replace(
            'static void xSemaphoreGive(int mutex) { (void)mutex; releases++; }',
            'static bool rotate_locked;\n'
            'static void xSemaphoreGive(int mutex) { (void)mutex; releases++; rotate_locked = false; }')
        rotate_mocks = rotate_mocks.replace("static bool rotate_locked;\n", "")
        rotate_cases = r"""
    /* 首次refresh命令失败只注入一次：旧入口可第二次成功，P03必须立即失败。 */
    for (int panel = 0; panel <= 1; panel++) {
        assert(epd_set_panel((epd_panel_t)panel) == 0);
        reset_test(); fail_cmd = 0x12; fail_first_only = true;
        assert(epd_display_2bpp_wh(blob + 16, 768, 552) == 0);
        assert(injected == 1 && cmd_counts[0x12] == 2 && rows == 1104);

        reset_test(); fail_cmd = 0x12; fail_first_only = true;
        s_cursor = 0; s_last_minute = 10;
        assert(minute_due(11) && execute_rule() != ESP_OK);
        assert(injected == 1 && cmd_counts[0x12] == 1 && cmd_counts[0x10] == (panel ? 1 : 552));
        assert(rows == 552 && s_cursor == 0 && !rotate_locked);
        assert(unmaps == 1 && releases == 1 && frame_maps == 1);
        assert(cmd_counts[0x02] == 0 && cmd_counts[0x07] == 0);
        assert(!minute_due(11) && rows == 552 && cmd_counts[0x12] == 1);

        assert(minute_due(12) && execute_rule() == ESP_OK && s_cursor == 1);
        assert(cmd_counts[0x12] == 2 && rows == 1104 && injected == 1);
        assert(unmaps == 2 && releases == 2 && frame_maps == 2 && !rotate_locked);
        assert(cmd_counts[0x02] == 1 && cmd_counts[0x07] == 1);

        reset_test(); no_edge = 1; s_cursor = 0; s_last_minute = 20;
        assert(minute_due(21) && execute_rule() != ESP_OK && s_cursor == 0);
        assert(cmd_counts[0x12] == 1 && rows == 552 && !rotate_locked);
        assert(unmaps == 1 && releases == 1 && cmd_counts[0x02] == 0);
        assert(!minute_due(21));
        no_edge = 0;
        assert(minute_due(22) && execute_rule() == ESP_OK && s_cursor == 1);
        assert(cmd_counts[0x12] == 2 && rows == 1104 && unmaps == 2 && releases == 2);
    }
    puts("P03 actual execute/frame/full driver: first refresh failure no retry, cursor/next minute PASS");
"""
        cases = cases.replace('    puts("real RST:', rotate_cases + '    puts("real RST:')
        self.compile_run(code + commit + rotate_mocks + display + gate_and_execute + cases,
                         flags=("-DMOINK_HW=1",))

    def test_actual_readonly_settings_and_failures(self):
        (self.work / "esp_err.h").write_text(ERR_HEADER)
        (self.work / "esp_log.h").write_text(LOG_HEADER)
        (self.work / "nvs_flash.h").write_text('#include "esp_err.h"\n')
        (self.work / "nvs.h").write_text("""
#include <stdint.h>
#include <stddef.h>
#include "esp_err.h"
typedef int nvs_handle_t;
#define NVS_READONLY 0
static int open_error, read_error, closes, panel = 1, vrot = 1;
static const char *bad_key;
static int nvs_open(const char *name, int mode, nvs_handle_t *h) {
    (void)name; assert(mode == NVS_READONLY); *h = 1; return open_error;
}
static void nvs_close(nvs_handle_t h) { (void)h; closes++; }
static int nvs_get_u8(int h, const char *key, uint8_t *out) {
    (void)h;
    if (bad_key && !strcmp(key, bad_key)) return read_error;
    if (!strcmp(key, "panel")) { *out = panel; return ESP_OK; }
    if (!strcmp(key, "vrot")) { *out = vrot; return ESP_OK; }
    return ESP_ERR_NVS_NOT_FOUND;
}
static int nvs_get_u32(int h, const char *key, uint32_t *out) {
    (void)h; (void)key; (void)out; return ESP_ERR_NVS_NOT_FOUND;
}
static int nvs_get_str(int h, const char *key, char *out, size_t *n) {
    (void)h; (void)key; (void)out; (void)n; return ESP_ERR_NVS_NOT_FOUND;
}
static int nvs_get_blob(int h, const char *key, void *out, size_t *n) {
    (void)h; (void)key; (void)out; (void)n; return ESP_ERR_NVS_NOT_FOUND;
}
""")
        settings = (SRC / "settings.c").read_text()
        init = settings[settings.index("esp_err_t settings_init(void)"):
                        settings.index("const moink_settings_t *settings_get")]
        self.assertIn("nvs_open(NVS_NS, NVS_READONLY", init)
        self.assertIn("err == ESP_ERR_NVS_NOT_FOUND", init)
        self.assertNotRegex(init, r"\bnvs_(?:set_\w+|commit|erase_\w+)\s*\(")
        startup = (SRC / "main.c").read_text().split("void app_main(void)", 1)[1]
        self.assertNotIn("nvs_flash_erase(", startup)
        readonly_source = settings[:settings.index("static void store_u8")]
        cases = r"""
int main(void) {
    assert(settings_init() == ESP_OK);
    assert(settings_get()->panel == 1 && settings_get()->vrot == 1);
    assert(panel == 1 && vrot == 1);
    open_error = ESP_ERR_NVS_NOT_FOUND;
    assert(settings_init() == ESP_OK && settings_get()->panel == 0);
    open_error = -1;
    assert(settings_init() == -1);
    open_error = 0; read_error = -2; bad_key = "panel";
    assert(settings_init() == -2 && closes == 1);
    bad_key = "vrot";
    assert(settings_init() == -2 && closes == 2);
    bad_key = NULL; panel = 0;
    assert(settings_init() == ESP_OK && settings_get()->panel == 0);
    assert(panel == 0 && vrot == 1);
}
"""
        self.compile_run('#include <assert.h>\n#include <string.h>\n' +
                         readonly_source + cases, flags=("-DMOINK_HW=1",))


if __name__ == "__main__":
    unittest.main()
