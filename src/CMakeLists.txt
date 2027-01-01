cmake_minimum_required(VERSION 3.16)

set(MOINK_SRCS
    "main.c" "epd_drv.c" "settings.c" "netif_ap.c"
    "frame.c" "power.c" "store.c" "net_fetch.c"
    "rotation.c" "font_bitmap.c" "manual_canvas.c" "fb.c" "ui.c"
    "netdata.c" "screen.c" "status_led.c" "boot_card.c" "local_rule.c")

idf_component_register(
    SRCS ${MOINK_SRCS}
    INCLUDE_DIRS "."
    PRIV_REQUIRES driver nvs_flash esp_wifi esp_netif esp_event
                  esp_http_server esp_adc esp_hw_support
                  spi_flash esp_partition esp_timer lwip
)

# 旧控制页不再内嵌；HTTP 依赖暂留给 frame 的既有类型与实现，避免误删共享核心。
# PIO 的 ESP-IDF 集成不记录版本头的隐式依赖，故改版本号必触发全部源文件重编。
set_property(SOURCE ${MOINK_SRCS} APPEND PROPERTY OBJECT_DEPENDS
             "${CMAKE_CURRENT_SOURCE_DIR}/version.h")
