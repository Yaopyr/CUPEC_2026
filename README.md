# CUPEC 2026 — 基于 TMR 线性传感器的高精度磁场测量系统

## 项目简介

第十二届全国大学生物理实验竞赛（创新）参赛作品。基于 ESP32-S3-WROOM-1-N16R8 主控模组、TMR265x 隧道磁阻传感器与 ADS1115 高精度 ADC，实现高精度磁场测量。支持 WiFi (TCP) 与双串口 (USB CDC + UART0) 多通道数据输出，配备 OLED 实时显示和滑动窗口降噪滤波，三轴步进电机自动扫描平台支持点扫描与线扫描两种模式。

## 环境要求

- **PlatformIO** (推荐使用 VS Code 扩展安装)
- **ESP32-S3-WROOM-1-N16R8** 主控模组
- 依赖库（见 `platformio.ini`）：
  - Adafruit ADS1X15
  - Adafruit SSD1306
  - Adafruit GFX Library

## 安装步骤

```bash
git clone https://github.com/Yaopyr/CUPEC_2026.git
cd CUPEC_2026/Code_2.0
```

使用 VS Code 打开项目文件夹，PlatformIO 扩展会自动安装依赖库。

## 运行方法

1. 修改 `src/config.h` 中的 `WIFI_STA_SSID` 和 `WIFI_STA_PASSWORD` 为你的路由器信息
2. 将主控板通过 USB 连接至电脑
3. 在 PlatformIO 工具栏中选择对应串口
4. 点击 **Upload and Monitor** 即可编译烧录并打开串口监视器
5. 串口监视器会打印 ESP32 获取到的局域网 IP 地址

> 如果不需要 WiFi 功能或连接失败，设备仍可通过串口正常工作。

---

## 使用说明

### 普通测量模式（默认）

上电后自动进入。

- **串口输出**：波特率 `115200`，格式 `B=±X.XXXGs F=1 T=XXXs`，USB CDC + UART0 双通道同步输出
- **WiFi 输出**：ESP32 STA 连接路由器，TCP Server 端口 8888
- **降噪切换**：按下 PCB 上 SW1 按钮打开/关闭 8 样本滑动窗口均值滤波
- **OLED 显示**：运行时间、磁场值（Gs）、滤波状态、通信通道

### 扫描控制模式

通过串口（115200 baud）或 WiFi TCP 发送 JSON 命令控制扫描平台。

#### 命令参考

| 命令 | 说明 | 示例 |
|------|------|------|
| `{"cmd":"home"}` | **归零**：所有轴回到软件零点 | — |
| `{"cmd":"stop"}` | **停止**：立即停止所有电机并释放 | — |
| `{"cmd":"move","x":5,"speed":500}` | **相对位移**：x/y/z 任意组合，speed 可选 | 前进 5mm |
| `{"cmd":"move","x":-5}` | 负值表示反向移动 | 后退 5mm |
| `{"cmd":"scan_point","x":50,"y":50,"res":1,"speed":500}` | **点扫描**：逐点驻留 200ms 采样，X 轴回零单向 | 50×50mm, 1mm 分辨率 |
| `{"cmd":"scan_line","x":100,"y":100,"res":1,"speed":2000}` | **线扫描**：X 轴连续移动，基于位置追赶采样，X 轴回零单向 | 100×100mm |
| `{"cmd":"config","x":100,"y":100,"z":186}` | **配置软件限位**：动态修改平台行程 | — |
| `{"cmd":"wifi","ssid":"...","password":"..."}` | **动态修改 WiFi 凭据** | — |

**高级参数**：`scan_point` 和 `scan_line` 支持 `x0/y0/x1/y1` 指定扫描区域起止点，`resx/resy` 分轴分辨率。返回速度与扫描速度相同。

**扫描数据格式**：`SCAN,X=10.000,Y=5.000,Z=2.000,B=125.300`，完成后输出 `SCAN,DONE`。传感器异常（掉线/饱和）时输出 `B=ERR`，普通模式实时数据也标记为 `B=ERR`。

**扫描模式**：X 轴回零单向扫描。每行 X 轴从零点正向扫描采集数据，行间快速返回零点（不采集），下一行重新正向出发。这消除了蛇形扫描的网格不对齐问题。

#### 典型操作流程

```json
// 1. 归零
{"cmd":"home"}

// 2. 测试电机
{"cmd":"move","x":5,"speed":50}
{"cmd":"move","x":-5,"speed":50}

// 3. 小范围点扫测试（20×20mm, 2mm 分辨率）
{"cmd":"scan_point","x":20,"y":20,"z":0,"res":2,"speed":500}

// 4. 全平台线扫
{"cmd":"scan_line","x":100,"y":100,"z":10,"res":1,"speed":2000}

// 5. 随时停止
{"cmd":"stop"}
```

---

## 项目结构

```
Code_2.0/
├── platformio.ini            # PlatformIO 项目配置（含库依赖）
├── src/
│   ├── config.h              # 硬件引脚定义与全部可调参数
│   ├── main.cpp              # 主程序入口 — 调度核心
│   ├── sensor.h/cpp          # ADS1115 + TMR265x 传感器采集
│   ├── filter.h/cpp          # 滑动窗口均值滤波（O(1)）
│   ├── display.h/cpp         # OLED 128×64 显示驱动
│   ├── button.h/cpp          # 物理按钮消抖处理
│   ├── stepper.h/cpp         # 步进电机 LEDC PWM 驱动（S-Curve 加减速）
│   ├── scanner.h/cpp         # 扫描控制器 — JSON 命令路由 + 9 阶段状态机 + 输出缓冲
│   └── wifi_server.h/cpp     # WiFi STA + TCP Server（端口 8888）
├── host_app/                 # 上位机应用（Python/PyQt6）
│   ├── main.py               # 应用入口
│   ├── app/
│   │   ├── main_window.py              # 主窗口
│   │   ├── communication/              # 通信层（串口 + WiFi TCP）
│   │   ├── panels/                     # 面板（控制 / 热力图 / 分析）
│   │   │   ├── control_panel.py        # 设备连接 / 电机 / 扫描控制
│   │   │   ├── heatmap_panel.py        # 2D 磁场热力图（含基线校正）
│   │   │   └── analysis_panel.py       # 统计 / 截面曲线（支持叠加显示）
│   │   ├── models/
│   │   │   ├── data_store.py           # 数据存储与热力图网格生成
│   │   │   └── baseline.py             # 多项式基线校正算法
│   │   └── utils/protocol.py           # 协议定义与命令构建
│   ├── build_exe.py                    # PyInstaller 打包脚本
│   ├── requirements.txt                # Python 依赖
│   └── dist/                           # 可执行文件发布
├── docs/                     # 项目文档
│   ├── 项目工作流程.md        # 详细工作流程说明
│   ├── workflow-logic.md     # 代码逻辑详解
│   ├── config参数详解.md      # config.h 参数参考
│   ├── 上位机使用指南.md      # 上位机完整使用手册
│   └── 基线校正原理.md        # 多项式基线校正算法原理与调参
└── Means/                    # 硬件参考（数据手册、PCB 网表等）
```

## 硬件架构

| 功能 | 芯片/器件 | 连接引脚 |
|------|----------|---------|
| 主控 | ESP32-S3-WROOM-1-N16R8 | — |
| ADC | ADS1115 (U2) | I2C1: GPIO9(SDA) / GPIO10(SCL), 地址 0x49 |
| 传感器 | TMR265x | 差分通道 AIN0(VOUT3) - AIN1(VREF3) |
| 显示 | OLED 128×64 (SSD1306) | I2C0: GPIO14(SDA) / GPIO13(SCL) |
| 按钮 | SW1 (降噪切换) | GPIO4, 内部上拉, 按下→GND |
| X 轴电机 | 步进电机 | EN=GPIO8, STEP=GPIO11(LEDC_CH0), DIR=GPIO12 |
| Y 轴电机 | 步进电机 | EN=GPIO15, STEP=GPIO16(LEDC_CH1), DIR=GPIO17 |
| Z 轴电机 | 步进电机 | EN=GPIO18, STEP=GPIO21(LEDC_CH2), DIR=GPIO38 |

- **双 I2C 总线**：ADC (I2C1) 和 OLED (I2C0) 独立总线，避免相互阻塞
- **ADS1115 增益**：GAIN_FOUR (±1.024V)，差分输入 VOUT3-VREF3
- **传感器灵敏度**：`TMR_SENSITIVITY = 10.89 mV/Gs`（3.3 mV/V/Gs × 3.3V，可校准）
- **数据输出**：USB CDC + UART0 COM 口 (GPIO43/44) + WiFi TCP 三通道同步
- **扫描输出缓冲**：64 条环形缓冲区，解耦采样与发送，溢出自动告警
- **传感器故障处理**：ADS1115 掉线/I2C 故障时返回 `NAN`，主循环保留上次有效值并每 30s 自动重连；ADC 饱和（`|raw| ≥ 32700`）标记无效并输出 `B=ERR`
- **点扫描驻留平均**：200ms 驻留期内累积滤波值取平均（而非仅取最后一个值），充分利用驻留时间提升噪声抑制

## 电机速度曲线

每个电机运行采用 **S-Curve（smoothstep）** 加速：

```
频率 ↑                ╱‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾
f_target ─ ─ ─ ─ ╱
                ╱
f_start ──── ●
              ←── 加速区(≥600ms) ──→←── 匀速区 ──→
```

1. **S-Curve 加速**：从 200Hz 以 smoothstep 曲线加速至目标频率，最短 600ms（高速自动延长，~5000 Hz/s）
2. **匀速**：以目标频率恒速运行，直到到达目标位置
3. **方向切换**：停止 PWM → 等待 2000μs 机械振荡衰减 → 切换方向 → 重新 S-Curve 加速

**smoothstep 公式**：`f(t) = 3t² - 2t³`，一阶导数在 t=0 和 t=1 处为零，加速度平滑无突变。

**LEDC 驱动**：8-bit 分辨率 (312.5kHz 基础频率)，带频率校准补偿硬件取整误差。20ms 频率更新节流防止脉冲毛刺。

**步数追踪**：`update()` 中使用小数累加器 `_stepFraction` 累积高频 loop 下的部分步，消除 `(long)(freq × dt + 0.5)` 截断取整导致的小步丢失。否则 loop 频率 >2000Hz 时每帧 `freq × dt < 0.5`，软件位置永不增长，PWM 持续运行导致电机冲过目标位后堵转失步。

**速度补偿**：>1000Hz 时 stepper 追加补偿步数（≤2500: +5.0%, >2500: +4.3%），抵消高频 LEDC 毛刺导致的丢步。≤1000Hz 不补偿（Z 轴实测会过冲）。补偿步数仅加到物理驱动目标 `_targetPos`，到站时 `_currentPos` 归位到原始目标 `_rawTargetPos`，确保多次移动不累积漂移。补偿目标被零位钳位无条件限制（`_targetPos < 0` 时强制归零），防止负向补偿越界导致归零丢步。归零时强制设置速度为 `MOTOR_DEFAULT_FREQ_HZ`（1000Hz），关闭补偿。

---

## 可调参数（config.h）

### 步进电机参数

| 宏 | 默认值 | 说明 |
|----|--------|------|
| `MOTOR_STEPS_PER_MM_X` | 52.88 | X 轴每毫米步数（实测校准） |
| `MOTOR_STEPS_PER_MM_Y` | 557.3 | Y 轴每毫米步数（实测校准，10mm 命令→9mm 实际） |
| `MOTOR_STEPS_PER_MM_Z` | 52.88 | Z 轴每毫米步数 |
| `MOTOR_DEFAULT_FREQ_HZ` | 1000 | 默认步进频率 |
| `MOTOR_MIN_FREQ_HZ` | 10 | 最低频率 |
| `MOTOR_MAX_FREQ_HZ` | 20000 | 最高频率（丢步临界 × 0.7） |
| `MOTOR_ACCEL_START_HZ` | 200 | 启停最低频率 |
| `MOTOR_ACCEL_RAMP_MS` | 600 | S-Curve 加速最短时间，高速自动延长 |
| `MOTOR_DIR_SWITCH_DELAY_US` | 2000 | 方向切换机械振荡等待 |

### 扫描平台参数

| 宏 | 默认值 | 说明 |
|----|--------|------|
| `SCAN_PLATFORM_X_MM` | 100.0 | X 轴平台行程 |
| `SCAN_PLATFORM_Y_MM` | 100.0 | Y 轴平台行程 |
| `SCAN_PLATFORM_Z_MM` | 186.0 | Z 轴平台行程 |
| `SCAN_DEFAULT_RESOLUTION_MM` | 1.0 | 默认扫描分辨率 |
| `SCAN_MAX_RESOLUTION_MM` | 10.0 | 最大允许分辨率 |

### 传感器/滤波参数

| 宏 | 值 | 说明 |
|----|-----|------|
| `TMR_SUPPLY_VOLTAGE` | 3.3 | TMR265x 供电电压（V） |
| `TMR_SENSITIVITY` | 10.89 | 有效灵敏度（mV/Gs）= 3.3 mV/V/Gs × 3.3V，可校准 |
| `ADC_GAIN` | GAIN_FOUR | ADS1115 增益（满量程 ±1.024V） |
| `FILTER_WINDOW_SIZE` | 8 | 滑动窗口样本数 |
| `FILTER_SAMPLE_INTERVAL_MS` | 10 | 传感器采样间隔（ms） |
| `DATA_SEND_INTERVAL_MS` | 100 | 普通模式数据发送间隔（ms） |

### WiFi / 通信参数

| 宏 | 默认值 | 说明 |
|----|--------|------|
| `WIFI_STA_SSID` | 见 config.h | WiFi SSID |
| `WIFI_STA_PASSWORD` | 见 config.h | WiFi 密码 |
| `WIFI_TCP_PORT` | 8888 | TCP Server 端口 |
| `OUTPUT_BUFFER_SIZE` | 64 | 扫描输出环形缓冲区容量（条） |

---

## 上位机

`CUPEC_Controller.exe` 基于 Python/PyQt6 + pyqtgraph + qt-material 开发，采用 Material Design 浅色主题（`light_blue.xml`）。

### 功能面板

| 面板 | 功能 |
|------|------|
| **设备连接** | 串口（自动扫描 COM 口）或 WiFi（输入 IP:8888），状态标签高亮 |
| **电机控制** | 三轴独立点动、归零、停止，按钮语义配色 |
| **扫描控制** | 点扫/线扫、范围/分辨率/速度设置、启动/终止 |
| **热力图** | 实时 2D 磁场热力图（inferno 色图，百分位裁剪），**基线校正**开关 |
| **分析面板** | 统计（min/max/mean/std/峰峰值/中位数）、截面曲线（原始/校正叠加显示）、实时趋势 |
| **数据导出** | CSV 格式（X/Y/Z/B 四列） |

### 基线校正

勾选热力图面板的"基线校正"复选框，系统将对每一行数据使用最小二乘法拟合低阶多项式（默认 3 阶），从原始信号中减去拟合曲线以消除金属块残余磁性导致的基准漂移。截面曲线图中以蓝色实线显示校正后数据、灰色虚线显示原始数据，便于对比。

### 运行与打包

```bash
# 开发模式
pip install -r host_app/requirements.txt
python host_app/main.py

# 打包为 exe
cd host_app
python build_exe.py
# 输出: host_app/dist/CUPEC_Controller.exe (约 53 MB)
```

---

## 校准指南

**校准顺序很重要**，请严格按以下步骤操作。

### Step 1: STEPS_PER_MM（必做）

1. 归零后发命令 `{"cmd":"move","x":50,"speed":200}`
2. 用直尺测量实际移动距离 D
3. `新值 = 当前值 × (50 / D)`
4. 重复 2-3 次直到误差 < 0.5%

### Step 2: 最高可靠频率

1. 从 500Hz 逐步增加，发 `{"cmd":"move","x":50,"speed":500}` 等
2. 听声音判断是否丢步
3. `安全最高频率 = 丢步临界 × 0.7`，填入 `MOTOR_MAX_FREQ_HZ`

### Step 3: 平台尺寸

1. 归零后手动将平台移到机械零点，发 `{"cmd":"home"}`
2. 低速移到机械终点，记录最大行程
3. 填入 `SCAN_PLATFORM_X/Y/Z_MM`
4. 验证：`{"cmd":"move","x":999,"speed":500}` 应在边界自动停止

### Step 4: 传感器灵敏度

1. 将传感器置于已知磁场中（标准永磁体或参考高斯计）
2. 记录读数 `B_read` 和标准值 `B_real`
3. `新灵敏度因子 = 3.3 × (B_real / B_read)`，修改 `TMR_SENSITIVITY` 表达式

---

## 性能参数

| 指标 | 数值 |
|------|------|
| ADC 分辨率 | 16 位（ADS1115） |
| 传感器量程 | ±500 Gs (TMR2652D) / ±1000 Gs (TMR2651D) |
| 采样间隔 | 10ms（100 SPS 等效） |
| 滤波算法 | 滑动窗口均值滤波（8 样本，O(1)） |
| LEDC PWM 分辨率 | 8-bit（312.5kHz 基础频率） |
| 电机频率范围 | 10 Hz ~ 20 kHz |
| 加速度斜坡 | S-Curve（smoothstep），600ms 动态延长 |
| 数据输出 | WiFi TCP + 双串口三通道同步 |
| 扫描方式 | 点扫（200ms 驻留）+ 线扫（位置追赶采样），X 轴回零单向 |

---

## 故障排查

| 现象 | 可能原因 | 解决 |
|------|---------|------|
| 上电后电机抖动不转 | 启始频率过高或加速不足 | 降低 `MOTOR_ACCEL_START_HZ` 或加大 `MOTOR_ACCEL_RAMP_MS` |
| move 命令无效 | 位移量为 0 | 确保 x/y/z 参数不为 0 |
| 电机方向相反 | DIR 接线反了 | 交换电机 A+/A- 或 B+/B- |
| 串口无输出 | 波特率不对或 USB 枚举未完成 | 上电后等 1 秒再打开监视器，波特率 115200 |
| WiFi 连接失败 | SSID/密码错误或信号弱 | 设备仍可通过串口工作 |
| ADS1115 检测失败 | I2C 接线松动或地址错 | 检查 GPIO9(SDA) / GPIO10(SCL) 和地址 0x49 |
| 扫描缓冲区溢出 | 数据产出速度超过发送速度 | 降低扫描速度或分辨率 |
| 磁场读数偏差大 | 灵敏度未校准 | 用标准磁场校准 `TMR_SENSITIVITY` |
| 磁场输出 `B=ERR` | ADS1115 掉线/I2C 故障/ADC 饱和 | 检查 I2C 接线，确认传感器量程是否超限 |
| 归零点偏移/丢步 | 高速下补偿步数越过物理零位 | 归零前确认速度 ≤1000Hz，检查 `MOTOR_STEPS_PER_MM` |
| 电机走过头（多走） | loop 频率过高导致步数截断为 0 | 已修复（小数累加器），如仍出现请报告固件版本 |
