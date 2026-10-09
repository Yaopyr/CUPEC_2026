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

- ADS1115 地址为 0x48（双传感器两路差分通道），SSD1306 地址为 0x3C，虽然地址不同，但分线可避免 ADC 的连续采样阻塞 OLED 刷新
- ESP32-S3 支持两路硬件 I2C，互不干扰
- 修改引脚时需确保新引脚支持 I2C 功能（参考 ESP32-S3 数据手册的 IO MUX 表）

---

## 二、ADS1115 ADC 配置

```cpp
#define ADC_USED_ADDR     0x48    // 双传感器:0x48 两路差分(旧 0x49/VOUT3 弃用)
#define SENSOR_CH_B       0       // 通道0:AIN0/1(VOUT1)=主 BZ
#define SENSOR_CH_BX      1       // 通道1:AIN2/3(VOUT2)=新 BX
#define ADC_GAIN          GAIN_FOUR
#define ADC_FSR_VOLTAGE   1.024f
#define ADC_MAX_RAW       32767
```

| 宏 | 值 | 说明 |
|----|-----|------|
| `ADC_USED_ADDR` | 0x48 | 实际使用的 ADS1115 地址（ADDR→AGND=0x48）。双传感器两路差分通道都在 0x48 上 |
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
差分电压(V) = raw × FSR / 32768
磁场(Gs)    = 差分电压(V) × 1000 / TMR_SENSITIVITY
```

**修改增益时必须同步修改 `ADC_FSR_VOLTAGE`**，否则磁场读数会错误。

---

## 三、TMR265x 传感器

```cpp
#define TMR_SENSITIVITY_B   10.89f   // 主传感器 BZ
#define TMR_SENSITIVITY_BX  10.89f   // 新传感器 BX(分通道标定)
// 计算过程: 3.3 mV/V/Gs (芯片原始灵敏度) × 3.3V (供电电压) = 10.89 mV/Gs
```

| 宏 | 值 | 单位 | 说明 |
|----|-----|------|------|
| `TMR_SENSITIVITY_B/_BX` | 10.89 | mV/Gs | 两通道有效灵敏度（已计入供电电压），各自标定 |

**背景**：TMR265x 的灵敏度是**可编程**的（通过芯片出厂时烧录）。不同型号/灵敏度代码对应不同值：

| 芯片型号 | 灵敏度范围 | 饱和磁场 |
|---------|-----------|---------|
| TMR2651D | 2.5 ~ 10 mV/Gs | ±1000 Gs |
| TMR2652D | 1.0 ~ 5.0 mV/Gs | ±500 Gs |
| TMR2653D | 0.5 ~ 2.5 mV/Gs | ±200 Gs |

**校准方法**：将传感器置于已知磁场中，记录读数 `B_read` 和标准值 `B_real`，修正公式：

```
新 TMR_SENSITIVITY_B/_BX = 当前值 × (B_real / 该通道读数)
```

例如：当前 10.89，读数 95Gs，实际 100Gs → `10.89 × 100/95 ≈ 11.46`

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
#define FILTER_SAMPLE_INTERVAL_MS  2
```

| 宏 | 值 | 说明 |
|----|-----|------|
| `FILTER_WINDOW_SIZE` | 8 | 滑动窗口样本数 |
| `FILTER_SAMPLE_INTERVAL_MS` | 2 | ADC 采样间隔（ms），等效 500 SPS |

### 滤波原理

在 `filter.cpp` 中实现的**滑动窗口均值滤波**：

```
每 2ms:
  窗口[ 旧, 旧, 旧, ... , 旧, 新 ]
         ↓  剔除最旧值
         ↓  加入新采样值
         ↓  计算所有 8 个值的平均值
         → 输出滤波后的磁场值
```

**性能特性**：

- **时间复杂度 O(1)**：不随窗口大小增长，维持 `_sum` 累加器，仅做一次减旧加新和一次除法
- **等效延迟**：8 样本 × 2ms = 16ms（新数据需要 16ms 才能完全影响输出）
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

## 七、闭环电机 UART 总线(ZDT_XS)

```cpp
// 三轴共用 UART1 总线:ESP32 TX 并接各电机 R/A/H(RX),
// 各电机 T/B/L(TX) 经肖特基二极管隔离后并接 ESP32 RX(共阴极,4.7kΩ 上拉)
#define MOTOR_UART_TX       GPIO_NUM_11
#define MOTOR_UART_RX       GPIO_NUM_12
#define MOTOR_UART_BAUD     115200
#define MOTOR_ADDR_X        0x01
#define MOTOR_ADDR_Y        0x02
#define MOTOR_ADDR_Z        0x03
#define MOTOR_Y_INVERTED    true    // Y 轴机械安装反向,坐标取反(沿用开环版设置)
```

| 宏 | 值 | 说明 |
|----|-----|------|
| `MOTOR_UART_TX` | GPIO 11 | UART1 发送：并接三个电机的 R/A/H（电机侧 RX） |
| `MOTOR_UART_RX` | GPIO 12 | UART1 接收：三个电机的 T/B/L（电机侧 TX）经肖特基二极管后并接入此脚 |
| `MOTOR_UART_BAUD` | 115200 | 波特率，**固定 115200**，需与电机驱动器设置一致 |
| `MOTOR_ADDR_X` | 0x01 | X 轴电机地址 |
| `MOTOR_ADDR_Y` | 0x02 | Y 轴电机地址 |
| `MOTOR_ADDR_Z` | 0x03 | Z 轴电机地址 |
| `MOTOR_Y_INVERTED` | true | Y 轴机械安装反向，软件坐标取反（true=取反，false=不取反） |

**总线硬件接线**：

- 三轴电机共用 ESP32-S3 的 **UART1**
- **发送方向**：ESP32 TX（GPIO11）**并接**三个电机的 R/A/H 引脚（电机 RX），命令按地址分发
- **接收方向**：各电机的 T/B/L 引脚（电机 TX）各串一个**肖特基二极管**（**阳极在电机 TX 侧，阴极并接**在一起）后接 ESP32 RX（GPIO12），防止多机应答时总线冲突
- GPIO12 需 **4.7kΩ 上拉至 3.3V**（二极管隔离后 RX 空闲电平由上拉维持）
- 所有电机与 ESP32 **共地**

**地址设置**：

- 电机地址在**屏幕菜单的 `ID_Addr` 项**中设置：X=1，Y=2，Z=3
- 命令帧按地址寻址，总线上只有目标电机会响应/执行

**引脚释放说明**：原开环方案的 EN/STEP/DIR 引脚（GPIO8/15/16/17/18/21/38）已**全部释放，不再需要**，可供其他功能复用。

---

## 八、闭环电机参数

```cpp
// GX28-T6*4: 16 细分 = 3200 脉冲/圈,丝杆导程 4mm → 800 脉冲/mm
#define MOTOR_PULSES_PER_REV      3200
#define MOTOR_PULSES_PER_MM       800.0f
#define MOTOR_DEFAULT_SPEED_MMPS  10.0f   // ≈150 RPM
#define MOTOR_MIN_SPEED_MMPS      0.5f    // ≈7.5 RPM
#define MOTOR_MAX_SPEED_MMPS      100.0f  // =1500 RPM,上限 3000 留安全余量
#define MOTOR_ACCEL_LEVEL         240     // 加减速档位:每(256-档)×50µs 变化 1RPM;0=直接启动
#define MOTOR_POS_POLL_MS         12      // 运动中实时位置轮询间隔(线扫追赶采样用)
#define MOTOR_STATUS_POLL_MS      30      // 到位标志轮询间隔
#define MOTOR_UART_RX_TIMEOUT_MS  25      // 单次查询应答总超时
#define MOTOR_POS_TOL_PULSES      80      // 到位校验容差 0.1mm,超差报警
#define MOTOR_MAX_RETRY           1       // 堵转保护解除后自动重发次数
```

### 8.1 脉冲与行程换算

| 宏 | 值 | 单位 | 说明 |
|----|-----|------|------|
| `MOTOR_PULSES_PER_REV` | 3200 | 脉冲/圈 | 16 细分下的电机每圈脉冲数（200 × 16 = 3200） |
| `MOTOR_PULSES_PER_MM` | 800.0 | 脉冲/mm | 每毫米行程对应脉冲数（3200 ÷ 4mm 导程），**三轴相同** |

**公式**：

```
PULSES_PER_MM = MOTOR_PULSES_PER_REV ÷ 丝杆导程(mm) = 3200 ÷ 4 = 800
```

GX28-T6*4 电机三轴规格一致，且闭环编码器实时反馈保证定位精度，**无需像开环方案那样逐轴实测校准 STEPS_PER_MM**。

### 8.2 速度参数（单位：mm/s）

| 宏 | 值 | 单位 | 说明 |
|----|-----|------|------|
| `MOTOR_DEFAULT_SPEED_MMPS` | 10.0 | mm/s | 默认移动速度（≈150 RPM） |
| `MOTOR_MIN_SPEED_MMPS` | 0.5 | mm/s | 最低允许速度（≈7.5 RPM） |
| `MOTOR_MAX_SPEED_MMPS` | 100.0 | mm/s | 最高允许速度（=1500 RPM；驱动器上限 3000 RPM，留安全余量） |

**速度换算公式**：

```
RPM = mm/s × PULSES_PER_MM × 60 ÷ PULSES_PER_REV = mm/s × 15
```

例如：10 mm/s × 15 = 150 RPM；100 mm/s × 15 = 1500 RPM。

**注意**：速度单位已从开环方案的 Hz（脉冲/秒）改为 **mm/s**，命令中的 `speed` 参数同步按 mm/s 解释。

### 8.3 加减速与轮询参数

| 宏 | 值 | 单位 | 说明 |
|----|-----|------|------|
| `MOTOR_ACCEL_LEVEL` | 240 | 档 | **驱动器内部加减速档位**：每 (256 − 档) × 50µs 速度变化 1RPM；0=直接启动（无加减速） |
| `MOTOR_POS_POLL_MS` | 12 | ms | 运动中实时位置轮询间隔（线扫追赶采样用） |
| `MOTOR_STATUS_POLL_MS` | 30 | ms | 到位标志轮询间隔 |
| `MOTOR_UART_RX_TIMEOUT_MS` | 25 | ms | 单次查询应答总超时 |
| `MOTOR_POS_TOL_PULSES` | 80 | 脉冲 | 到位校验容差，80 脉冲 = 0.1mm，超差报警 |
| `MOTOR_MAX_RETRY` | 1 | 次 | 堵转保护解除后自动重发命令次数 |

**加减速说明**：加减速由**驱动器内部梯形曲线**完成，MCU 只下发目标速度与档位，**不再有 MCU 侧 S-Curve**。档位越低加减速越平缓（加减速时间越长），档位 0 表示直接启动/停止。

---

## 十、扫描平台参数

```cpp
// 单程距离(脉冲) = 平台尺寸(mm) × MOTOR_PULSES_PER_MM(800)
// X: 100 × 800 = 80000脉冲 | Y: 100 × 800 = 80000脉冲 | Z: 186 × 800 = 148800脉冲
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
  ├─ 每 2ms（FILTER_SAMPLE_INTERVAL_MS）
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
| `MOTOR_ACCEL_LEVEL` | 档位越低加减速越平缓，**大负载建议 200~240**；改档位无需联动其他参数 |
| `TMR_SENSITIVITY_B/_BX` | 无需联动，但建议用标准磁场分通道验证 |

### 运行时动态修改

以下参数可通过串口/WiFi 命令在运行时临时修改（重启后恢复 `config.h` 中的默认值）：

| 参数 | 命令 |
|------|------|
| 扫描速度（mm/s） | `scan_point`/`scan_line`/`move` 中的 `speed` 参数（单位 mm/s） |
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
| ADC | `ADC_USED_ADDR` | 0x48 | hex | 硬件 |
| ADC | `ADC_GAIN` | GAIN_FOUR | enum | 硬件 |
| ADC | `ADC_FSR_VOLTAGE` | 1.024 | V | **随 GAIN 变** |
| ADC | `ADC_MAX_RAW` | 32767 | count | 固定 |
| 传感器 | `TMR_SENSITIVITY_B/_BX` | 10.89 | mV/Gs | **必校准（分通道）** |
| 按钮 | `BTN_NOISE_TOGGLE` | GPIO 4 | — | 引脚 |
| 滤波 | `FILTER_WINDOW_SIZE` | 8 | 样本 | 性能调优 |
| 滤波 | `FILTER_SAMPLE_INTERVAL_MS` | 2 | ms | 性能调优 |
| OLED | `SCREEN_WIDTH` | 128 | px | 固定 |
| OLED | `SCREEN_HEIGHT` | 64 | px | 固定 |
| OLED | `OLED_ADDR` | 0x3C | hex | 硬件 |
| 电机总线 | `MOTOR_UART_TX` | GPIO 11 | — | 引脚 |
| 电机总线 | `MOTOR_UART_RX` | GPIO 12 | — | 引脚 |
| 电机总线 | `MOTOR_UART_BAUD` | 115200 | bps | 固定 |
| 电机总线 | `MOTOR_ADDR_X/Y/Z` | 1/2/3 | hex | 硬件 |
| 电机总线 | `MOTOR_Y_INVERTED` | true | bool | 硬件 |
| 电机参数 | `MOTOR_PULSES_PER_REV` | 3200 | 脉冲/圈 | 推荐值 |
| 电机参数 | `MOTOR_PULSES_PER_MM` | 800.0 | 脉冲/mm | 推荐值 |
| 电机参数 | `MOTOR_DEFAULT_SPEED_MMPS` | 10.0 | mm/s | 推荐值 |
| 电机参数 | `MOTOR_MIN_SPEED_MMPS` | 0.5 | mm/s | 限制 |
| 电机参数 | `MOTOR_MAX_SPEED_MMPS` | 100.0 | mm/s | 限制 |
| 电机参数 | `MOTOR_ACCEL_LEVEL` | 240 | 档 | 推荐值 |
| 电机参数 | `MOTOR_POS_POLL_MS` | 12 | ms | 性能调优 |
| 电机参数 | `MOTOR_STATUS_POLL_MS` | 30 | ms | 性能调优 |
| 电机参数 | `MOTOR_UART_RX_TIMEOUT_MS` | 25 | ms | 性能调优 |
| 电机参数 | `MOTOR_POS_TOL_PULSES` | 80 | 脉冲 | 限制 |
| 电机参数 | `MOTOR_MAX_RETRY` | 1 | 次 | 性能调优 |
| 平台 | `SCAN_PLATFORM_X_MM` | 100.0 | mm | **必校准** |
| 平台 | `SCAN_PLATFORM_Y_MM` | 100.0 | mm | **必校准** |
| 平台 | `SCAN_PLATFORM_Z_MM` | 186.0 | mm | **必校准** |
| 平台 | `SCAN_DEFAULT_RESOLUTION_MM` | 1.0 | mm | 推荐值 |
| 平台 | `SCAN_MAX_RESOLUTION_MM` | 10.0 | mm | 限制 |
| 定时 | `DISPLAY_REFRESH_MS` | 200 | ms | 推荐值 |
| 定时 | `DATA_SEND_INTERVAL_MS` | 100 | ms | 性能调优 |
| WiFi | `WIFI_TCP_PORT` | 8888 | — | 固定 |
| 缓冲 | `OUTPUT_BUFFER_SIZE` | 256 | 条 | 性能调优 |
| 滤波 | `FILTER_WINDOW_SIZE_DEFECT` | 3 | 样本 | 暗伤模式 |
| 滤波 | `FILTER_WINDOW_MAX` | 8 | 样本 | 固定 |
