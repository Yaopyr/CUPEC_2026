# config.h 参数详解

> 文件位置：[src/config.h](../src/config.h)
>
> `config.h` 是项目的**唯一硬件配置中心**。所有引脚定义、传感器参数、电机特性、扫描平台尺寸、系统定时均集中在此文件中，无需搜索多个文件即可完成全部硬件适配。

---

## 一、I2C 引脚

```cpp
#define I2C_ADC_SDA       GPIO_NUM_9
#define I2C_ADC_SCL       GPIO_NUM_10
#define I2C_OLED_SDA      GPIO_NUM_14
#define I2C_OLED_SCL      GPIO_NUM_13
```

| 宏 | 值 | 所属总线 | 说明 |
|----|-----|---------|------|
| `I2C_ADC_SDA` | GPIO 9 | I2C1 (Wire1) | ADS1115 数据线 |
| `I2C_ADC_SCL` | GPIO 10 | I2C1 (Wire1) | ADS1115 时钟线 |
| `I2C_OLED_SDA` | GPIO 14 | I2C0 (Wire) | SSD1306 OLED 数据线 |
| `I2C_OLED_SCL` | GPIO 13 | I2C0 (Wire) | SSD1306 OLED 时钟线 |

**设计原因**：ADC 和 OLED 使用**两条独立的 I2C 总线**，因为：

- ADS1115 地址为 0x49，SSD1306 地址为 0x3C，虽然地址不同，但分线可避免 ADC 的连续采样阻塞 OLED 刷新
- ESP32-S3 支持两路硬件 I2C，互不干扰
- 修改引脚时需确保新引脚支持 I2C 功能（参考 ESP32-S3 数据手册的 IO MUX 表）

---

## 二、ADS1115 ADC 配置

```cpp
#define ADC_U2_ADDR       0x49
#define ADC_USED_ADDR     ADC_U2_ADDR
#define ADC_GAIN          GAIN_FOUR
#define ADC_FSR_VOLTAGE   1.024f
#define ADC_MAX_RAW       32767
```

| 宏 | 值 | 说明 |
|----|-----|------|
| `ADC_U2_ADDR` | 0x49 | PCB 上 U2 位置 ADS1115 的 I2C 地址。ADS1115 的 ADDR 引脚接不同电平可得 0x48/0x49/0x4A/0x4B |
| `ADC_USED_ADDR` | ADC_U2_ADDR | 实际使用的地址（多 ADC 场景只需改这个引用） |
| `ADC_GAIN` | GAIN_FOUR | 可编程增益放大器设置（见下表） |
| `ADC_FSR_VOLTAGE` | 1.024f | **必须与 GAIN 匹配**的满量程电压（V） |
| `ADC_MAX_RAW` | 32767 | 16 位有符号最大正数值，始终不变 |

### 增益选项

| 常量 | 倍数 | 对应 FSR | 适用场景 |
|------|------|---------|---------|
| `GAIN_TWOTHIRDS` | 2/3 | 6.144V | 超大信号 |
| `GAIN_ONE` | 1 | 4.096V | 大信号 |
| `GAIN_TWO` | 2 | 2.048V | 中等信号 |
| `GAIN_FOUR` | 4 | 1.024V | **当前使用**，匹配 TMR265x |
| `GAIN_EIGHT` | 8 | 0.512V | 弱信号高精度 |
| `GAIN_SIXTEEN` | 16 | 0.256V | 极弱信号 |

**计算公式**（在 `sensor.cpp` 中）：

```
差分电压(V) = raw × FSR / 32767
磁场(Gs)    = 差分电压(V) × 1000 / TMR_SENSITIVITY
```

**修改增益时必须同步修改 `ADC_FSR_VOLTAGE`**，否则磁场读数会错误。

---

## 三、TMR265x 传感器

```cpp
#define TMR_SUPPLY_VOLTAGE 3.3f
#define TMR_SENSITIVITY    (3.3f * TMR_SUPPLY_VOLTAGE)
// 实际值 = 3.3 × 3.3 = 10.89 mV/Gs
```

| 宏 | 值 | 单位 | 说明 |
|----|-----|------|------|
| `TMR_SENSITIVITY` | 3.3 | mV/Gs | TMR265x 芯片的编程灵敏度 |

**背景**：TMR265x 的灵敏度是**可编程**的（通过芯片出厂时烧录）。不同型号/灵敏度代码对应不同值：

| 芯片型号 | 灵敏度范围 | 饱和磁场 |
|---------|-----------|---------|
| TMR2651D | 2.5 ~ 10 mV/Gs | ±1000 Gs |
| TMR2652D | 1.0 ~ 5.0 mV/Gs | ±500 Gs |
| TMR2653D | 0.5 ~ 2.5 mV/Gs | ±200 Gs |

**校准方法**：将传感器置于已知磁场中，记录读数 `B_read` 和标准值 `B_real`，修正公式：

```
新 TMR_SENSITIVITY = 当前值 × (B_real / B_read)
```

例如：当前 3.3，读数 95Gs，实际 100Gs → `3.3 × 100/95 ≈ 3.474`

---

## 四、按钮

```cpp
#define BTN_NOISE_TOGGLE  GPIO_NUM_4
```

| 宏 | 值 | 说明 |
|----|-----|------|
| `BTN_NOISE_TOGGLE` | GPIO 4 | 降噪滤波开关按钮，内部上拉，按下时→GND |

物理特性：
- 内部上拉（`INPUT_PULLUP`），空闲时为 HIGH
- 按下时为 LOW（下降沿触发）
- **50ms 软件消抖**（在 `button.cpp` 中）
- 每次按下切换滤波开/关，OLED 和数据输出中的 `F` 字段同步更新

---

## 五、采样与滤波

```cpp
#define FILTER_WINDOW_SIZE      8
#define FILTER_SAMPLE_INTERVAL_MS  10
```

| 宏 | 值 | 说明 |
|----|-----|------|
| `FILTER_WINDOW_SIZE` | 8 | 滑动窗口样本数 |
| `FILTER_SAMPLE_INTERVAL_MS` | 10 | ADC 采样间隔（ms），等效 100 SPS |

### 滤波原理

在 `filter.cpp` 中实现的**滑动窗口均值滤波**：

```
每 10ms:
  窗口[ 旧, 旧, 旧, ... , 旧, 新 ]
         ↓  剔除最旧值
         ↓  加入新采样值
         ↓  计算所有 8 个值的平均值
         → 输出滤波后的磁场值
```

**性能特性**：

- **时间复杂度 O(1)**：不随窗口大小增长，维持 `_sum` 累加器，仅做一次减旧加新和一次除法
- **等效延迟**：8 样本 × 10ms = 80ms（新数据需要 80ms 才能完全影响输出）
- **窗口越大**：滤波越强，噪声越小，但响应越迟钝
- **窗口越小**：响应越快，但噪声越明显
- 滤波关闭时，ADC 原始值直接输出，不做任何处理

### 滤波开关

- 通过物理按钮 SW1 切换
- 重新开启滤波时会**清空窗口**，避免旧数据干扰新读数
- 适用于切换测量位置后快速获取准确读数

---

## 六、OLED 显示屏

```cpp
#define SCREEN_WIDTH  128
#define SCREEN_HEIGHT 64
#define OLED_ADDR     0x3C
```

| 宏 | 值 | 说明 |
|----|-----|------|
| `SCREEN_WIDTH` | 128 | 水平像素数 |
| `SCREEN_HEIGHT` | 64 | 垂直像素数 |
| `OLED_ADDR` | 0x3C | SSD1306 默认 I2C 地址 |

**通信**：使用 I2C0（GPIO14/GPIO13），与 ADC 的 I2C1 独立。

**两种显示模式**的实现（在 `display.cpp` 中）：

| 模式 | 触发条件 | 显示内容 |
|------|---------|---------|
| 普通模式 | 非扫描状态 | 运行时间 + 磁场值（大字） + 滤波状态 + 通信状态 |
| 扫描模式 | scanner 扫描中 | 进度百分比 + 当前坐标(X,Y) + 实时磁场值 + 进度条 |

---

## 七、步进电机引脚

```cpp
// EN=HIGH使能, LOW休眠; STEP上升沿触发; DIR=HIGH正转
// X轴
#define MOTOR_X_STEP  GPIO_NUM_11
#define MOTOR_X_DIR   GPIO_NUM_12
#define MOTOR_X_EN    GPIO_NUM_8
// Y轴
#define MOTOR_Y_STEP  GPIO_NUM_16
#define MOTOR_Y_DIR   GPIO_NUM_17
#define MOTOR_Y_EN    GPIO_NUM_15
// Z轴
#define MOTOR_Z_EN    GPIO_NUM_18
#define MOTOR_Z_STEP  GPIO_NUM_21
#define MOTOR_Z_DIR   GPIO_NUM_38
```

| 宏 | X轴 | Y轴 | Z轴 | 说明 |
|----|-----|-----|-----|------|
| `MOTOR_*_EN` | GPIO 8 | GPIO 15 | GPIO 18 | 使能引脚：**HIGH=使能，LOW=休眠**（掉电保持） |
| `MOTOR_*_STEP` | GPIO 11 | GPIO 16 | GPIO 21 | 步进脉冲引脚：LEDC PWM 输出，**上升沿触发一步** |
| `MOTOR_*_DIR` | GPIO 12 | GPIO 17 | GPIO 38 | 方向引脚：**HIGH=正转，LOW=反转** |

**使能逻辑（重要）**：

- 只有需要移动的电机轴才会被 enable（代码中 `_cmdMove` 只使能目标轴）
- 电机**空闲时自动 disable**（释放电机，降低功耗和发热）
- 扫描期间始终 enable
- 该逻辑有利于：
  1. 手动调整其他轴时不会锁定
  2. 省电，减少电机驱动发热
  3. 避免多轴同时 idle 电流的电磁干扰

---

## 八、步进电机参数

```cpp
// STEPS_PER_MM = (200步/圈 × 细分) ÷ 导程(mm)
// 当前值经1000Hz实测校准: X=52.88步/mm, Y=501.6步/mm, Z=52.88步/mm
#define MOTOR_STEPS_PER_MM_X   52.88f
#define MOTOR_STEPS_PER_MM_Y   501.6f
#define MOTOR_STEPS_PER_MM_Z   52.88f
#define MOTOR_STEPS_PER_MM     52.88f  // 兼容旧引用
#define MOTOR_DEFAULT_FREQ_HZ  1000
#define MOTOR_MIN_FREQ_HZ      10
#define MOTOR_MAX_FREQ_HZ      20000
#define MOTOR_ACCEL_START_HZ   200
#define MOTOR_ACCEL_RAMP_MS    600   // 加速斜坡(ms)，高速下需足够长避免丢步
#define MOTOR_DECEL_RAMP_MS    150
#define MOTOR_DIR_SWITCH_DELAY_US  2000
#define MOTOR_DECEL_ZONE_MM    3.0f
#define MOTOR_DECEL_ZONE_STEPS ((long)(MOTOR_DECEL_ZONE_MM * MOTOR_STEPS_PER_MM))
```

### 8.1 每毫米步数（分开轴配置）

| 宏 | 值 | 单位 | 说明 |
|----|-----|------|------|
| `MOTOR_STEPS_PER_MM_X` | 52.88 | 步/mm | **X 轴**实际校准值 |
| `MOTOR_STEPS_PER_MM_Y` | 501.6 | 步/mm | **Y 轴**实际校准值（高值因该轴使用了大减速比） |
| `MOTOR_STEPS_PER_MM_Z` | 52.88 | 步/mm | **Z 轴**实际校准值 |
| `MOTOR_STEPS_PER_MM` | 52.88 | 步/mm | **兼容旧引用**：被 `MOTOR_DECEL_ZONE_STEPS` 使用 |

**公式**：

```
STEPS_PER_MM = (200 步/圈 × 驱动器细分) ÷ 丝杆导程(mm)
```

例如：200 步/圈电机 + 1/4 微步 + 8mm 导程 = (200 × 4) ÷ 8 = 100 步/mm

但实际值因机械公差而异，**必须实测校准**。

**分轴设计的原因**：
- 不同轴的丝杆导程可能不同（X/Z 用同一型号，Y 轴使用不同减速比的丝杆）
- 各轴的驱动器微步设置可能不同
- 扫描器在 `_mmToSteps()` 和 `_stepsToMm()` 中按轴使用对应值，确保每轴定位准确

### 8.2 速度参数

| 宏 | 值 | 单位 | 说明 |
|----|-----|------|------|
| `MOTOR_DEFAULT_FREQ_HZ` | 1000 | Hz | 默认步进频率（200 RPM，设 200步/圈 + 无细分） |
| `MOTOR_MIN_FREQ_HZ` | 10 | Hz | 最低允许频率（低于此值电机可能共振/爬行） |
| `MOTOR_MAX_FREQ_HZ` | 20000 | Hz | 最高允许频率（**丢步临界频率 × 0.7**，留 30% 安全余量） |

**频率与速度的关系**：

$$
速度(mm/s) = \frac{频率(Hz)}{STEPS\_PER\_MM}
$$

例如 X 轴 1000Hz → 1000 ÷ 52.88 ≈ 19.0 mm/s

### 8.3 加速度参数（S-Curve）

| 宏 | 值 | 单位 | 说明 |
|----|-----|------|------|
| `MOTOR_ACCEL_START_HZ` | 200 | Hz | **起始频率**：电机从静止可靠启动的最低频率。低于此值转矩不足可能丢步 |
| `MOTOR_ACCEL_RAMP_MS` | 600 | ms | **加速斜坡最短时间**：从 200Hz 加速到目标频率的最短持续时间。高速下自动延长（~5000 Hz/s 斜率） |
| `MOTOR_DECEL_RAMP_MS` | 150 | ms | **减速斜坡时间**：从目标频率减速到 200Hz 的持续时间 |

**S-Curve 速度曲线**（在 `stepper.cpp` 中实现）：

```
频率 ↑
     │              ╱‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾╲
 f_target  ─ ─ ─ ─ ╱                                        ╲ ─ ─ ─ ─
     │          ╱                                              ╲
     │        ╱                                                  ╲
 f_start ─── ●                                                      ● ───
     │    ╱                                                          ╲
     │  ╱                                                              ╲
     └────────────────────────────────────────────────────────────────────▶ 时间
          ←── 加速区(150ms) ──→  ←── 匀速区 ──→  ←── 减速区(150ms) ──→
```

**smoothstep 公式**：$f(t) = 3t^2 - 2t^3$

其中 $t$ 是从 0 到 1 的归一化时间。该函数在 $t=0$ 和 $t=1$ 处的一阶导数为零，确保**加速度的起点和终点均为零**，消除加速度突变导致的机械冲击。

### 8.4 方向切换与减速区

| 宏 | 值 | 单位 | 说明 |
|----|-----|------|------|
| `MOTOR_DIR_SWITCH_DELAY_US` | 2000 | μs | 方向切换后等待机械振荡衰减的延时 |
| `MOTOR_DECEL_ZONE_MM` | 3.0 | mm | 减速区长度（距目标位置此距离开始减速） |
| `MOTOR_DECEL_ZONE_STEPS` | 158 | 步 | 自动计算值（3.0 × 52.88），仅供参考 |

**方向切换流程**（在 `stepper.cpp` 中）：

```
收到反向位移命令
  → S-Curve 减速至 200Hz
  → 停止 PWM
  → 等待 MOTOR_DIR_SWITCH_DELAY_US（2ms，让机械振荡衰减）
  → 切换 DIR 引脚
  → S-Curve 加速至目标频率
```

**减速区流程**（距目标还剩 `MOTOR_DECEL_ZONE_MM` mm 时触发）：

```
当前位置达到减速起始点
  → 计算到目标点的距离比 = 剩余距离 / DECEL_ZONE
  → 目标频率 = max(起始频率, 当前频率 × 距离比)
  → 按 smoothstep 平滑降速
  → 到达目标点时频率 = ACCEL_START_HZ
  → 停止并释放电机
```

> **注意**：`MOTOR_DECEL_ZONE_STEPS` 使用 `MOTOR_STEPS_PER_MM`（兼容宏，值为 X 轴的 52.88）计算。当前代码中减速区步数对所有轴相同，若各轴 STEPS_PER_MM 差异很大且需要精确减速，应改为分轴计算。

---

## 九、LEDC PWM 配置

```cpp
#define MOTOR_LEDC_RESOLUTION  8
#define MOTOR_LEDC_DUTY_50     (1 << (MOTOR_LEDC_RESOLUTION - 1))
// 8-bit分辨率 = 80MHz ÷ 256级 = 312.5kHz基础频率
// 对比14-bit分辨率(4882.8Hz基础)，频率精度提升约16倍
#define MOTOR_LEDC_CH_X        0
#define MOTOR_LEDC_CH_Y        1
#define MOTOR_LEDC_CH_Z        2
```

| 宏 | 值 | 说明 |
|----|-----|------|
| `MOTOR_LEDC_RESOLUTION` | 14 | 14-bit 分辨率（0 ~ 16383） |
| `MOTOR_LEDC_DUTY_50` | 8192 | 50% 占空比（= 2^13） |
| `MOTOR_LEDC_CH_X` | 0 | X 轴电机使用的 LEDC 硬件通道 |
| `MOTOR_LEDC_CH_Y` | 1 | Y 轴电机使用的 LEDC 硬件通道 |
| `MOTOR_LEDC_CH_Z` | 2 | Z 轴电机使用的 LEDC 硬件通道 |

**设计考虑**：

- ESP32-S3 有 8 个 LEDC 通道，此处使用 0/1/2，互不冲突
- 8-bit 分辨率 + 50% 占空比 = 标准方波，驱动步进电机驱动器
- 频率通过 `ledcChangeFrequency()` 实时调整，实现加减速
- **三个电机通道独立**，可同时以不同频率运行

---

## 十、扫描平台参数

```cpp
// 单程距离(mm) = 平台尺寸 × MOTOR_STEPS_PER_MM(52.88) 步
// X: 100 × 52.88 = 5267步 | Y: 100 × 52.88 = 5267步
#define SCAN_PLATFORM_X_MM     100.0f
#define SCAN_PLATFORM_Y_MM     100.0f
#define SCAN_PLATFORM_Z_MM     186.0f
#define SCAN_DEFAULT_RESOLUTION_MM 1.0f
#define SCAN_MAX_RESOLUTION_MM     10.0f
```

| 宏 | 值 | 单位 | 说明 |
|----|-----|------|------|
| `SCAN_PLATFORM_X_MM` | 100.0 | mm | **X 轴软件限位**：平台 X 方向最大行程，实测后填入 |
| `SCAN_PLATFORM_Y_MM` | 100.0 | mm | **Y 轴软件限位**：平台 Y 方向最大行程 |
| `SCAN_PLATFORM_Z_MM` | 186.0 | mm | **Z 轴软件限位**：平台 Z 方向最大行程，通常最长（垂直升降轴） |
| `SCAN_DEFAULT_RESOLUTION_MM` | 1.0 | mm | 默认扫描分辨率 |
| `SCAN_MAX_RESOLUTION_MM` | 10.0 | mm | 允许的最大分辨率（防止误设过大值） |

### 软件限位原理

系统**不使用物理限位开关**，而是通过以下逻辑实现软件限位：

1. `home` 命令将当前位置记为原点 (0, 0, 0)
2. 每次移动前计算目标位置 = 当前位置 + 位移量
3. 将目标位置钳位到 `[0, PLATFORM_*_MM]` 范围内
4. 超出部分被截断，电机在边界自动停止

**优点**：简化硬件，降低成本和故障点
**缺点**：若平台尺寸设置过大，会撞机械尽头；**必须准确校准**

### 扫描范围与点数

```
扫描区域  = (PLATFORM_X × PLATFORM_Y) mm²
点扫点数  = (X ÷ res + 1) × (Y ÷ res + 1)
点扫时间  ≈ 点数 × 200ms（每个点停留）+ 移动时间
线扫时间  ≈ 点数 × (移动速度依赖参数)
```

例如：80mm × 80mm，1mm 分辨率 → 81×81 = 6,561 点，约 21.9 分钟（含移动）

---

## 十一、系统定时

```cpp
#define DISPLAY_REFRESH_MS       200
#define DATA_SEND_INTERVAL_MS    100
```

| 宏 | 值 | 单位 | 说明 |
|----|-----|------|------|
| `DISPLAY_REFRESH_MS` | 200 | ms | OLED 显示刷新间隔（每秒 5 帧） |
| `DATA_SEND_INTERVAL_MS` | 100 | ms | 普通模式下数据发送间隔（每秒 10 次） |

### 主循环时序

所有定时均使用 `millis()` 非阻塞方式：

```
loop() 每轮迭代（无固定周期，执行完立即循环）：
  │
  ├─ 每次必做 ─────────────────
  │  · 按钮状态更新（< 1μs）
  │  · 串口/WiFi 命令处理（仅当有数据时）
  │  · 电机位置更新（每个电机 < 10μs）
  │  · 扫描数据出队（仅当有数据时）
  │
  ├─ 每 10ms（FILTER_SAMPLE_INTERVAL_MS）
  │  · ADC 采样 → 滤波 → 更新 currentField
  │
  ├─ 每 100ms（DATA_SEND_INTERVAL_MS）— 仅普通模式
  │  · WiFi + 串口输出磁场数据
  │
  └─ 每 200ms（DISPLAY_REFRESH_MS）
     · OLED 刷新（普通或扫描界面）
```

---

## 十二、参数修改指南

### 修改即生效的参数

以下参数修改后**重新编译烧录**即可生效，无需其他代码改动：

- 所有引脚定义（I2C、电机、按钮）
- 滤波器窗口大小和采样间隔
- OLED 地址和分辨率
- 所有电机速度/加速度参数
- 扫描平台尺寸和分辨率

### 需要联合修改的参数组

| 修改项 | 需要同步修改 |
|--------|-------------|
| `ADC_GAIN` | **必须**同步修改 `ADC_FSR_VOLTAGE` |
| `MOTOR_STEPS_PER_MM_*` | 重新校准 `SCAN_PLATFORM_*_MM`（步数变了，实际行程也变了） |
| `MOTOR_ACCEL_START_HZ` | 可能需要调整 `MOTOR_ACCEL_RAMP_MS` |
| `TMR_SENSITIVITY` | 无需联动，但建议用标准磁场验证 |

### 运行时动态修改

以下参数可通过串口/WiFi 命令在运行时临时修改（重启后恢复 `config.h` 中的默认值）：

| 参数 | 命令 |
|------|------|
| 扫描速度 | `scan_point`/`scan_line`/`move` 中的 `speed` 参数 |
| 扫描分辨率 | `scan_point`/`scan_line` 中的 `res` 参数 |
| 平台限位 | `{"cmd":"config","x":...,"y":...,"z":...}` |

---

## 附录：完整参数速查表

| 分区 | 宏 | 默认值 | 单位 | 分类 |
|------|----|--------|------|------|
| I2C | `I2C_ADC_SDA` | GPIO 9 | — | 引脚 |
| I2C | `I2C_ADC_SCL` | GPIO 10 | — | 引脚 |
| I2C | `I2C_OLED_SDA` | GPIO 14 | — | 引脚 |
| I2C | `I2C_OLED_SCL` | GPIO 13 | — | 引脚 |
| ADC | `ADC_U2_ADDR` | 0x49 | hex | 硬件 |
| ADC | `ADC_GAIN` | GAIN_FOUR | enum | 硬件 |
| ADC | `ADC_FSR_VOLTAGE` | 1.024 | V | **随 GAIN 变** |
| ADC | `ADC_MAX_RAW` | 32767 | count | 固定 |
| 传感器 | `TMR_SENSITIVITY` | 3.3 | mV/Gs | **必校准** |
| 按钮 | `BTN_NOISE_TOGGLE` | GPIO 4 | — | 引脚 |
| 滤波 | `FILTER_WINDOW_SIZE` | 8 | 样本 | 性能调优 |
| 滤波 | `FILTER_SAMPLE_INTERVAL_MS` | 10 | ms | 性能调优 |
| OLED | `SCREEN_WIDTH` | 128 | px | 固定 |
| OLED | `SCREEN_HEIGHT` | 64 | px | 固定 |
| OLED | `OLED_ADDR` | 0x3C | hex | 硬件 |
| 电机引脚 | `MOTOR_X_EN/STEP/DIR` | 8/11/12 | GPIO | 引脚 |
| 电机引脚 | `MOTOR_Y_EN/STEP/DIR` | 15/16/17 | GPIO | 引脚 |
| 电机引脚 | `MOTOR_Z_EN/STEP/DIR` | 18/21/38 | GPIO | 引脚 |
| 电机参数 | `MOTOR_STEPS_PER_MM_X` | 52.88 | 步/mm | **必校准** |
| 电机参数 | `MOTOR_STEPS_PER_MM_Y` | 501.6 | 步/mm | **必校准** |
| 电机参数 | `MOTOR_STEPS_PER_MM_Z` | 52.88 | 步/mm | **必校准** |
| 电机参数 | `MOTOR_DEFAULT_FREQ_HZ` | 1000 | Hz | 推荐值 |
| 电机参数 | `MOTOR_MIN_FREQ_HZ` | 10 | Hz | 限制 |
| 电机参数 | `MOTOR_MAX_FREQ_HZ` | 20000 | Hz | **需校准** |
| 电机参数 | `MOTOR_ACCEL_START_HZ` | 200 | Hz | **需校准** |
| 电机参数 | `MOTOR_ACCEL_RAMP_MS` | 600 | ms | 性能调优 |
| 电机参数 | `MOTOR_DECEL_RAMP_MS` | 150 | ms | 性能调优 |
| 电机参数 | `MOTOR_RETURN_FREQ_HZ` | 1000 | Hz | 扫描行间返回速度 |
| 电机参数 | `MOTOR_DIR_SWITCH_DELAY_US` | 2000 | μs | 性能调优 |
| 电机参数 | `MOTOR_DECEL_ZONE_MM` | 3.0 | mm | 性能调优 |
| LEDC | `MOTOR_LEDC_RESOLUTION` | 8 | bit | 固定 |
| LEDC | `MOTOR_LEDC_CH_X/Y/Z` | 0/1/2 | — | 固定 |
| 平台 | `SCAN_PLATFORM_X_MM` | 100.0 | mm | **必校准** |
| 平台 | `SCAN_PLATFORM_Y_MM` | 100.0 | mm | **必校准** |
| 平台 | `SCAN_PLATFORM_Z_MM` | 186.0 | mm | **必校准** |
| 平台 | `SCAN_DEFAULT_RESOLUTION_MM` | 1.0 | mm | 推荐值 |
| 平台 | `SCAN_MAX_RESOLUTION_MM` | 10.0 | mm | 限制 |
| 定时 | `DISPLAY_REFRESH_MS` | 200 | ms | 推荐值 |
| 定时 | `DATA_SEND_INTERVAL_MS` | 100 | ms | 性能调优 |
