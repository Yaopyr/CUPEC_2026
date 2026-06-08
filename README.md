# CUPEC 2026 — 基于TMR线性传感器的高精度磁场测量系统

## 项目简介

本项目为第十二届全国大学生物理实验竞赛（创新）参赛作品，基于ESP32-S3-WROOM-1-N16R8 主控模组、TMR265x隧道磁阻传感器与ADS1115高精度ADC，实现高精度磁场测量。系统支持BLE蓝牙与串口双通道数据输出，配备OLED实时显示和滑动窗口降噪滤波，并支持三轴步进电机自动扫描平台。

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

1. 将主控板通过 USB 连接至电脑
2. 在 PlatformIO 工具栏中选择对应串口
3. 点击 **Upload and Monitor** 即可编译烧录并打开串口监视器

---

## 使用说明

### 普通测量模式（默认）

上电后自动进入，无需任何操作。

- **蓝牙连接**：设备名称 `CUPEC-TMR-Meter`，使用 BLE 调试工具连接后可接收实时磁场数据
- **串口输出**：波特率 `115200`，数据格式 `B=±X.XXXGs F=1 T=XXXs`
- **降噪切换**：按下 PCB 上 SW1 按钮即可打开/关闭滑动窗口均值滤波，OLED 屏上会实时显示开关状态
- **OLED 显示**：实时显示系统运行时间（时:分:秒）、当前磁场值（高斯 Gs）、降噪状态、采样间隔

### 扫描控制模式

通过串口（115200 baud）或 BLE 发送 JSON 命令控制扫描平台。

**数据输出格式**：扫描期间每条数据格式为 `SCAN,X=10.0,Y=5.0,Z=2.0,B=125.300`，扫描完成后输出 `SCAN,DONE`。

**OLED 显示**：扫描期间切换为进度百分比 + 当前位置（X, Y）+ 实时磁场值 + 进度条。

#### 命令参考

| 命令 | 说明 | 示例 |
|------|------|------|
| `{"cmd":"move","x":5,"speed":50}` | **相对位移**：从当前位置移动 | x/y/z 任意组合，speed 可选 |
| `{"cmd":"home"}` | 回零 | 所有轴物理移动到软件零点(0,0,0)，到位后停止 |
| `{"cmd":"stop"}` | 停止 | 立即停止所有电机，**释放电机** |
| `{"cmd":"scan_point","x":50,"y":50,"z":10,"res":1,"speed":500}` | S形点扫 | x/y/z=扫描范围(mm), res=分辨率(mm), speed=频率(Hz) |
| `{"cmd":"scan_line","x":100,"y":100,"z":10,"res":1,"speed":2000}` | S形线扫 | 同上（X轴连续移动定时采样，每100ms一次） |
| `{"cmd":"config","x":100,"y":100,"z":50}` | 配置软件限位 | 设置平台各轴行程(mm) |

> `move` 命令为**相对位移**。`x=5` 表示从当前位置前进 5mm；`x=-5` 表示后退 5mm。超出平台边界自动钳位。

#### 典型操作流程

```json
# 1. 归零
{"cmd":"home"}

# 2. 测试电机（低速前进 5mm，再后退 5mm）
{"cmd":"move","x":5,"speed":50}
{"cmd":"move","x":-5,"speed":50}

# 3. 小范围点扫测试（20×20mm, 2mm分辨率, 500Hz）
{"cmd":"scan_point","x":20,"y":20,"z":0,"res":2,"speed":500}

# 4. 全平台线扫
{"cmd":"scan_line","x":100,"y":100,"z":10,"res":1,"speed":1000}

# 5. 随时停止
{"cmd":"stop"}
```

---

## 项目结构

```
Code_2.0/
├── platformio.ini        # PlatformIO 项目配置（含库依赖）
├── src/
│   ├── config.h          # 硬件引脚定义与全部可调参数
│   ├── main.cpp          # 主程序入口 — 调度核心
│   ├── sensor.h/cpp      # ADS1115 + TMR265x 传感器采集
│   ├── filter.h/cpp      # 滑动窗口均值滤波（O(1)）
│   ├── display.h/cpp     # OLED 128×64 显示驱动
│   ├── button.h/cpp      # 物理按钮消抖处理
│   ├── stepper.h/cpp     # 步进电机 LEDC PWM 驱动（含加速/减速斜坡，X轴53mm边界自动减速）
│   └── scanner.h/cpp     # 扫描控制器 — JSON 解析 + S形状态机
├── lib/
│   └── BLE/
│       └── BLE.h/cpp     # BLE 蓝牙通信（BLE2902 CCCD 订阅检测）
├── host_app/             # 上位机应用（Python/PyQt5）
│   ├── main.py           # 应用入口
│   ├── app/
│   │   ├── main_window.py              # 主窗口
│   │   ├── communication/              # 通信层（串口 + BLE）
│   │   ├── panels/                     # 面板（控制/分析/热力图）
│   │   ├── models/data_store.py        # 数据存储模型
│   │   └── utils/protocol.py           # 通信协议定义与解析
│   └── dist/             # 可执行文件发布
└── Means/                # 硬件参考（数据手册、PCB网表等）
```

---

## 硬件架构

| 功能 | 芯片/器件 | 连接引脚 |
|------|----------|---------|
| 主控 | ESP32-S3-WROOM-1-N16R8 | — |
| ADC | ADS1115 (U2) | I2C1: GPIO9(SDA) / GPIO10(SCL), 地址 0x49 |
| 传感器 | TMR265x | 差分通道 AIN0(VOUT3) - AIN1(VREF3) |
| 显示 | OLED 128×64 (SSD1306) | I2C0: GPIO14(SDA) / GPIO13(SCL) |
| 按钮 | SW1 (降噪切换) | GPIO4, 内部上拉, 按下→GND |
| X轴电机 | 步进电机 | EN=GPIO8, STEP=GPIO11(LEDC_CH0), DIR=GPIO12 |
| Y轴电机 | 步进电机 | EN=GPIO15, STEP=GPIO16(LEDC_CH1), DIR=GPIO17 |
| Z轴电机 | 步进电机 | EN=GPIO18, STEP=GPIO21(LEDC_CH2), DIR=GPIO38 |

- **双 I2C 总线**：ADC 和 OLED 使用独立 I2C 总线，避免地址冲突
- **ADS1115 增益**：8倍（GAIN_EIGHT），满量程 ±0.512V
- **差分输入**：VOUT3 - VREF3（零磁场时差分电压接近零）

## 电机速度曲线

每个电机运行采用 **S-Curve（Hermite 平滑插值）** 速度曲线，消除加减速起止时的加速度突变：

1. **S-Curve 加速阶段** (`MOTOR_ACCEL_RAMP_MS=150ms`)：从起始频率 200Hz 以 S 形曲线加速至目标频率，smoothstep 保证起止端加速度为零
2. **匀速阶段**：以目标频率恒速运行
3. **S-Curve 减速阶段** (`MOTOR_DECEL_ZONE_MM=3mm`)：距目标位置 3mm 时开始以 S 形曲线减速，到达时速降至 200Hz 停止
4. **方向切换缓冲**：端点反转时先 S-Curve 降速 → 停止 → 等待机械振荡衰减(`MOTOR_DIR_SWITCH_DELAY_US=2000us`) → S-Curve 加速至目标速度，避免换向机械顿挫

对于 X 轴（平台边界 53mm），当移动接近 53mm 时，电机会在最后 3mm 自动减速，确保在边界处平稳停止，防止机械冲击。相关参数可在 `config.h` 中调整：

```cpp
#define MOTOR_DECEL_ZONE_MM       3.0f   // 减速区长度(mm)
#define MOTOR_ACCEL_START_HZ      200    // 启停最低频率
#define MOTOR_ACCEL_RAMP_MS       150    // 加速斜坡时间(ms)
#define MOTOR_DECEL_RAMP_MS       150    // 减速斜坡时间(ms)
#define MOTOR_DIR_SWITCH_DELAY_US 2000   // 方向切换缓冲延时(us)
```
- **速度算法**：`smoothstep(t) = 3t² - 2t³`，一阶导在 t=0 和 t=1 处为零，确保加速度平缓过渡
- **电机驱动**：EN 高电平使能（LOW=休眠），STEP LEDC PWM（上升沿=1步=1.8°），DIR 控制方向
- **限位方式**：纯软件限位（通过平台尺寸和步数计算边界）

---

## 可调参数（config.h）

### 步进电机参数

| 宏 | 默认值 | 说明 |
|----|--------|------|
| `MOTOR_STEPS_PER_MM` | 6.25 | **需校准**：每毫米对应步数。公式 = (200步/圈 × 细分) ÷ 导程(mm)。当前: (200×1/4)÷8=6.25, ATD5984 1/4微步 |
| `MOTOR_DEFAULT_FREQ_HZ` | 1000 | 默认步进频率（200 RPM） |
| `MOTOR_MIN_FREQ_HZ` | 10 | 最低频率 |
| `MOTOR_MAX_FREQ_HZ` | 20000 | 最高频率 |
| `MOTOR_ACCEL_START_HZ` | 200 | 加速度起始频率（电机从静止可靠启动的速度） |
| `MOTOR_ACCEL_RAMP_MS` | 150 | S-Curve 加速斜坡时间（ms），越长越平缓 |
| `MOTOR_DECEL_RAMP_MS` | 150 | S-Curve 减速斜坡时间（ms），方向切换降速也使用此参数 |
| `MOTOR_DIR_SWITCH_DELAY_US` | 2000 | 方向切换后机械振荡衰减等待时间（us） |
| `MOTOR_DECEL_ZONE_MM` | 3.0 | 减速区长度（mm），距目标此距离时开始 S-Curve 减速 |

### LEDC PWM 配置

| 宏 | 值 | 说明 |
|----|-----|------|
| `MOTOR_LEDC_RESOLUTION` | 14 | 14-bit 分辨率 |
| `MOTOR_LEDC_DUTY_50` | 8192 | 50% 占空比 |

### 扫描平台参数

| 宏 | 默认值 | 说明 |
|----|--------|------|
| `SCAN_PLATFORM_X_MM` | 115.0 | X 轴平台行程（mm），单程 718 步 |
| `SCAN_PLATFORM_Y_MM` | 132.0 | Y 轴平台行程（mm），单程 825 步 |
| `SCAN_PLATFORM_Z_MM` | 80.0 | Z 轴平台行程（mm） |
| `SCAN_DEFAULT_RESOLUTION_MM` | 1.0 | 默认扫描分辨率（mm） |

### 传感器/滤波参数

| 宏 | 值 | 说明 |
|----|-----|------|
| `TMR_SENSITIVITY` | 3.3 | 传感器灵敏度（mV/Gs），**需根据芯片实际编程值校准** |
| `FILTER_WINDOW_SIZE` | 8 | 滑动窗口样本数 |
| `FILTER_SAMPLE_INTERVAL_MS` | 10 | 传感器采样间隔（ms） |
| `DATA_SEND_INTERVAL_MS` | 100 | 数据发送间隔（ms） |

---

## 校准指南

校准的目标是让软件中配置的参数与实际机械平台匹配，确保限位准确、运行平稳、测量精确。**校准顺序很重要**，请严格按照以下步骤操作。

### 前置准备

1. 确保平台已上电，串口监视器波特率 `115200`
2. 准备一把直尺（量程 ≥ 平台最大行程）
3. 将所有轴手动移动到中间位置，避免首次校准时撞到机械尽头

---

### 第一步：校准 MOTOR_STEPS_PER_MM（必做）

**这是所有参数的基础**。该值决定了命令移动 1mm 实际走多少步，直接关系到限位是否准确。

公式：`MOTOR_STEPS_PER_MM = 200 ÷ 丝杆导程(mm)`

但由于驱动器细分设置，实际值往往与公式不同，建议实测。

**测试步骤**：

```json
{"cmd":"home"}
{"cmd":"move","x":10,"speed":200}
```

用直尺测量 X 轴实际移动距离 D（mm），计算新的 `MOTOR_STEPS_PER_MM`：

```
新值 = 当前值 × (10 / D)
```

例如：命令 10mm，实际只走了 8mm → `35.5 × 10/8 ≈ 44.4`

修改 `config.h` 中的 `MOTOR_STEPS_PER_MM`，重新编译烧录后再次测试验证。建议测试 3 次取平均值。

> 每个轴的导程可能不同，如果各轴丝杆不同，需修改 `stepper.cpp` 中每个轴的步数计算逻辑。

---

### 第二步：确定速度范围

#### 2.1 测试最低可靠频率（MOTOR_ACCEL_START_HZ）

电机从静止启动需要足够大的转矩。频率越低转矩越大，但过慢可能引起共振。

**测试步骤**：

```json
{"cmd":"move","x":5,"speed":10}
```

从 `speed` = 10Hz 开始，每次提高 20~30Hz，反复测试。找到电机能**可靠启动、不丢步**的最低频率，记为 `实测最低频率`。

如果当前 200Hz 能可靠启动就无需修改。如果 200Hz 有时会抖动/丢步，建议降低到 150~180Hz。

修改 `config.h`：`#define MOTOR_ACCEL_START_HZ <实测最低频率>`

#### 2.2 测试最高可靠频率（MOTOR_MAX_FREQ_HZ）

**测试步骤**：

```json
{"cmd":"move","x":50,"speed":500}
```

从 500Hz 开始，每次增加 1000~2000Hz，行走距离至少 30mm。边观察边听，如果出现以下现象说明已丢步：
- 电机声音异常（卡顿、尖锐啸叫）
- 实际移动距离明显小于预期
- 电机停转但仍然发出高频噪声

找到丢步临界频率 X Hz，**安全最高频率 = X × 0.7**（留 30% 余量）。

例如：16000Hz 开始丢步 → 安全最高频率 = `16000 × 0.7 ≈ 11000Hz`

修改 `config.h`：`#define MOTOR_MAX_FREQ_HZ <安全最高频率>`

> 不同轴的电机/驱动器/负载可能不同，建议各轴分别测试，取最保守值。

---

### 第三步：调整加速度（MOTOR_ACCEL_RAMP_MS）

加速度斜坡时间越长启动越平缓，但响应越慢。需要在平顺性和响应速度之间平衡。

**测试步骤**：

```json
{"cmd":"move","x":20,"speed":2000}
```

观察电机启动瞬间是否抖动。如果抖动明显，增大 `MOTOR_ACCEL_RAMP_MS`（每次 +50ms）；如果觉得启动太慢，适当减小。

修改 `config.h`：`#define MOTOR_ACCEL_RAMP_MS <合适值>`

> 加速度起始频率（`MOTOR_ACCEL_START_HZ`）到目标频率的过渡是线性的。如果第二步中降低了起始频率，可能需要相应增加斜坡时间。

---

### 第四步：测量平台尺寸 — 限位核心（必做）

这是软件限位的核心参数。电机没有物理限位开关，系统通过步数 × 步距计算位置来限制移动范围。因此 **必须先完成第一步（STEPS_PER_MM 校准）**。

**测试步骤**：

1. **先归零**：
   ```json
   {"cmd":"home"}
   ```

2. **手动将平台移动到机械零点**（靠一侧机械尽头），发送 `{"cmd":"home"}` 设置当前位置为原点

3. **低速移动到机械终点**（确保不丢步）：
   ```json
   {"cmd":"move","x":150,"speed":200}
   ```
   逐渐增大 x 的值，直到到达机械尽头。记录该方向的最大行程。

4. **反方向同样测试**：
   ```json
   {"cmd":"home"}
   {"cmd":"move","x":-150,"speed":200}
   ```

5. **对 Y、Z 轴重复上述步骤**

最终测量值填入 `config.h`：

```cpp
#define SCAN_PLATFORM_X_MM     <X轴实测行程>
#define SCAN_PLATFORM_Y_MM     <Y轴实测行程>
#define SCAN_PLATFORM_Z_MM     <Z轴实测行程>
```

6. **验证限位是否生效**：
   ```json
   {"cmd":"move","x":999,"speed":500}
   ```
   如果限位正确，电机会在平台边界停止（不超出机械行程）。若电机撞到机械尽头，说明平台尺寸设置过大，需要减小。

> 也可以运行时通过 `config` 命令临时调整，调好后记下数值同步到 `config.h`：
> ```json
> {"cmd":"config","x":150,"y":150,"z":80}
> ```

---

### 第五步：校准传感器灵敏度（TMR_SENSITIVITY）

`TMR_SENSITIVITY` 决定了磁场值的缩放系数。不同型号/批次的 TMR265x 芯片灵敏度可能略有偏差。

**测试步骤**：

1. 将传感器置于已知强度的磁场中（如标准永磁体表面，或使用高斯计作为参考）
2. 记录串口/BLE 输出的磁场读数 `B_read`（单位 Gs）
3. 记录参考高斯计的读数 `B_real`（单位 Gs）
4. 计算新值：

```
新值 = 当前值 × (B_real / B_read)
```

例如：当前 3.3，读数显示 95Gs，实际应为 100Gs → `3.3 × 100/95 ≈ 3.474`

> 如果没有高斯计，也可以通过 TMR265x 数据手册中指定的典型灵敏度作为初始值，再用上述方法微调。

修改 `config.h`：`#define TMR_SENSITIVITY <校准值>f`

---

### 第六步：调整扫描分辨率（SCAN_DEFAULT_RESOLUTION_MM）

根据实际扫描需求调整：
- **粗扫**：`2.0` ~ `5.0` mm，速度快，用于初步定位
- **精细扫描**：`0.5` ~ `1.0` mm，分辨率高，用于精确测量
- 分辨率不能低于平台机械精度（丝杆回差 + 步距角限制）

```cpp
#define SCAN_DEFAULT_RESOLUTION_MM 1.0f
```

---

### 参数汇总

校准完成后，`config.h` 中应修改的参数一览：

| 参数 | 默认值 | 校准参考 |
|------|--------|---------|
| `MOTOR_STEPS_PER_MM` | 35.5 | **必改**，根据丝杆导程和实测距离计算 |
| `MOTOR_ACCEL_START_HZ` | 200 | 电机能可靠启动的最低频率 |
| `MOTOR_MAX_FREQ_HZ` | 20000 | 丢步临界频率 × 0.7（留余量） |
| `MOTOR_ACCEL_RAMP_MS` | 100 | 启动不抖动且响应不过慢 |
| `SCAN_PLATFORM_X_MM` | 53.0 | **必改**，实测 X 轴最大行程 |
| `SCAN_PLATFORM_Y_MM` | 100.0 | **必改**，实测 Y 轴最大行程 |
| `SCAN_PLATFORM_Z_MM` | 80.0 | **必改**，实测 Z 轴最大行程 |
| `TMR_SENSITIVITY` | 3.3 | 用已知磁场校准 |
| `SCAN_DEFAULT_RESOLUTION_MM` | 1.0 | 根据扫描精度需求调整 |

---

### 快速校准检查清单

- [ ] 命令移动 10mm，实测距离误差 < 0.5mm（STEPS_PER_MM 正确）
- [ ] 各轴能以最低 200Hz 平稳启动（ACCEL_START_HZ 合适）
- [ ] 高速（≥2000Hz）运行时各轴不丢步（MAX_FREQ_HZ 安全）
- [ ] 启动和停止时电机无尖锐噪声或明显抖动（ACCEL_RAMP_MS 合适）
- [ ] 发送 `move` 超出平台范围的命令后，电机在边界停止不撞机械尽头（PLATFORM 限位正确）
- [ ] 传感器在已知磁场中读数与实际值偏差 < 5%（TMR_SENSITIVITY 正确）

---

## 性能参数

| 指标 | 数值 |
|------|------|
| ADC 分辨率 | 16位（ADS1115） |
| 传感器量程 | ±500 Gs（TMR2652D）/ ±1000 Gs（TMR2651D） |
| 采样间隔 | 10ms（100 SPS等效） |
| 滤波算法 | 滑动窗口均值滤波（8样本，O(1) 时间复杂度） |
| LEDC PWM 分辨率 | 14-bit |
| 电机频率范围 | 10 Hz ~ 20 kHz |
| 加速度斜坡 | 200 Hz → 目标频率，100ms |
| BLE 订阅检测 | BLE2902 CCCD 描述符 |
| 数据输出 | BLE + 串口双通道同步 |
| RAM 占用 | 13.8% (45KB / 320KB) |
| Flash 占用 | 29.0% (970KB / 3.3MB) |

---

## 故障排查

| 现象 | 可能原因 | 解决 |
|------|---------|------|
| 上电电机抖动不转 | 加速度不足 | 降低 `MOTOR_ACCEL_START_HZ` 或加大 `MOTOR_ACCEL_RAMP_MS` |
| move命令第一次有效，第二次无效 | 正常行为（相对位移，`x=0` 不会动） | 确保 `x` 不为 0 |
| 电机方向相反 | DIR 接线反了 | 交换电机 A+/A- 或 B+/B- 两根线 |
| 串口无输出 | 波特率不对 | 确认串口监视器波特率为 115200 |
| BLE 连接后反复断开 | 旧版本 bug | 已修复（BLE2902 CCCD）。若仍出现，检查 BLE 客户端是否订阅了 Notify |
