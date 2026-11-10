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
#define SENSOR_CH_B       0       // 逻辑角色0=BZ(法向),物理接 VOUT2/AIN2+AIN3
#define SENSOR_CH_BX      1       // 逻辑角色1=BX(切向),物理接 VOUT1/AIN0+AIN1
#define ADC_GAIN          GAIN_TWO
#define ADC_FSR_VOLTAGE   2.048f
#define ADC_MAX_RAW       32767
```

| 宏 | 值 | 说明 |
|----|-----|------|
| `ADC_USED_ADDR` | 0x48 | 实际使用的 ADS1115 地址（ADDR→AGND=0x48）。双传感器两路差分通道都在 0x48 上 |
| `ADC_GAIN` | GAIN_TWO | 可编程增益放大器设置（见下表） |
| `ADC_FSR_VOLTAGE` | 2.048f | **必须与 GAIN 匹配**的满量程电压（V） |
| `ADC_MAX_RAW` | 32767 | 16 位有符号最大正数值；**当前固件未引用**（电压换算固定用 2^15=32768 作除数），保留作参考 |
| `ADC_SAT_WARN_INTERVAL_MS` | 2000 | 饱和告警节流间隔（ms）：同一路首次立即打印，之后最短该间隔一条；不节流时两通道 475SPS 交替读会刷出约 200 条/s |

> ⚠ `SENSOR_CH_B` / `SENSOR_CH_BX` 是逻辑角色 ID（用于数组下标和灵敏度选择），不是 ADS1115 的 AIN 编号。现场实测 VOUT1(AIN0/1) 接 BX、VOUT2(AIN2/3) 接 BZ；物理读取映射只写在 `sensor.cpp::readRawDifferentialVoltage()`。

### 增益选项

| 常量 | 倍数 | 对应 FSR | 适用场景 |
|------|------|---------|---------|
| `GAIN_TWOTHIRDS` | 2/3 | 6.144V | 超大信号 |
| `GAIN_ONE` | 1 | 4.096V | 大信号 |
| `GAIN_TWO` | 2 | 2.048V | **当前使用**，匹配 TMR265x；±2.048V ≈ ±188 Gs（10.89 mV/Gs） |
| `GAIN_FOUR` | 4 | 1.024V | 原方案（±1.024V ≈ ±94 Gs），BZ 背景叠加伤峰时易顶到负满量程 |
| `GAIN_EIGHT` | 8 | 0.512V | 弱信号高精度 |
| `GAIN_SIXTEEN` | 16 | 0.256V | 极弱信号 |

**计算公式**（在 `sensor.cpp` 中）：

```
差分电压(V) = raw × FSR / 32768
磁场(Gs)    = 差分电压(V) × 1000 / TMR_SENSITIVITY
```

**修改增益时必须同步修改 `ADC_FSR_VOLTAGE`**，否则磁场读数会错误（`config.h` 用 `static_assert` 把 FSR 限定在 ≈2.048V 的 GAIN_TWO 档，换到其他增益档需同步修改该断言）。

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
新 TMR_SENSITIVITY_B/_BX = 当前值 × (该通道读数 / B_real)
```

例如：当前 10.89，读数 95Gs，实际 100Gs → `10.89 × 95/100 ≈ 10.35`（读数偏低要把灵敏度调小，磁场值才会被抬到 100Gs）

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
| `FILTER_SAMPLE_INTERVAL_MS` | 2 | 主循环采样间隔（ms）；ADS1115 设为 475SPS（约 2.1ms/次），两通道交替各读一次 |
| `FILTER_WINDOW_SIZE_DEFECT` | 3 | 暗伤模式窗口样本数（`defect` 命令切换） |
| `FILTER_WINDOW_MAX` | 8 | 窗口数组容量上限，**不得小于**上面两个窗口值（运行时 `setWindowSize()` 按此钳位） |

### 滤波原理

在 `filter.cpp` 中实现的**滑动窗口均值滤波**：

```
每轮采样:
  窗口[ 旧, 旧, 旧, ... , 旧, 新 ]
         ↓  剔除最旧值
         ↓  加入新采样值
         ↓  计算所有 8 个值的平均值
         → 输出滤波后的磁场值
```

**性能特性**：

- **时间复杂度 O(1)**：不随窗口大小增长，维持 `_sum` 累加器，仅做一次减旧加新和一次除法
- **等效延迟**：8 样本 × ≈4.8ms ≈ 38ms（475SPS 下双通道交替一轮约 4.8ms，每通道约 200Hz；新数据需要约 38ms 才能完全影响输出）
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
| 普通模式 | 非扫描状态 | 运行时间 + BZ 磁场值（大字） + BX 值 + 滤波状态 + 采样节拍 |
| 扫描模式 | scanner 扫描中（含归零期间，进度恒 0%） | 进度百分比 + 当前坐标(X,Y) + BX 值 + BZ 磁场值（大字） + 进度条 |

---

## 七、闭环电机 UART 总线(ZDT_XS)

```cpp
// 三轴共用 UART1 总线:ESP32 TX 并接各电机 R/A/H(RX),
// 各电机 T/B/L(TX) 接二极管阴极,二极管阳极并接 ESP32 RX(共阳极,4.7kΩ 上拉)
#define MOTOR_UART_TX       GPIO_NUM_11
#define MOTOR_UART_RX       GPIO_NUM_12
#define MOTOR_UART_BAUD     115200
#define MOTOR_ADDR_X        0x01
#define MOTOR_ADDR_Y        0x02
#define MOTOR_ADDR_Z        0x03
#define MOTOR_X_INVERTED    true
#define MOTOR_Y_INVERTED    true    // 沿用开环版设置,实测正常
#define MOTOR_Z_INVERTED    true
```

| 宏 | 值 | 说明 |
|----|-----|------|
| `MOTOR_UART_TX` | GPIO 11 | UART1 发送：并接三个电机的 R/A/H（电机侧 RX） |
| `MOTOR_UART_RX` | GPIO 12 | UART1 接收：三个电机的 T/B/L（电机侧 TX）经肖特基二极管后并接入此脚 |
| `MOTOR_UART_BAUD` | 115200 | 波特率，**固定 115200**，需与电机驱动器设置一致 |
| `MOTOR_ADDR_X` | 0x01 | X 轴电机地址 |
| `MOTOR_ADDR_Y` | 0x02 | Y 轴电机地址 |
| `MOTOR_ADDR_Z` | 0x03 | Z 轴电机地址 |
| `MOTOR_X/Y/Z_INVERTED` | true | 逐轴方向取反（当前三轴均 true）：把软件坐标 s 映射为 q = 偏移 − s。装反/丝杆旋向相反时置 true；**不要交换方向字节**（会破坏位置增量与方向字节的同向不变式） |

**总线硬件接线**：

- 三轴电机共用 ESP32-S3 的 **UART1**
- **发送方向**：ESP32 TX（GPIO11）**并接**三个电机的 R/A/H 引脚（电机 RX），命令按地址分发
- **接收方向**：各电机的 T/B/L 引脚（电机 TX）各串一个**肖特基二极管**（**阴极在电机 TX 侧，阳极并接**在一起，即共阳极）后接 ESP32 RX（GPIO12），防止多机应答时总线冲突
- GPIO12 需 **4.7kΩ 上拉至 3.3V**（二极管隔离后 RX 空闲电平由上拉维持）
- 所有电机与 ESP32 **共地**

**地址设置**：

- 电机地址在**屏幕菜单的 `ID_Addr` 项**中设置：X=1，Y=2，Z=3
- 命令帧按地址寻址，总线上只有目标电机会响应/执行

**⚠ 驱动器固件必须是 Emm 版**（不能是 X 固件）：两者位置命令 0xFD 帧长不同（Emm 13 字节 / X 梯形 16 字节）。跑 X 固件时**读命令全部正常应答、唯独运动命令零应答**（现场表现：总线通、自检全绿、已使能已到位、电机一动不动）。用 0x1F 读版本 + 0x42 参数块应答长度判定（0x21=33 字节 Emm / 0x25=37 字节 X）。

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
#define MOTOR_HOME_SPEED_MMPS     20.0f   // 归零堵转搜索速度(mm/s),三轴共用
#define MOTOR_PROBE_SPEED_MMPS     5.0f   // 扫描起始 Z 对刀(接触下降)速度(mm/s)
#define MOTOR_ACCEL_LEVEL         200     // 加减速档位:每(256-档)×50µs 变化 1RPM;0=直接启动(现场验证值)
#define MOTOR_POS_POLL_MS         6       // 运动中实时位置轮询间隔(线扫追赶采样用;它决定线扫坐标新鲜度)
#define MOTOR_STATUS_POLL_MS      30      // 到位标志轮询间隔
#define MOTOR_UART_RX_TIMEOUT_MS  100     // 单次查询应答总超时
#define MOTOR_POS_TOL_PULSES      80      // 到位校验容差 0.1mm,超差报警
#define MOTOR_MAX_RETRY           1       // 堵转保护解除后自动重发次数
#define MOTOR_MOVE_MODE           0x02    // 位置命令运动模式:0x02=相对当前实时位置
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
| `MOTOR_HOME_SPEED_MMPS` | 20.0 | mm/s | 归零的堵转搜索速度（三轴共用） |
| `MOTOR_PROBE_SPEED_MMPS` | 5.0 | mm/s | 扫描起始 Z 对刀（接触下降）速度；要慢以减小触停过冲与样品压入量 |

**速度换算公式**：

```
RPM = mm/s × PULSES_PER_MM × 60 ÷ PULSES_PER_REV = mm/s × 15
```

例如：10 mm/s × 15 = 150 RPM；100 mm/s × 15 = 1500 RPM。

**注意**：速度单位已从开环方案的 Hz（脉冲/秒）改为 **mm/s**，命令中的 `speed` 参数同步按 mm/s 解释。

### 8.3 加减速与轮询参数

| 宏 | 值 | 单位 | 说明 |
|----|-----|------|------|
| `MOTOR_ACCEL_LEVEL` | 200 | 档 | **驱动器内部加减速档位**：每 (256 − 档) × 50µs 速度变化 1RPM；200 → 2.8ms/RPM（150RPM 约 420ms，现场验证值）；0=直接启动（无加减速） |
| `MOTOR_POS_POLL_MS` | 6 | ms | 运动中实时位置轮询间隔（线扫追赶采样用；它决定线扫坐标新鲜度：太长会让多个网格点配到同一个位置/同一个磁场值） |
| `MOTOR_STATUS_POLL_MS` | 30 | ms | 到位标志轮询间隔 |
| `MOTOR_UART_RX_TIMEOUT_MS` | 100 | ms | 单次查询应答总超时（官方例程以 100ms 无数据判帧结束） |
| `MOTOR_POS_TOL_PULSES` | 80 | 脉冲 | 到位校验容差，80 脉冲 = 0.1mm，超差报警 |
| `MOTOR_MAX_RETRY` | 1 | 次 | 堵转保护解除后自动重发命令次数（搜索移动不适用） |
| `MOTOR_MOVE_MODE` | 0x02 | hex | 位置命令运动模式：0x00 相对上一目标 / 0x01 相对零点绝对 / **0x02 相对当前实时位置**（每程从实际位置重算，急停/堵转打断后误差不累积） |
| `MOTOR_ACK_WINDOW_MS` | 150 | ms | 命令应答观察窗口（原 100ms 偏紧，现场验证值） |
| `MOTOR_FRAME_GAP_MS` | 20 | ms | 帧结束判定：字节间隔超过该值即认为一帧读完；只用于长度不定、可能粘帧的应答（命令 ACK 等），0x32/0x3A/0x27 等定长寄存器按长度收齐即返 |

**加减速说明**：加减速由**驱动器内部梯形曲线**完成，MCU 只下发目标速度与档位，**不再有 MCU 侧 S-Curve**。档位越低加减速越平缓（加减速时间越长），档位 0 表示直接启动/停止。

---

## 九、堵转搜索与启动参数

### 9.1 搜索移动的堵转判定（归零寻端 / 扫描对刀）

```cpp
// 搜索期间固件轮询驱动器相电流(0x27),超阈值即判堵转停车;
// 驱动器自身堵转保护(参数17/19/20,默认需顶住 2s 才触发)只作兜底,须保持开启
#define MOTOR_STALL_CURRENT_MA       800  // 相电流阈值(mA),用于归零寻端与行末返回的终端搜索
#define MOTOR_PROBE_STALL_CURRENT_MA 80   // Z 对刀(接触样品)专用相电流阈值(mA)
#define MOTOR_SEARCH_CURRENT_POLL_MS  20  // 搜索中相电流(0x27)轮询间隔(ms)
#define MOTOR_SEARCH_STALL_SAMPLES     3  // 连续 N 次超阈值才判堵转(抗单次噪声)
#define MOTOR_SEARCH_IGNORE_MS       400  // 起步加速段忽略窗口(ms),躲开启动冲击电流
#define MOTOR_SEARCH_CURRENT_ERR_MAX   5  // 0x27 连续读失败上限 → 中止搜索(拒绝盲推)
// 编码器无位移兜底:归零搜索同时轮询 0x36,判定窗口内原始值几乎不变也判堵转。
// 只比较变化量,不做单位换算;0x36 连续读失败则自动关闭,退回纯相电流判据
#define MOTOR_SEARCH_ENCODER_POLL_MS      50
#define MOTOR_SEARCH_ENCODER_FREEZE_MS   100
#define MOTOR_SEARCH_ENCODER_FREEZE_DELTA 15
#define MOTOR_SEARCH_ENCODER_ERR_MAX       3
#define MOTOR_HOME_MARGIN_MM       20.0f  // 搜索行程 = 平台行程 + 该余量(mm)
#define MOTOR_RETURN_MARGIN_MM      2.0f  // 行末返回终点(快轴 0 点)越过零点的搜索余量(mm)
#define MOTOR_RETURN_ANCHOR_TOL_MM  2.0f  // 命中点离零点的最大重锚容差(mm)
// 普通 moveTo 的"无位移"兜底(搜索移动不走这条):0x32 在窗口内没有变化就重发位置命令;
// 已在目标容差内则按到位收尾;重发 MOTOR_MOVE_KICK_MAX 次仍不动才报故障
#define MOTOR_MOVE_STALL_MS      1000    // 位移无变化的判定窗口(ms)
#define MOTOR_MOVE_STALL_PULSES  8       // 窗口内 0x32 变化小于该值视为无位移(≈0.01mm)
#define MOTOR_MOVE_KICK_MAX      2       // 无位移后重发位置命令的次数上限
```

| 宏 | 值 | 单位 | 说明 |
|----|-----|------|------|
| `MOTOR_STALL_CURRENT_MA` | 800 | mA | 相电流阈值：归零寻端（含行末返回）。⚠ 需实测标定（高于正常走行电流、低于顶住端点的电流），步骤见 README「堵转电流阈值标定」 |
| `MOTOR_PROBE_STALL_CURRENT_MA` | 80 | mA | Z 对刀（接触样品）专用阈值，经 `searchTo` 按次传入；对刀接触电流通常低于顶端点电流，故单列标定 |
| `MOTOR_SEARCH_CURRENT_POLL_MS` | 20 | ms | 搜索期间 0x27 轮询间隔 |
| `MOTOR_SEARCH_STALL_SAMPLES` | 3 | 次 | 连续超阈次数确认，抗单次电流尖峰 |
| `MOTOR_SEARCH_IGNORE_MS` | 400 | ms | 起步加速段忽略窗，避免启动冲击电流误判（终端 0 点短搜索也沿用：宁可多顶住约 0.4s，也不误判） |
| `MOTOR_SEARCH_CURRENT_ERR_MAX` | 5 | 次 | 0x27 连读失败上限，超过即中止搜索（拒绝盲推） |
| `MOTOR_SEARCH_ENCODER_POLL_MS` | 50 | ms | 归零搜索（含行末返回）中 0x36 编码器位置轮询间隔（编码器无位移兜底） |
| `MOTOR_SEARCH_ENCODER_FREEZE_MS` | 100 | ms | 无位移判定窗口；编码器判据不受起步电流影响，不套用 `MOTOR_SEARCH_IGNORE_MS`，触底后约 100~150ms 停车 |
| `MOTOR_SEARCH_ENCODER_FREEZE_DELTA` | 15 | count | 窗口内 0x36 原始计数变化小于该值即判无位移（只比较变化量，不做单位换算） |
| `MOTOR_SEARCH_ENCODER_ERR_MAX` | 3 | 次 | 0x36 连读失败上限，超过即关闭兜底、退回纯相电流判据 |
| `MOTOR_HOME_MARGIN_MM` | 20.0 | mm | 搜索行程 = 平台行程 + 余量（X 170 / Y 150 / Z 120 mm） |
| `MOTOR_RETURN_MARGIN_MM` | 2.0 | mm | 行末返回终点（快轴 0 点）越过零点的搜索余量：让驱动器够不到目标、持续顶住，相电流才涨得起来 |
| `MOTOR_RETURN_ANCHOR_TOL_MM` | 2.0 | mm | 终端搜索命中点离零点的最大重锚容差；超过判为途中卡阻，中止扫描（避免把错误位置当 0 点继续采集） |
| `MOTOR_MOVE_STALL_MS` | 1000 | ms | 普通 `moveTo` 的位移判定窗口：窗口内 0x32 位置变化 < `MOTOR_MOVE_STALL_PULSES` 视为“命令没被执行” |
| `MOTOR_MOVE_STALL_PULSES` | 8 | 脉冲 | 无位移判定阈值（≈0.01mm）；正常最低速 0.5mm/s 时每 1000ms 也有约 400 脉冲，余量充足 |
| `MOTOR_MOVE_KICK_MAX` | 2 | 次 | 无位移后重发位置命令的次数上限；重发仍不动则停车报 `ERROR: … 轴运动无位移` |

> `0xFD` 无应答（0xFF）时固件按“已下发”处理。若帧在共享总线上丢了、或驱动器收到却没执行，旧实现会一直空等到 `2×预估时长+2s` 才报“运动超时”，扫描中表现为**一行结束后轴一动不动、约半分钟后整批中止**。现在普通运动（非搜索）每 1000ms 检查一次 0x32：没有位移就重发位置命令（模式 0x02 每次从当场位置重算行程，重发不会叠加距离）；若位置已在 `MOTOR_POS_TOL_PULSES`（0.1mm）容差内，则按到位收尾（驱动器顶住止点/静摩擦时到位标志可能永远不来）。搜索移动不套用这条：搜索本来就可能顶着止点不动。

> 单向扫描的行末返回终点会回到快轴 0 点。若该点位于负止点（沿 X 扫且 `x0≈0`，或沿 Y 扫且 `y0≈0`，即归零压入点），普通 `moveTo(0)` 会因驱动器顶住止点、到位标志不来而卡到超时；因此终点改用 `searchTo(-MOTOR_RETURN_MARGIN_MM)` 并在命中后重锚 0。线扫在搜索期间额外按 `MOTOR_POS_POLL_MS` 轮询 0x32 位置，追赶采样继续工作。沿 X 扫描且 `x0>0`、或沿 Y 扫描且 `y0>0` 时快轴 0 点不在止点，仍用普通 `moveTo`。

### 9.2 启动与诊断参数

```cpp
#define MOTOR_SETTLE_MS           150     // 急停/换向后等机械停稳再读位置(ms)
#define MOTOR_BOOT_DELAY_MS       2000    // 上电后等驱动器就绪的延时
#define MOTOR_RECHECK_MS          5000    // 离线轴重探测间隔(每次只轮转探测一个轴)
#define MOTOR_BUS_DIAG            1       // 开机打印总线自检(引脚/RX 空闲电平/广播探测)
#define MOTOR_POS_DIAG            0       // 每次到位打印驱动器原始读数(标定"脉冲/圈"用,平时关)
#define MOTOR_SELFTEST            0       // 开机逐寄存器自检(含 0x42 参数块:细分/电机类型/电流)
#define MOTOR_BUS_LOOPBACK_TEST   0       // UART 片内回环自检(有风险,默认关)
```

| 宏 | 值 | 单位 | 说明 |
|----|-----|------|------|
| `MOTOR_SETTLE_MS` | 150 | ms | 急停/换向后等机械停稳再读位置 |
| `MOTOR_BOOT_DELAY_MS` | 2000 | ms | 上电等驱动器就绪；不留则首轮在线检测必然全部超时 |
| `MOTOR_RECHECK_MS` | 5000 | ms | 离线轴重探测间隔 |
| `MOTOR_BUS_DIAG` | 1 | — | 开机打印总线自检 |
| `MOTOR_POS_DIAG` | 0 | — | 每次到位打印 0x32/0x36/软件目标；扫描有成百上千次移动，开着会刷爆串口 |
| `MOTOR_SELFTEST` | 0 | — | 排查电机问题时临时置 1；打印各寄存器、0x3A 状态译码、相电流与 **0x42 参数块**；每轴约 +0.7s 启动时间，期间不取 USB CDC 数据（开机即发命令会写超时） |
| `MOTOR_BUS_LOOPBACK_TEST` | 0 | — | 片内回环自检；某些 IDF 版本关闭回环后 RX 不再挂回引脚（伪装成接线故障），已知可跑通路径不用它 |

---

## 十、扫描平台参数

```cpp
// 单程距离(脉冲) = 平台尺寸(mm) × MOTOR_PULSES_PER_MM(800)
// X: 150 × 800 = 120000脉冲 | Y: 130 × 800 = 104000脉冲(总行程130mm) | Z: 100 × 800 = 80000脉冲
#define SCAN_PLATFORM_X_MM     150.0f
#define SCAN_PLATFORM_Y_MIN_MM   0.0f
#define SCAN_PLATFORM_Y_MAX_MM  130.0f
#define SCAN_PLATFORM_Z_MM     100.0f
#define SCAN_DEFAULT_RESOLUTION_MM 1.0f
#define SCAN_MAX_RESOLUTION_MM     10.0f
```

| 宏 | 值 | 单位 | 说明 |
|----|-----|------|------|
| `SCAN_PLATFORM_X_MM` | 150.0 | mm | **X 轴软件限位**：平台 X 方向最大行程，实测后填入（坐标 X ∈ [0, 平台X]） |
| `SCAN_PLATFORM_Y_MIN_MM` | 0.0 | mm | **Y 轴负端软限位**：坐标 Y ∈ [Y_MIN, Y_MAX]，负止点 = 归零堵转点 = 0 |
| `SCAN_PLATFORM_Y_MAX_MM` | 130.0 | mm | **Y 轴正端软限位**：正止点 +130（硬件限位） |
| `SCAN_PLATFORM_Z_MM` | 100.0 | mm | **Z 轴软件限位**：Z ∈ [−平台Z, 0]，顶部止点为零点、向下为负 |
| `SCAN_DEFAULT_RESOLUTION_MM` | 1.0 | mm | 默认扫描分辨率 |
| `SCAN_MAX_RESOLUTION_MM` | 10.0 | mm | 允许的最大分辨率（防止误设过大值） |
| `MOTOR_POS_SANE_PULSES` | 240000 | 脉冲 | 0x32 位置读数合理性上限（= 平台X × 800 × 2，容忍驱动器坐标零点不在平台边角）；超出视为异常，退回软件跟踪值 |

### 软件限位原理

系统**不使用物理限位开关**，坐标零点由 `home` 命令的**物理堵转寻端**建立：

1. `home`：X 负向 / Y 负向 / Z 正向**三轴同时**搜索堵转端点（相电流判据，速度缺省 20mm/s，可选 `speed` 参数覆盖）；X/Y/Z 命中点均定义为 0（Y 负止点即软件零点，无退回行程）
2. 归零后坐标系：X ∈ [0, 平台X]、Y ∈ [Y_MIN, Y_MAX]（Y_MIN=0，即负止点）、Z ∈ [−平台Z, 0]（顶部为零点）
3. 每次移动前计算目标位置 = 当前位置 + 位移量，钳位到上述范围；超出部分截断，电机在边界停止

**优点**：简化硬件，降低成本和故障点
**缺点**：若平台尺寸设置过大，会撞机械尽头；**必须准确校准**

### 扫描范围与点数

```
扫描区域  = (PLATFORM_X × PLATFORM_Y) mm²
点扫点数  = (X ÷ res + 1) × (Y ÷ res + 1)
点扫时间  ≈ 点数 × 200ms（每个点停留）+ 移动时间
线扫时间  ≈ 点数 × (移动速度依赖参数)
```

例如：X 0~80mm、Y 0~130mm，1mm 分辨率 → 81 × 131 = 10,611 点，仅驻留就约 35.4 分钟

---

## 十一、系统定时

```cpp
#define DISPLAY_REFRESH_MS       200
#define DISPLAY_REFRESH_SCAN_MS  500     // 扫描期间的显示刷新周期(一次全屏 23ms 阻塞,太长会挤后位置轮询)
#define SERIAL0_SCAN_DATA        1       // 扫描数据是否也发 UART0(上位机可能连的就是它,默认发)
#define SERIAL0_TX_BUFFER_SIZE   2048    // UART0 发送环形缓冲(有空间时立即返回,环满仍阻塞不丢字节)
#define DATA_SEND_INTERVAL_MS    100
```

| 宏 | 值 | 单位 | 说明 |
|----|-----|------|------|
| `DISPLAY_REFRESH_MS` | 200 | ms | OLED 空闲显示刷新间隔（每秒 5 帧） |
| `DISPLAY_REFRESH_SCAN_MS` | 500 | ms | 扫描期间的显示刷新周期：一次全屏 1024B@400kHz ≈23ms 阻塞，每 200ms 一次会在采样数据里留下 2~3 个重复点；降到 500ms 后残留到千分之几 |
| `SERIAL0_SCAN_DATA` | 1 | — | 扫描数据是否也发 UART0：**默认 1（发）**。上位机可能连的就是 UART0（板载 USB-UART 桥），两个 COM 口的空闲状态行一样、看不出区别，关掉会表现成"扫描时图表全空、日志却还有空闲读数"。只留给"UART0 确实没接设备"的场合 |
| `SERIAL0_TX_BUFFER_SIZE` | 2048 | 字节 | UART0 发送环形缓冲：有空间时 `println` 立即返回，扫描数据每圈最多 8×4.4ms 的阻塞写被吸收（≈178ms 余量）；环满仍是阻塞等待、不丢字节。⚠ 必须 >128（≤128 会被当成"不要环形缓冲"静默退回 FIFO）；⚠ 绝不能给 `Serial1` 装环（`flush()` 只看硬件 FIFO） |
| `DATA_SEND_INTERVAL_MS` | 100 | ms | 普通模式下数据发送间隔（每秒 10 次） |
| `MAX_TX_PER_LOOP` | 8 | 条 | 每轮 loop 最多向启用通道发送的扫描数据条数（一条 SCAN 行约 51 字节 @115200 ≈4.4ms，不限量会饿死 USB CDC） |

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
  ├─ 每 2ms 门限（FILTER_SAMPLE_INTERVAL_MS；双通道各读一次约 4.8ms，实际节拍受其限制）
  │  · ADC 采样 → 滤波 → 更新 filteredField / filteredFieldBx
  │
  ├─ 每 100ms（DATA_SEND_INTERVAL_MS）— 仅普通模式
  │  · WiFi + 串口输出磁场数据
  │
  └─ 每 200ms（DISPLAY_REFRESH_MS；扫描期间 500ms / DISPLAY_REFRESH_SCAN_MS）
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
| `MOTOR_ACCEL_LEVEL` | 档位越低加减速越平缓；默认 200 为现场验证值，240 档端点冲击大易触发堵转/低压保护，重载应更低；改档位无需联动其他参数 |
| `TMR_SENSITIVITY_B/_BX` | 无需联动，但建议用标准磁场分通道验证 |
| `FILTER_WINDOW_SIZE` / `FILTER_WINDOW_SIZE_DEFECT` | 两者都**不得大于** `FILTER_WINDOW_MAX`（窗口数组容量）；运行时 `setWindowSize()` 会把超限值钳到该上限，但配置本身应保持一致 |

### 运行时动态修改

以下参数可通过串口/WiFi 命令在运行时临时修改（重启后恢复 `config.h` 中的默认值）：

| 参数 | 命令 |
|------|------|
| 扫描速度（mm/s） | `scan_point`/`scan_line`/`move` 中的 `speed` 参数（单位 mm/s） |
| 扫描分辨率 | `scan_point`/`scan_line` 中的 `res` 参数 |
| 平台限位 | `{"cmd":"config","x":...,"ymin":...,"ymax":...,"z":...}`（旧字段 `y` 按 [0, y] 兼容） |

---

## 附录：完整参数速查表

| 分区 | 宏 | 默认值 | 单位 | 分类 |
|------|----|--------|------|------|
| I2C | `I2C_ADC_SDA` | GPIO 9 | — | 引脚 |
| I2C | `I2C_ADC_SCL` | GPIO 10 | — | 引脚 |
| I2C | `I2C_OLED_SDA` | GPIO 14 | — | 引脚 |
| I2C | `I2C_OLED_SCL` | GPIO 13 | — | 引脚 |
| ADC | `ADC_USED_ADDR` | 0x48 | hex | 硬件 |
| ADC | `SENSOR_CH_B` | 0 | — | 逻辑角色（BZ），非 AIN 编号 |
| ADC | `SENSOR_CH_BX` | 1 | — | 逻辑角色（BX），非 AIN 编号 |
| ADC | `ADC_GAIN` | GAIN_TWO | enum | 硬件 |
| ADC | `ADC_FSR_VOLTAGE` | 2.048 | V | **随 GAIN 变** |
| ADC | `ADC_MAX_RAW` | 32767 | count | 固定（**当前未引用**） |
| ADC | `ADC_SAT_WARN_INTERVAL_MS` | 2000 | ms | 告警节流 |
| 传感器 | `TMR_SENSITIVITY_B/_BX` | 10.89 | mV/Gs | **必校准（分通道）** |
| 按钮 | `BTN_NOISE_TOGGLE` | GPIO 4 | — | 引脚 |
| 滤波 | `FILTER_WINDOW_SIZE` | 8 | 样本 | 性能调优 |
| 滤波 | `FILTER_WINDOW_SIZE_DEFECT` | 3 | 样本 | 暗伤模式窗口 |
| 滤波 | `FILTER_WINDOW_MAX` | 8 | 样本 | 窗口数组容量上限 |
| 滤波 | `FILTER_SAMPLE_INTERVAL_MS` | 2 | ms | 性能调优 |
| OLED | `SCREEN_WIDTH` | 128 | px | 固定 |
| OLED | `SCREEN_HEIGHT` | 64 | px | 固定 |
| OLED | `OLED_ADDR` | 0x3C | hex | 硬件 |
| 电机总线 | `MOTOR_UART_TX` | GPIO 11 | — | 引脚 |
| 电机总线 | `MOTOR_UART_RX` | GPIO 12 | — | 引脚 |
| 电机总线 | `MOTOR_UART_BAUD` | 115200 | bps | 固定 |
| 电机总线 | `MOTOR_ADDR_X/Y/Z` | 1/2/3 | hex | 硬件 |
| 电机总线 | `MOTOR_X/Y/Z_INVERTED` | true（三轴） | bool | 硬件 |
| 电机参数 | `MOTOR_PULSES_PER_REV` | 3200 | 脉冲/圈 | 推荐值 |
| 电机参数 | `MOTOR_PULSES_PER_MM` | 800.0 | 脉冲/mm | 推荐值 |
| 电机参数 | `MOTOR_DEFAULT_SPEED_MMPS` | 10.0 | mm/s | 推荐值 |
| 电机参数 | `MOTOR_MIN_SPEED_MMPS` | 0.5 | mm/s | 限制 |
| 电机参数 | `MOTOR_MAX_SPEED_MMPS` | 100.0 | mm/s | 限制 |
| 电机参数 | `MOTOR_ACCEL_LEVEL` | 200 | 档 | 推荐值（现场验证） |
| 电机参数 | `MOTOR_POS_POLL_MS` | 6 | ms | 性能调优 |
| 电机参数 | `MOTOR_STATUS_POLL_MS` | 30 | ms | 性能调优 |
| 电机参数 | `MOTOR_UART_RX_TIMEOUT_MS` | 100 | ms | 性能调优 |
| 电机参数 | `MOTOR_POS_TOL_PULSES` | 80 | 脉冲 | 限制 |
| 电机参数 | `MOTOR_MAX_RETRY` | 1 | 次 | 性能调优 |
| 电机参数 | `MOTOR_HOME_SPEED_MMPS` | 20.0 | mm/s | 推荐值 |
| 电机参数 | `MOTOR_PROBE_SPEED_MMPS` | 5.0 | mm/s | 推荐值 |
| 电机参数 | `MOTOR_MOVE_MODE` | 0x02 | hex | 固定 |
| 电机参数 | `MOTOR_ACK_WINDOW_MS` | 150 | ms | 固定 |
| 电机参数 | `MOTOR_FRAME_GAP_MS` | 20 | ms | 固定 |
| 电机参数 | `MOTOR_POS_SANE_PULSES` | 240000 | 脉冲 | 限制 |
| 搜索判定 | `MOTOR_STALL_CURRENT_MA` | 800 | mA | **必标定** |
| 搜索判定 | `MOTOR_PROBE_STALL_CURRENT_MA` | 80 | mA | **必标定** |
| 搜索判定 | `MOTOR_SEARCH_CURRENT_POLL_MS` | 20 | ms | 性能调优 |
| 搜索判定 | `MOTOR_SEARCH_STALL_SAMPLES` | 3 | 次 | 性能调优 |
| 搜索判定 | `MOTOR_SEARCH_IGNORE_MS` | 400 | ms | 性能调优 |
| 搜索判定 | `MOTOR_SEARCH_CURRENT_ERR_MAX` | 5 | 次 | 性能调优 |
| 搜索判定 | `MOTOR_HOME_MARGIN_MM` | 20.0 | mm | 推荐值 |
| 搜索判定 | `MOTOR_SEARCH_ENCODER_POLL_MS` | 50 | ms | 性能调优 |
| 搜索判定 | `MOTOR_SEARCH_ENCODER_FREEZE_MS` | 100 | ms | 性能调优 |
| 搜索判定 | `MOTOR_SEARCH_ENCODER_FREEZE_DELTA` | 15 | count | 性能调优 |
| 搜索判定 | `MOTOR_SEARCH_ENCODER_ERR_MAX` | 3 | 次 | 性能调优 |
| 搜索判定 | `MOTOR_RETURN_MARGIN_MM` | 2.0 | mm | 推荐值 |
| 搜索判定 | `MOTOR_RETURN_ANCHOR_TOL_MM` | 2.0 | mm | 限制 |
| 无位移兜底 | `MOTOR_MOVE_STALL_MS` | 1000 | ms | 性能调优 |
| 无位移兜底 | `MOTOR_MOVE_STALL_PULSES` | 8 | 脉冲 | 限制 |
| 无位移兜底 | `MOTOR_MOVE_KICK_MAX` | 2 | 次 | 限制 |
| 启动/诊断 | `MOTOR_SETTLE_MS` | 150 | ms | 固定 |
| 启动/诊断 | `MOTOR_BOOT_DELAY_MS` | 2000 | ms | 固定 |
| 启动/诊断 | `MOTOR_RECHECK_MS` | 5000 | ms | 固定 |
| 启动/诊断 | `MOTOR_BUS_DIAG` | 1 | — | 诊断 |
| 启动/诊断 | `MOTOR_POS_DIAG` | 0 | — | 诊断 |
| 启动/诊断 | `MOTOR_SELFTEST` | 0 | — | 诊断 |
| 启动/诊断 | `MOTOR_BUS_LOOPBACK_TEST` | 0 | — | 诊断 |
| 平台 | `SCAN_PLATFORM_X_MM` | 150.0 | mm | **必校准** |
| 平台 | `SCAN_PLATFORM_Y_MIN_MM` | 0.0 | mm | **必校准**（负端=归零堵转点） |
| 平台 | `SCAN_PLATFORM_Y_MAX_MM` | 130.0 | mm | **必校准**（正端） |
| 平台 | `SCAN_PLATFORM_Z_MM` | 100.0 | mm | **必校准** |
| 平台 | `SCAN_DEFAULT_RESOLUTION_MM` | 1.0 | mm | 推荐值 |
| 平台 | `SCAN_MAX_RESOLUTION_MM` | 10.0 | mm | 限制 |
| 定时 | `DISPLAY_REFRESH_MS` | 200 | ms | 推荐值 |
| 定时 | `DISPLAY_REFRESH_SCAN_MS` | 500 | ms | 推荐值 |
| 定时 | `DATA_SEND_INTERVAL_MS` | 100 | ms | 性能调优 |
| 定时 | `MAX_TX_PER_LOOP` | 8 | 条 | 性能调优 |
| 定时 | `SERIAL0_SCAN_DATA` | 1 | — | 固定 |
| 定时 | `SERIAL0_TX_BUFFER_SIZE` | 2048 | 字节 | 性能调优 |
| WiFi | `WIFI_TCP_PORT` | 8888 | — | 固定 |
| 缓冲 | `OUTPUT_BUFFER_SIZE` | 256 | 条 | 性能调优 |
