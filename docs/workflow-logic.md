# CUPEC 2026 项目代码工作流程逻辑详解

> 本文档描述 CUPEC 2026 TMR 磁场测量系统的完整代码工作流程，包括初始化序列、主循环调度、各子系统内部状态机及数据流向。

---

## 目录

1. [系统总览](#1-系统总览)
2. [硬件拓扑](#2-硬件拓扑)
3. [启动流程](#3-启动流程)
4. [主循环架构](#4-主循环架构)
5. [传感器子系统](#5-传感器子系统)
6. [滤波子系统](#6-滤波子系统)
7. [步进电机子系统](#7-步进电机子系统)
8. [扫描控制子系统](#8-扫描控制子系统)
9. [通信子系统](#9-通信子系统)
10. [显示子系统](#10-显示子系统)
11. [命令协议](#11-命令协议)
12. [扫描模式状态机详解](#12-扫描模式状态机详解)
13. [数据时序图](#13-数据时序图)
14. [异常处理与边界条件](#14-异常处理与边界条件)

---

## 1. 系统总览

```mermaid
flowchart LR
    subgraph 输入
        TMR[TMR265x 传感器] --> ADC[ADS1115 ADC]
        ADC --> I2C1[I2C1 Bus]
        I2C1 --> MCU[ESP32-S3]
        BTN[SW1 按钮] --> MCU
        UART_RX[UART0 RX] --> MCU
        WiFi_TX[WiFi TCP RX] --> MCU
    end

    subgraph 处理
        MCU --> FILTER[滑动窗口滤波]
        FILTER --> SCANNER[扫描状态机]
        SCANNER --> MOTOR_X[X轴步进]
        SCANNER --> MOTOR_Y[Y轴步进]
        SCANNER --> MOTOR_Z[Z轴步进]
    end

    subgraph 输出
        MCU --> OLED[OLED 128×64]
        MCU --> UART_TX[UART0 TX]
        MCU --> WiFi_TX[WiFi TCP Send]
    end
```

系统核心是一个 **单线程协作式调度器**（无 RTOS），在 `loop()` 中以轮询方式驱动所有子系统。各模块通过 `update()` / `consume*()` 模式执行非阻塞增量工作，避免任何长时间阻塞。

---

## 2. 硬件拓扑

### 2.1 引脚分配一览

```
ESP32-S3-WROOM-1-N16R8
├── I2C1 (Wire1): GPIO9=SDA, GPIO10=SCL ─── ADS1115 (0x49)
│   └── AIN0-AIN1 差分输入 ─── TMR265x VOUT3-VREF3
├── I2C0 (Wire):  GPIO14=SDA, GPIO13=SCL ── SSD1306 OLED (0x3C)
├── GPIO4  (INPUT_PULLUP) ─── SW1 降噪切换按钮 (按下→GND)
├── GPIO8  ─── X轴 EN   (HIGH=使能, LOW=休眠)
├── GPIO11 ─── X轴 STEP (LEDC_CH0, 50%占空比PWM)
├── GPIO12 ─── X轴 DIR  (HIGH=正转, LOW=反转)
├── GPIO15 ─── Y轴 EN
├── GPIO16 ─── Y轴 STEP (LEDC_CH1)
├── GPIO17 ─── Y轴 DIR
├── GPIO18 ─── Z轴 EN
├── GPIO21 ─── Z轴 STEP (LEDC_CH2)
├── GPIO38 ─── Z轴 DIR
└── UART0  ─── USB CDC 虚拟串口 + 物理 TX/RX
```

### 2.2 双 I2C 总线设计

| 总线 | SDA | SCL | 设备 | 地址 | 速率 |
|------|-----|-----|------|------|------|
| Wire1 (I2C1) | GPIO9 | GPIO10 | ADS1115 ADC | 0x49 | 400kHz |
| Wire (I2C0) | GPIO14 | GPIO13 | SSD1306 OLED | 0x3C | 400kHz |

**设计原因**：使用独立 I2C 总线隔离 ADC 高速连续采样与 OLED 低速显示刷新，避免相互阻塞。

---

## 3. 启动流程

```
上电 / 复位
    │
    ▼
┌──────────────────────────────┐
│ Serial.begin(115200)         │  初始化 USB CDC 串口
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ display.begin()              │  OLED 初始化 (I2C0) — 先显示启动画面
│   ├─ Wire.begin(GPIO14,13)   │  WiFi 连接耗时 10+ 秒，OLED 先行
│   ├─ oled->begin(SSD1306)    │  ← 失败静默（不卡死）
│   └─ 显示启动画面            │
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ wifi_server.begin()           │  初始化 WiFi STA + TCP 服务端
│   ├─ WiFi.begin(ssid, pass)   │  连接路由器（STA 模式）
│   ├─ server.begin(port)      │
│   └─ 开始监听 TCP 连接       │
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ sensor.begin()               │  初始化 ADS1115 (I2C1)
│   ├─ Wire1.begin(GPIO9,10)   │
│   ├─ ads->begin(0x49)        │  ← 失败则 _initialized=false
│   ├─ ads->setGain(GAIN_FOUR) │  ±1.024V 满量程
│   └─ 试读差分通道确认连接    │
└──────────────┬───────────────┘
               ▼
       ┌───────┴───────┐
       │ isConnected()? │
       ├─── YES ───────┤
       │               │ NO → 打印错误信息，每30s重试
       ▼               │     重试成功则继续启动
┌──────────────────────────────┐
│ filter.begin()               │  滑动窗口清零
│ noiseEnabled = true          │  默认开启滤波
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ noiseButton.begin()          │  GPIO4 INPUT_PULLUP
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ motorX.begin()               │  配置 EN/STEP/DIR 引脚
│ motorY.begin()               │  ledcSetup + ledcAttachPin
│ motorY.invertDirection(true) │  Y轴方向反转
│ motorZ.begin()               │
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ scanner.begin(&X, &Y, &Z)   │  注入电机指针
│ scanner.setSpeed(1000Hz)     │
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ systemStartTime = millis()  │
│ Serial.println("Ready")     │   ← 注意：此时才打印 Ready
│ Serial.println(命令列表)     │
└──────────────┬───────────────┘
               ▼
          进入 loop()
```

**关键注意点**：如果 ADS1115 初始化失败（`isConnected() == false`），程序会打印 ERROR 信息，每 30 秒重试一次。Z 轴电机开机即锁定，OLED 先于 WiFi 初始化——即使传感器失败也能看到启动画面，方便排查。

---

## 4. 主循环架构

`loop()` 以 **最大可行速率运行（无延迟轮询）**，每次迭代执行以下固定顺序的任务队列：

```
loop() 单次迭代
│
├─ 1. 按钮检测
│   noiseButton.update()        // 消抖状态机，~2μs
│   if (consumeToggle())        // 检测到下降沿
│       noiseEnabled = !noiseEnabled
│       filter.setEnabled(...)  // 重新使能时清空窗口
│
├─ 2. 串口命令接收
│   while (Serial.available())
│       逐字符读取，遇 \n/\r 触发 processIncomingCommand()
│
├─ 3. WiFi 命令接收
│   wifi_server.getCommand()    // 读取 TCP 缓冲区中缓存的字符串
│   processIncomingCommand()    // 解析 JSON 命令
│
├─ 4. 传感器采集 (条件触发)
│   if (now - lastSampleTime >= 2ms)  // FILTER_SAMPLE_INTERVAL_MS
│       currentField = filter.update(sensor.readMagneticField())
│
├─ 5. 电机状态更新 (每帧必调)
│   motorX.update()
│   motorY.update()
│   motorZ.update()
│
├─ 6. 扫描数据输出
│   while (scanner.hasScanData())
│       transmitData(scanner.popScanData())     // Serial + WiFi TCP
│
├─ 7. 扫描模式专属逻辑
│   if scanner.isScanning():
│       scanner.setFieldValue(currentField)
│       scanner.update()        // 驱动状态机
│       if 200ms 显示间隔:
│           display.updateScan(进度, X, Y, B)
│
└─ 8. 普通模式专属逻辑
    if !scanner.isScanning():
        if 100ms 发送间隔:
            transmitData(B=..., F=1/0, T=runtimeSec)
            输出到 Serial + Serial0 + WiFi TCP
        if 200ms 显示间隔:
            display.update(运行时间, 磁场, 滤波状态)
```

### 4.1 定时节拍总结

| 事件 | 间隔 | 触发条件 |
|------|------|---------|
| 传感器采样 + 滤波 | 2ms | `now - lastSampleTime >= 2` |
| 普通模式数据发送 | 100ms | `now - lastTransmitTime >= 100` |
| 普通模式显示刷新 | 200ms | `now - lastDisplayTime >= 200` |
| 扫描模式显示刷新 | 200ms | 同上 |
| 扫描线采样 | 每个网格点 | 位置追赶采样：当前位置到达下一个整数网格点 |
| 电机 LEDC 频率更新 | ≥20ms 节流 | `now - _lastLedcSetUs >= 20000` |
| 按钮消抖 | 50ms | `now - _lastDebounceTime > 50` |

---

## 5. 传感器子系统

### 5.1 数据流

```
TMR265x                  ADS1115                    Sensor                   Filter
┌──────────┐            ┌──────────┐              ┌──────────┐             ┌──────────┐
│ VOUT3    ├──AIN0──────►│ PGA=4x (GAIN_FOUR) │──16bit──►   │ diff→V   │──mV/Gs──►  │ 滑动窗口 │──►currentField
│ VREF3    ├──AIN1──────►│ ±1.024V            │   raw       │ raw→mag  │  fieldGs   │ 均值     │
└──────────┘  差分      └──────────┘              └──────────┘             └──────────┘
```

### 5.2 关键公式

```
差分电压:  V_diff = raw × (1.024V / 32768)          // raw ∈ [-32768, 32767]
磁场强度:  B_Gs   = V_diff × 1000 / TMR_SENSITIVITY  // TMR_SENSITIVITY = 10.89 mV/Gs
```

### 5.3 Sensor::begin() 异常路径

```
begin()
  ├─ _initialized = false
  ├─ 创建 Wire1 实例 (GPIO9, GPIO10, 400kHz)
  ├─ ads->begin(0x49, Wire1)
  │   ├─ 成功 → setGain(GAIN_FOUR) → 试读差分通道 → _initialized = true
  │   └─ 失败 → return (保持 _initialized = false)
  │
  └─ 返回后，调用方检查 isConnected()
      ├─ true  → 继续启动
      └─ false → 打印错误信息，每 30s 重试一次
```

**readMagneticField() 容错**：如果 `_initialized == false`，`readRawDifferentialVoltage()` 直接返回 `0.0f`，不会崩溃。

---

## 6. 滤波子系统

### 6.1 算法：滑动窗口均值滤波

- **窗口大小**：8 个样本（`FILTER_WINDOW_SIZE`）
- **时间复杂度**：O(1) — 每次只需一次减法、一次赋值、一次加法、一次除法
- **空间复杂度**：O(N) — 环形缓冲区

```cpp
// 核心逻辑 (filter.cpp:19-41)
_sum -= _window[_index];           // 减去最旧值
_window[_index] = rawValue;        // 存入新值
_sum += rawValue;                  // 累加新值
_index = (_index + 1) % 8;        // 环形指针前进
if (_count < 8) _count++;         // 窗口未满时计数递增
return _sum / _count;              // 返回均值
```

### 6.2 使能/禁用切换

```
setEnabled(true)   ← 按钮按下（noiseEnabled 翻转）
  ├─ 如果之前为 false:
  │   └─ begin() — 清空整个窗口，避免旧数据污染
  └─ _enabled = true

setEnabled(false)
  └─ _enabled = false
     └─ update() 直接透传原始值: _filteredValue = rawValue
```

---

## 7. 步进电机子系统

### 7.1 驱动方式

每个步进电机由三个 GPIO 控制：

| 信号 | 功能 | 实现方式 |
|------|------|---------|
| EN | 使能 | `digitalWrite(HIGH/LOW)` |
| DIR | 方向 | `digitalWrite(HIGH/LOW)` |
| STEP | 脉冲序列 | LEDC PWM (8-bit 分辨率, 50% 占空比) |

### 7.2 LEDC 频率校准

由于 8-bit 分辨率下 LEDC 分频器取整，实际输出频率与请求频率存在偏差：

```
f_actual = 80MHz / (round(80MHz / (f_request × 256)) × 256)
```

系统以 `_actualFreqHz` 追踪真实输出频率，用于步数积分的精确计算。

LEDC 频率更新有 **20ms 最小间隔节流**，避免频繁调用 `ledcChangeFrequency()` 产生 PWM 毛刺脉冲。

### 7.3 速度曲线（S-Curve）

完整运动过程分为以下阶段：

```
        频率
         ▲
    f_target ┤          ╭──────────────╮
             │        ╱                ╲
             │      ╱   S-Curve         ╲  S-Curve
             │    ╱    加速              ╲  减速
    f_start  ├──╱                        ╲──┤
             │                              │
        0    ├──────────────────────────────┼──► 时间
             │  加速区   │   巡航区   │减速区│

             smoothstep(t) = 3t² - 2t³
             一阶导数在 t=0 和 t=1 处为零 → 加速度平滑过渡
```

### 7.4 运动状态机（Stepper::update）

```
update() 被 main loop 每帧调用（最大可行速率）
│
├─ 步数积分
│   dt = (nowUs - _lastUpdateUs) / 1e6
│   stepsTaken = _actualFreqHz × dt    ← 精确到小数步
│   _currentPos += stepsTaken × _direction
│
├─ 到达检测
│   if _currentPos >= _targetPos (正转) 或 <= (反转)
│       → 停止 PWM, _moving = false
│       → _currentPos = _rawTargetPos （归位到补偿前的原始目标，防止补偿累积漂移）
│
├─ 方向切换
│   ├─ 停止 PWM
│   ├─ 等待 MOTOR_DIR_SWITCH_DELAY_US (2000µs)
│   ├─ 切换 DIR
│   └─ 重启 PWM, S-Curve 加速至目标频率
│
├─ 加速阶段
│   smoothstep(t) t=0→1 从 MOTOR_ACCEL_START_HZ 到 _freqHz
│   斜坡时长动态计算: rampMs = deltaHz / 5.0 (最小 600ms)
│
├─ 巡航阶段
│   保持 _freqHz 不变
│
└─ 减速阶段
    距离目标 ≤ decelDist（动态计算）时触发
    smoothstep(ratio) ratio=1→0 从 _freqHz 降至 MOTOR_ACCEL_START_HZ
```

### 7.5 moveTo() 方向切换逻辑

```
moveTo(targetSteps)
│
├─ 保存原始目标: _rawTargetPos = targetSteps
│
├─ 同向? → 直接设置 _targetPos, 开始运动
│   补偿后 _targetPos 可能大于 targetSteps（高频追加步数）
│
├─ 反向? (target > pos 但当前 dir < 0, 或反之)
│   └─ 停止 PWM, 等待 MOTOR_DIR_SWITCH_DELAY_US, 切换 DIR, 启动新运动
│
└─ 相同位置? → 直接返回 (不动作)
```

### 7.6 高速速度补偿

高频运行时 LEDC 频率切换毛刺会导致实际步数少于预期。系统根据目标频率自动补偿：

补偿仅在 `_targetPos`（物理驱动目标）上追加步数，`_rawTargetPos` 始终保存调用者传入的原始目标值。到站时 `_currentPos` 归位到 `_rawTargetPos`，确保补偿不会在多次 `moveTo()` 调用间累积漂移。

| 频率范围 | 补偿系数 | 说明 |
|---------|---------|------|
| ≤ 1000Hz | 0.0% | 不补偿（低速毛刺可忽略） |
| 1001-2500Hz | 5.0% | 额外走 5% 步数 |
| > 2500Hz | 4.3% | 5000Hz 实测值 |

### 7.7 关键参数

| 参数 | 值 | 说明 |
|------|-----|------|
| MOTOR_ACCEL_START_HZ | 200 | S-Curve 启停最低频率 |
| MOTOR_ACCEL_RAMP_MS | 600 | 加速斜坡最小耗时 |
| MOTOR_DIR_SWITCH_DELAY_US | 2000 | 换向后机械振荡等待 |
| MOTOR_LEDC_RESOLUTION | 8 | LEDC PWM 位数 |

---

## 8. 扫描控制子系统

### 8.1 命令路由

```
processIncomingCommand(cmd)
    │
    ├─ cmd == "scan_point"  → _startPointScan()
    ├─ cmd == "scan_line"   → _startLineScan()
    ├─ cmd == "home"        → _cmdHome()
    ├─ cmd == "move"        → _cmdMove()
    ├─ cmd == "stop"        → _cmdStop()
    └─ cmd == "config"      → _cmdConfig()
```

### 8.2 两种扫描模式对比

| 特性 | scan_point (点扫描) | scan_line (线扫描) |
|------|---------------------|---------------------|
| 快速轴移动方式 | 步进→停止→采集→步进 | 连续移动→定时采集 |
| 数据采集时机 | 每个点停留 200ms 后 | 位置追赶采样——每经过一个网格点采样一次 |
| 快速轴返回方式 | FAST_RETURN 快速返回零点（不采样） | FAST_RETURN 快速返回零点（不采样） |
| 采样密度 | 由 resolution 决定 | 由 resolution + 速度决定 |
| 适用场景 | 精确磁场分布测量 | 快速大面积巡扫 |

### 8.3 扫描状态机（完整 10 阶段）

```
                          ┌──────────────────────────────────────────┐
                          │              scanner.update()             │
                          └──────────────────────────────────────────┘

    ┌─────────┐   MOVE_Z完成   ┌──────────┐
    │PHASE_   │──────────────►│PHASE_    │  (scan_line)
    │MOVE_Z   │               │LINE_FAST │──连续移动+定时采集──┐
    └─────────┘               └──────────┘                    │
                                    │ 快速轴完成                │
                                    ▼                          │
                              ┌──────────┐                    │
                              │PHASE_    │                    │
                              │STEP_SLOW │◄───────────────────┘
                              └──────────┘
                                    │ 慢速轴完成
                                    ▼
                              ┌──────────┐
                              │PHASE_    │  150ms等待机械振荡衰减
                              │SETTLE    │
                              └──────────┘
                                    │
                                    ▼  (线扫与点扫统一)
                              ┌──────────────┐
                              │PHASE_FAST_   │  快速轴快速返回零点
                              │RETURN        │  (期间不采集)
                              └──────────────┘
                                    │ 快速轴归零
                                    ▼
                              ┌──────────────┐
                              │PHASE_FAST_   │  150ms等待机械振荡衰减
                              │RETURN_SETTLE │
                              └──────────────┘
                                    │
                         ┌─────────┴─────────┐
                    scan_line            scan_point
                         │                   │
                         ▼                   ▼
                   PHASE_LINE_FAST      PHASE_MOVE_FAST
                   (正向扫新行)         (正向点扫新行)
                         │                   │
                         │    ┌──────────────┘
                         │    │
                         ▼    ▼
                    ┌──────────────┐  快速轴移动到目标点
                    │PHASE_MOVE_   │◄────────────────
                    │    FAST      │
                    └──────────────┘
                         │ 快速轴到达
                         ▼
                    ┌──────────────┐  停留200ms采集
                    │ PHASE_DWELL  │
                    └──────────────┘
                         │ 200ms到, 发射数据
                         ▼
                    ┌──────────────┐
                    │ 判断是否完成  │
                    │ 当前行终点?   │──YES──► 判断是否最后一行 ──YES──► PHASE_COMPLETE
                    │              │                                       │
                    └──────────────┘                                       ▼
                         │ NO                                       发送 "SCAN,DONE"
                         │ 更新目标快速轴                              释放所有电机
                         └──► PHASE_MOVE_FAST
```

### 8.4 扫描参数解析

`scan_point` 和 `scan_line` 命令支持的 JSON 参数：

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `x0`, `y0` | 0 | 扫描起点 (mm) |
| `x1`, `y1` | 平台尺寸 | 扫描终点 (mm) |
| `x`, `y` | 平台尺寸 | 兼容旧版：end range |
| `z` | 0 | Z 轴高度 (mm) |
| `res` / `resx` / `resy` | 1.0 | 分辨率 (mm) |
| `speed` | 1000 Hz | 扫描步进频率 |
| `dir` | "x" | 扫描方向："x"=沿X轴（默认），"y"=沿Y轴，指定轴为快速扫描轴 |

参数容错：
- 超出平台范围自动钳位到 `[0, platformSize]`
- `x0 > x1` → `x0 = x1` (退化到单点)
- `resX` / `resY` 最小值 1 步

### 8.5 坐标系统

- **软件零点 (0,0,0)**：由 `home` 命令设置，所有轴归位到此位置
- **位置追踪**：`_currentPos`（步数）←→ `_stepsToMm()` (毫米)；`_rawTargetPos` 保存原始目标防止补偿累积
- **home 偏移**：扫描启动时记录当前全局位置 → 扫描结束后可恢复
- **纯软件限位**：无物理限位开关，通过 `平台尺寸 × STEPS_PER_MM` 钳位

---

## 9. 通信子系统

### 9.1 三通道输出

```
                     ┌──────────────┐
         main.cpp    │  transmitData │
         loop() ────►│  scanner      │──► WiFi TCP send
                     │  _emitData    │
                     └──────┬───────┘
                            │
                     ┌──────▼───────┐
                     │ Serial.println│  ← USB CDC (UART0)
                     │ Serial0.println│ ← 物理 UART0 TX/RX (GPIO43/44)
                     └──────────────┘
```

数据通过 Serial (USB CDC) + Serial0 (UART0, GPIO43/44) + WiFi TCP 三通道发送，**WiFi TCP 仅当客户端已连接时才发送**。

### 9.2 数据格式

**普通模式**（每 100ms）：
```
B=+125.300Gs F=1 T=123s
│          │   │
│          │   └── 系统运行时间 (秒)
│          └────── 滤波状态 (1=开启, 0=关闭)
└───────────────── 磁场值 (高斯, 3位小数)
```

**扫描模式**（点扫: 每点一次; 线扫: 每个网格点）：
```
SCAN,X=10.000,Y=5.000,Z=2.000,B=125.300
     │      │      │      │
     │      │      │      └── 磁场值
     │      │      └───────── Z 坐标 (mm)
     │      └──────────────── Y 坐标 (mm)
     └─────────────────────── X 坐标 (mm)
```

**扫描完成**：
```
SCAN,DONE
```

### 9.3 命令接收

三个通道并行接收命令：

- **Serial (USB CDC)**：逐字符缓冲，遇 `\n` 或 `\r` 触发解析
- **Serial0 (UART0, GPIO43/44)**：逐字符缓冲，遇 `\n` 或 `\r` 触发解析
- **WiFi TCP**：通过 TCP socket 接收字符串，存入接收缓冲区
- 每个 `loop()` 迭代中，`wifi_server.getCommand()` 读取并清空 TCP 接收缓冲区

命令统一由 `scanner.processCommand()` 解析——简单的字符串匹配（非完整 JSON 解析），以 `"cmd"` 字段路由到对应处理函数。

---

## 10. 显示子系统

### 10.1 两种显示模式

**普通模式** (`display.update()`):

```
┌──────────────────────────────┐
│ Runtime: 00:05:30            │  ← 运行时间
│──────────────────────────────│
│     +125.30 Gs               │  ← 大号磁场值 (2x字体)
│                              │
│ Filter: ON                   │  ← 滤波器状态
│──────────────────────────────│
│ UART     S:2ms              │  ← 输出通道 + 采样间隔
└──────────────────────────────┘
```

**扫描模式** (`display.updateScan()`):

```
┌──────────────────────────────┐
│ SCANNING 45%                 │  ← 进度百分比
│──────────────────────────────│
│ X=50.0 Y=25.0                │  ← 当前位置
│                              │
│     +125.30 Gs               │  ← 大号实时磁场值
│                              │
│ ████████████░░░░░░░░░░░░░░░░ │  ← 进度条 (128×10 像素)
└──────────────────────────────┘
```

### 10.2 OLED 初始化失败处理

`display.begin()` 中如果 `oled->begin()` 失败，函数直接 `return`，后续 `update()` / `updateScan()` 检查 `_oled` 指针为空则跳过——**不会导致系统崩溃**。

---

## 11. 命令协议

### 11.1 命令一览

| 命令 | 参数 | 说明 |
|------|------|------|
| `home` | — | 所有轴移动到软件零点 |
| `stop` | — | 立即停止所有电机并释放使能 |
| `move` | x, y, z, speed | 相对位移（mm），speed 可选 |
| `scan_point` | x0,x1,y0,y1,z,res,resx,resy,speed,dir | 单向回零点扫 |
| `scan_line` | x0,x1,y0,y1,z,res,resx,resy,speed,dir | 单向回零线扫 |
| `config` | x, y, z | 运行时修改平台尺寸限位 |
| `wifi` | ssid, password | 运行时修改 WiFi 凭据 |
| `defect` | enable (0/1) | 切换暗伤模式（滤波窗口 8↔3） |

### 11.2 JSON 简易解析器

系统使用轻量级的字符串解析（非完整 JSON parser）：

```
_parseFloat(json, key, defaultValue)
  1. 查找 "\"key\""
  2. 查找下一个 ':'
  3. 跳过空白
  4. 提取数字字符串直到 ',' , '}' 或空白
  5. String.toFloat()

_parseStr(json, key)
  1. 查找 "\"key\""
  2. 查找 ':' 后的第一个 '"'
  3. 查找下一个 '"'
  4. 返回引号间子串
```

支持宽松格式：多余空格/制表符会被跳过。

---

## 12. 扫描模式状态机详解

### 12.1 点扫完整时序

```
帧0:  MOVE_Z   → 三轴同时移动到 (x0, y0, z)
       ...       (并行移动，最快到达的轴等待)
帧N:  MOVE_Z完成
       ├─ setPosition(0,0,0) ← 到达后归零位置计数器
       │
帧N+1: MOVE_FAST  → 移动到快速轴起点 + 0×resFast (第一个点)
       ...
帧M:  MOVE_FAST完成
       │
帧M+1: DWELL  → 停留 200ms (等待机械稳定 + 传感器建立时间)
       ...
帧M+K: DWELL完成 (200ms到)
       ├─ _emitData() → 输出 "SCAN,X=...,Y=...,B=..."
       ├─ targetFast += resFast
       ├─ 本行未完成? → MOVE_FAST (移动到下一个点)
       └─ 本行完成?
           ├─ 最后一行? → COMPLETE
           └─ 非最后行:
               ├─ STEP_SLOW → 慢速轴前进一步
               ├─ SETTLE → 等待 150ms (慢速轴机械稳定)
               ├─ FAST_RETURN → 快速轴快速返回
               │                (不采集数据)
               └─ MOVE_FAST → 开始新一行
```

### 12.2 线扫完整时序

```
帧0:  MOVE_Z   → 三轴同时移动到 (x0, y0, z)
       ...
帧N:  MOVE_Z完成
       ├─ setPosition(0,0,0)
       │
帧N+1: LINE_FAST → 快速轴连续移动到 totalFastSteps
       ├─ 位置追赶采样: _emitData() (每经过一个网格点采样一次)
       ...
帧M:  LINE_FAST完成 (快速轴到达终点)
       ├─ _emitData() → 最后一次采样
       ├─ STEP_SLOW → 慢速轴前进一步
       ├─ SETTLE → 等待 150ms
       ├─ FAST_RETURN → 快速轴快速返回零点（不采样）
       ├─ FAST_RETURN_SETTLE → 等待 150ms 机械稳定
       └─ LINE_FAST → 下一行从零点正向扫描
       ...
最后一行完成 → COMPLETE
```

### 12.3 home 命令的特殊逻辑

```
_cmdHome():
  1. 清空扫描状态 (数据、标记)
  2. 当前位置 += 记录的 homeOffset (恢复全局坐标)
  3. 所有轴 moveTo(0)
  4. homeOffset 归零
```

---

## 13. 数据时序图

```
时间轴 →

传感器:    |──2ms──|──2ms──|──2ms──|──2ms──|──2ms──|──2ms──|
           S1       S2       S3       S4       S5       S6

滤波器:    sum-=old, window[i]=S, sum+=S, avg=sum/count  (每个样本执行一次)

普通模式:
  发送:    |───────────100ms───────────|───────────100ms───────────|
           发送(B,F,T)                 发送(B,F,T)

  显示:    |────────────────────200ms───────────────────|──────────|
           刷新 OLED                                     刷新 OLED

扫描模式(点):
  发送:    点1停留200ms→发送  点2停留200ms→发送  点3停留200ms→发送
           ↑                  ↑                  ↑
           DWELL完成          DWELL完成          DWELL完成

扫描模式(线):
  发送:    |─网格点─|─网格点─|─网格点─|─网格点─|─网格点─|
           采样1      采样2      采样3      采样4      采样5
           (位置追赶采样，每个整数网格点采样一次)

电机:     每帧 update（最大可行速率轮询）
           └─ dt积分步数 → 更新位置 → 更新频率状态机
```

---

## 14. 异常处理与边界条件

### 14.1 传感器异常

| 场景 | 处理方式 |
|------|---------|
| ADS1115 初始化失败 | 打印错误信息，每 30s 重试一次 |
| ADC 读取时未初始化 | `readRawDifferentialVoltage()` 返回 0 |
| I2C 通信超时 | Adafruit 库内部处理，返回值无效 |

### 14.2 电机异常

| 场景 | 处理方式 |
|------|---------|
| 丢步 | 软件无法检测，依赖硬件校准预防 |
| 目标位置 = 当前位置 | `moveTo()` 直接返回，不动作 |
| 超平台边界 | `move` 命令钳位到 `[0, platformSteps]` |
| EN 未使能时调用 moveTo | 直接返回 |
| 高频下 LEDC 毛刺 | 速度补偿表 + 20ms 频率更新节流 |
| 减速区大于剩余距离一半 | 减速区自动缩小到 `totalDist / 2` |

### 14.3 扫描异常

| 场景 | 处理方式 |
|------|---------|
| 扫描中收到新命令 | `processCommand()` 直接覆盖状态 |
| 扫描范围为零 (x0==x1) | 单点扫描 |
| stop 命令 | 立即停止所有电机 + 释放使能 + 状态归零 |
| 平台尺寸为 0 | 由参数钳位保证最小有效值 |

### 14.4 通信异常

| 场景 | 处理方式 |
|------|---------|
| WiFi TCP 客户端断开 | `disconnectCount` 递增，自动等待重连 |
| 串口缓冲区溢出 | `while(Serial.available())` 循环消费 |
| USB 未连接 | `Serial.println()` 写入缓冲区但不阻塞 |

### 14.5 显示异常

| 场景 | 处理方式 |
|------|---------|
| OLED 初始化失败 | `_oled` 保持 nullptr，后续 `update()` 跳过 |
| OLED I2C 通信失败 | Adafruit 库内部处理 |

---

## 附录 A：关键宏定义速查

| 宏 | 值 | 所属子系统 |
|----|-----|-----------|
| `FILTER_WINDOW_SIZE` | 8 | 滤波 |
| `FILTER_SAMPLE_INTERVAL_MS` | 2 | 采样间隔 (ms) |
| `TMR_SENSITIVITY` | 10.89 | 传感器 |
| `ADC_USED_ADDR` | 0x49 | 传感器 |
| `ADC_GAIN` | GAIN_FOUR (±1.024V) | 传感器 |
| `MOTOR_STEPS_PER_MM_X` | 52.88 | 电机 |
| `MOTOR_STEPS_PER_MM_Y` | 557.3 | 电机 |
| `MOTOR_STEPS_PER_MM_Z` | 52.88 | 电机 |
| `MOTOR_DEFAULT_FREQ_HZ` | 1000 | 电机 |
| `MOTOR_ACCEL_START_HZ` | 200 | 电机 |
| `MOTOR_ACCEL_RAMP_MS` | 600 | 电机 |
| `MOTOR_DIR_SWITCH_DELAY_US` | 2000 | 电机 |
| `SCAN_PLATFORM_X_MM` | 100.0 | 扫描 |
| `SCAN_PLATFORM_Y_MM` | 100.0 | 扫描 |
| `SCAN_PLATFORM_Z_MM` | 186.0 | 扫描 |
| `DISPLAY_REFRESH_MS` | 200 | 系统 |
| `DATA_SEND_INTERVAL_MS` | 100 | 系统 |
| `MOTOR_LEDC_RESOLUTION` | 8 | LEDC |

---

## 附录 B：文件依赖关系

```
main.cpp
├── config.h           (所有硬件宏定义)
├── sensor.h/cpp       → Adafruit_ADS1X15, Wire
├── filter.h/cpp       → config.h
├── display.h/cpp      → Adafruit_SSD1306, Adafruit_GFX, Wire
├── button.h/cpp       → config.h
├── stepper.h/cpp      → config.h (LEDC)
├── scanner.h/cpp      → config.h, stepper.h
└── wifi_server.h/cpp  → WiFi, WiFiServer, WiFiClient
```

编译入口：`main.cpp` → `setup()` → `loop()`。每个 `.cpp` 文件内实例化一个全局单例（`sensor`, `filter`, `display`, `noiseButton`, `motorX/Y/Z`, `scanner`, `wifi_server`），无动态内存管理（除 OLED/ADC/WiFi 对象在 `begin()` 中 `new` 分配）。
