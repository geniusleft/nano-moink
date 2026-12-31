#ifndef MOINK_POWER_H
#define MOINK_POWER_H

#include <stdint.h>
#include <stdbool.h>

/*
 * 电源管理：保留电池 ADC、板型自锁安全与历史唤醒来源查询；主控深睡已退出。
 *
 * 历史空闲/档期接口暂留兼容，不能重新启用主控深睡；面板休眠不受影响。
 */

/* 配置唤醒键输入 + 电池 ADC。 */
void power_init(void);

/* 重置空闲计时（任何上传 / 请求都调用）。 */
void power_activity(void);

/* 本次是否为定时器唤醒（决定是否套用短窗口）。 */
void power_set_auto_wake(bool v);

/* 历史自动任务完成标记；活动调用已移除，保留旧状态兼容，不再有回睡消费者。 */
void power_auto_work_done(void);

/* R1.4.3-17：按键唤醒不刷新也不重置节奏 —— 记下「原定下次刷新的剩余档期」，
   回睡时按它挂定时器（跨深睡用 RTC 时刻记，见 power.c）。 */
void power_keep_auto_schedule(void);

/* 节奏 / 唤醒间隔被重新设置：旧档期作废。 */
void power_schedule_reset(void);

/* 当前唤醒原因位图（esp_sleep_get_wakeup_causes()）。 */
uint32_t power_wakeup_causes(void);

/* 消费并清除历史软重启 RTC 标记；旧主动重启已停用，不再生成新标记。 */
bool power_take_soft_restart(void);

/* 兼容查询：主控深睡已退出，恒为 false。 */
bool power_should_sleep(void);

/* 长阻塞操作（整屏刷新 / 清残影）期间把自己钉住：计数 >0 时空闲超时一律不触发。
   必须成对调用，且每条返回路径都要 end()。 */
void power_busy_begin(void);
void power_busy_end(void);

/* 兼容入口：显式记录主控深睡已退出并返回，不改 WiFi/自锁电平。 */
void power_enter_deep_sleep(void);

/* 释放自锁电池通路；外部供电或无自锁板型绝不再兜底进入主控深睡。 */
void power_self_lock_off(void);

/* 电池电压 mV 粗测（分压 1M:1M，×2.0；满量程需按板实测标定）。 */
int power_battery_mv(void);

/* ---------------- R1.3.6 供电来源判定（USB 5V 防倒灌电池） ----------------
 *
 * 背景：排线板上电池经背靠背 AO3401 接 VSYS，栅极由 GPIO2 驱动（高 = 导通）。
 *       插 USB 时若自锁导通，5 V 会直接压在电芯上（3~4 A，无 CC/CV）。
 *       详见 docs/方案-USB供电防倒灌-自锁门控.md
 *
 * 判据：
 *   冷启动 —— 只认按键：电池到 VSYS 的唯一路径是「按住按键」，USB 上电没人按键
 *             ⇒ 按键已松即判 USB，不自锁。不读电压（不猜板型，未配置时也安全）。
 *   运行中 —— ★ 2026-11-17：只有 FPC 老排线（gpio_preset=排线 且 line_ver=OLD）
 *             才在自锁态每 200 ms 采一次，连续 3 次 > 4500 mV 即释放自锁；
 *             其余硬件连定时器都不建（默认档无自锁电路、整合板硬件侧已处理、
 *             新排线 CH213K 已反向阻断且 ADC 接 VSYS，轮询反而会误断电池）。
 *   复位   —— RTC_DATA_ATTR 记自锁意图，区分冷启动 / 深睡唤醒 / 软复位-WDT-OTA。
 */

/* app_main 最前面：把自锁脚定成输出低（不导通），等判据决定。 */
void power_lock_gpio_init(void);

/* 读出上电来源并决定是否导通自锁；返回 true = 已自锁（电池供电）。
   必须在 nvs_flash_init() + settings_init() 之后调用（要读运行时唤醒脚）。 */
bool power_lock_boot(void);

/* 释放自锁（切断电池通路，改由 USB 供电）。可重入。 */
void power_lock_release(void);

/* 旧主动重启已停用：显式记录拒绝，不用深睡或 esp_restart 替代，不修改自锁。 */
void power_restart(void);

/* 当前是否处于自锁（电池供电）状态。 */
bool power_self_locked(void);

/* 当前是否判定为 USB 供电。 */
bool power_usb_powered(void);

/* 原始读数（不做 4600 mV 上限过滤，USB 时能读到 ~5000）。仅供运行期轮询使用。 */
int power_vsys_mv(void);

/* 启动 200 ms 轮询（内部按板型/排线版本决定是否真的采样）。 */
void power_usb_monitor_start(void);

#endif /* MOINK_POWER_H */
