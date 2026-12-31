# nano-moink · 墨水屏设备固件

一块 **768×552 的四色墨水屏** + **ESP32-C3**，把图片与信息留在身边；断电后画面保持。

[**本项目（nano-moink）**](https://github.com/geniusleft/nano-moink) 是从 [**atunverse/moink（墨印 · MoInk）**](https://github.com/atunverse/moink) fork 后独立发展的设备固件项目。沿用原作者 **atunverse / MoInk contributors** 的 ESP-IDF / FreeRTOS 固件和屏驱动基础，面向个人自用的 ESP32-C3 mini 与华为拆机四色屏，重构方向是 **轻设备、重服务器**。

本项目继续采用 **GPL-3.0**，保留上游作者及第三方组件的版权与许可，见 [许可与致谢](#许可与致谢)。

---

## 功能

固件基础支持 **768×552、2bpp 四色图片显示**、本地图库轮播，以及与板型匹配的屏驱动和供电控制。

项目设计以 **可配置调度、壁纸显示、通过服务器 [**nano-moink-server**](https://github.com/geniusleft/nano-moink-server) 获取业务画面** 为核心：

- [**本项目（nano-moink）**](https://github.com/geniusleft/nano-moink)承担有限规则、配置与上下文保存、图片校验和互斥显示；
- [**nano-moink-server**](https://github.com/geniusleft/nano-moink-server) 承担业务查询、计算、字体、模板与完整出图，并通过 USB / WiFi 与设备交互。
- [**nano-moink-server**](https://github.com/geniusleft/nano-moink-server) 包含 Web UI 与常驻后端，可部署在连接设备的电脑或局域网 NAS / 软路由上，不要求浏览器持续打开。

---

## 硬件

| 部件 | 规格 |
|---|---|
| 主控 | ESP32-C3（SuperMini / 飞线板 / 排线板 / 整合板），RISC-V 单核 160 MHz，无 PSRAM，4 MB Flash |
| 屏幕 | 768×552 四色墨水屏（黑 / 白 / 黄 / 红，2bpp），华为拆机屏（JDY79668 / JD79665 类）；**A0 / A1 两种驱动批次**，须与实机匹配 |
| 唤醒 / 复用按键 | 接 GND，低电平有效；内部上拉 +（新整合板）外部 10K 上拉到 3.3V、深睡 GPIO 唤醒 |
| 电池检测 | ADC 1M:1M 分压（×2.0），ADC 端建议并 100 nF 到地 |
| 供电自锁 | 仅自锁变体：GPIO2 → MOS 栅极（高 = 导通）；**FPC 12月改版自锁在 GPIO1**；飞线与新整合板**无自锁**（插电即开机） |
| 系统 LED | 仅新整合板（2026-12-24 版）：3.3V→5.1k→LED→GPIO2，低电平点亮；开机闪 2 下、活动闪烁、按键按下反馈、空闲 / 深睡熄灭 |
| 按键反馈灯 | 仅飞线版（SuperMini）：板载蓝灯 GPIO8，低电平亮，按键按下 / 唤醒闪 100 ms；新整合板复用系统 LED；FPC / 老整合板无 LED |

### 六类硬件版本（编译期固定，刷机时选择）

| 固件 env | 镜像 id | 名称 | 自锁脚 | 说明 |
|---|---|---|---|---|
| `moink_fly` | `fly` | 飞线版 | 无 | 原「默认」接法；无自锁，只有深睡 |
| `moink_fpc_old` | `fpc_old` | FPC 老排线 | GPIO2 | 无 CH213K；电池供电禁休眠（按关机）+ 200 ms USB 轮询防倒灌；唤醒 GPIO1 |
| `moink_fpc_new` | `fpc_new` | FPC 新排线 | GPIO2 | 带 CH213K 反向阻断；不轮询，允许深睡；唤醒 GPIO1 |
| `moink_fpc_dec` | `fpc_dec` | **FPC 12月改版** | **GPIO1** | 2026-12 改版（立创 `project_vsdyxtvl`）：带 CH213K；**GPIO1 / GPIO2 互换 → 唤醒 GPIO2、自锁 GPIO1**；其余同 FPC 新排线 |
| `moink_board_old` | `board_old` | 老整合板 | GPIO2 | 2026-12-24 之前的整合板；自锁 + 唤醒 GPIO1 |
| `moink_board_new` | `board_new` | 新整合板 | 无 | **2026-12-24 更新**：去掉自锁（插电即开机）；GPIO1 唤醒（外部 10K 上拉）；GPIO2 改系统 LED |

六类引脚表（固件编译期写死，不再有运行时接法 / 自定义引脚）：

| 信号 | 飞线版 | FPC 老 / 新排线 | **FPC 12月改版** | 整合板（老 / 新） | 约束 |
|---|---|---|---|---|---|
| SCK | GPIO4 | GPIO7 | GPIO7 | GPIO4 | 0..10 |
| MOSI（DIN） | GPIO6 | GPIO10 | GPIO10 | GPIO3 | 0..10 |
| CS | GPIO7 | GPIO6 | GPIO6 | GPIO5 | 0..10 |
| DC | GPIO1 | GPIO5 | GPIO5 | GPIO6 | 0..10 |
| RST | GPIO3 | GPIO4 | GPIO4 | GPIO7 | 0..10 |
| BUSY | GPIO10 | GPIO3 | GPIO3 | GPIO10 | 0..10 |
| 唤醒键 | GPIO5 | GPIO1 | **GPIO2** | GPIO1 | 仅 GPIO0..5（RTC 域） |
| 电池 ADC | GPIO0 | GPIO0 | GPIO0 | GPIO0 | 仅 GPIO0..4（ADC1） |
| 自锁 / LED | — | 自锁 GPIO2 | **自锁 GPIO1** | 老：自锁 GPIO2；新：LED GPIO2 | 仅对应硬件 |

- 刷机脚本先选择硬件版本（或指定 `--hw`），只写对应镜像；不要混用板型及引脚配置。
- 无自锁版本（飞线、新整合板）不能切断供电，仅支持深睡。FPC 老排线 USB 供电不自锁、不向电池倒灌；有自锁版本保留必要供电安全逻辑，无自锁版本不碰自锁脚。

---

## 快速开始

使用 Python 3.9+、PlatformIO（ESP-IDF 框架）与 esptool，在仓库根目录执行：

```bash
# 1) 编译全部 6 个硬件变体（也可只编一个 -e moink_board_new 等）
python -m platformio run
# 2) 打包六个变体的 merged / app 镜像并同步 flash_kit/
python tools/package_bins.py R1.5.1
# 3) 交互选择硬件版本、刷写方式与串口（C3 USB-Serial/JTAG）
python tools/flash_moink.py
```

打包版本应与所构建固件一致。刷机前核对六类硬件版本；整包刷写会清除设置、图库和 WiFi 记录，保留配置时选择脚本的「只刷固件」方式。老整合板按脚本提示按住按键，新整合板 / 飞线版不需要；不要用浏览器 WebSerial 刷写。

---

## 许可与致谢

本项目基于 [atunverse/moink](https://github.com/atunverse/moink)，继续以 **GNU General Public License v3.0（GPL-3.0）** 开源，完整条款见 [LICENSE](LICENSE)。保留原项目声明：Copyright (C) 2026 atunverse / MoInk contributors。fork 后的独立发展不改变上游作者及第三方贡献的版权归属。

第三方组件、参考项目与许可全文见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 与 `licenses/`：

- 字库：思源黑体 Source Han Sans CN Medium（SIL OFL 1.1），源文件不入库，生成脚本见 `tools/gen_font.py`；固件仅嵌入所用字形的轮廓子集。
- 驱动：`src/epd_drv.c` 源自社区 InkSight（MIT，`licenses/InkSight-MIT.txt`）；另参考 panyihang/3.98Inch-ESP32C3-EPD 的公开调试思路（未包含其源代码）。
- 提交 PR / 补丁默认表示同意按 GPL-3.0 授权并入本项目；作者保留其贡献的版权。
