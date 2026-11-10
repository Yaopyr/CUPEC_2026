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
7. [闭环电机子系统(ZDT_XS UART)](#7-闭环电机子系统zdt_xs-uart)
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
├── I2C1 (Wire1): GPIO9=SDA, GPIO10=SCL ─── ADS1115 (0x48, 双通道)
│   ├── AIN0-AIN1 差分输入 ─── TMR265x#1 VOUT1-VREF1 (BX 切向)
│   └── AIN2-AIN3 差分输入 ─── TMR265x#2 VOUT2-VREF2 (BZ 法向)
├── I2C0 (Wire):  GPIO14=SDA, GPIO13=SCL ── SSD1306 OLED (0x3C)
├── GPIO4  (INPUT_PULLUP) ─── SW1 降噪切换按钮 (按下→GND)
├── UART1 (Serial1): GPIO11=TX, GPIO12=RX ─── ZDT 闭环电机总线(地址1=X, 2=Y, 3=Z)
├── USB CDC (Serial) ─── 原生 USB 口，虚拟串口 (ARDUINO_USB_CDC_ON_BOOT=1)
└── UART0 (Serial0): GPIO43=TX, GPIO44=RX ─── 板载 USB-UART 桥的另一个 COM 口
```

**电机总线接线**：ESP32 TX(GPIO11) 并接三台电机的 RX；各电机 TX 接肖特基二极管阴极，二极管阳极并接 ESP32 RX(GPIO12,共阳极),GPIO12 需 4.7kΩ 上拉。

### 2.2 双 I2C 总线设计

| 总线 | SDA | SCL | 设备 | 地址 | 速率 |
|------|-----|-----|------|------|------|
| Wire1 (I2C1) | GPIO9 | GPIO10 | ADS1115 ADC (双通道) | 0x48 | 400kHz |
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
│ Serial0.setTxBufferSize(2048)│  UART0 TX 环形缓冲（须在 begin() 前）
│ Serial0.begin(115200,8N1,    │  UART0: RX=GPIO44, TX=GPIO43
│              44, 43)         │
│ delay(500)                   │  等 USB CDC 枚举完成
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
│   ├─ new WiFiServer(port)     │  仅创建对象，此时尚未监听
│   ├─ WiFi.mode(WIFI_STA)      │
│   └─ WiFi.begin(ssid, pass)   │  异步连接；update() 检测到
│                               │  WL_CONNECTED 后才 server->begin()
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ sensor.begin()               │  初始化 ADS1115 (I2C1)
│   ├─ Wire1.begin(GPIO9,10)   │
│   ├─ ads->begin(0x48)        │  ← 失败则 _initialized=false
│   ├─ ads->setGain(GAIN_TWO)  │  GAIN_TWO，±2.048V 满量程
│   ├─ setDataRate(475SPS)     │  单次转换 ≈2.1ms，两读一轮 ≈4.8ms
│   └─ 双通道各试读一次        │  DIFF_2_3(BZ) + DIFF_0_1(BX)
└──────────────┬───────────────┘
               ▼
       ┌───────┴───────┐
       │ isConnected()? │
       ├─── YES ───────┤
       │               │ NO → 打印 ERROR，不阻塞继续启动
       ▼               │     后台 1s 健康探测 / 5s 节流重连
┌──────────────────────────────┐
│ filter.begin()               │  滑动窗口清零
│ filterBx.begin()             │  BZ/BX 各一个滤波器实例
│ setEnabled(true) × 2         │  默认开启滤波
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ noiseButton.begin()          │  GPIO4 INPUT_PULLUP
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ Stepper::beginBus()          │  初始化共用 UART1 总线 (115200 8N1)
│ delay(MOTOR_BOOT_DELAY_MS)  │  等驱动器上电就绪 (2000ms)
│ motorX.begin()               │  各电机: 0x1F 在线检测
│ motorY.begin()               │        + 0x3B 校准检查
│ motorY.invertDirection(true) │        + 0x0A 位置清零; 三轴坐标取反
│ motorZ.begin()               │  begin 失败不阻塞,标记离线
│ motorZ.enable()              │  Z轴开机即锁定,防重力下坠
│ Stepper::probeBus()          │  广播 00 15 6B 探测总线应答
│ (MOTOR_SELFTEST=1 时)        │  额外打印各寄存器/0x3A译码/相电流 + 0x42 参数块
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ scanner.begin(&X, &Y, &Z)   │  注入电机指针
│ scanner.setSpeed(10mm/s)     │
│ setWifiReconfigureCb(...)    │  wifi 命令改凭据时回调 wifi_server
└──────────────┬───────────────┘
               ▼
┌──────────────────────────────┐
│ systemStartTime = millis()  │
│ Serial/Serial0.println(...)  │   ← 注意：此时才打印 "CUPEC 2026 TMR Magnetometer Ready"
│ Serial/Serial0.println(命令) │   scan_point, scan_line, home, move, stop, config, defect, wifi 共 8 条
└──────────────┬───────────────┘
               ▼
          进入 loop()
```

**关键注意点**：如果 ADS1115 初始化失败（`isConnected() == false`），程序只打印 ERROR，**不阻塞启动**——主循环每 1 秒做一次 I2C 健康探测，`sensor.begin()` 内部还有 5 秒重连节流（采样读取失败路径另有 30 秒一次的 `begin()` 重连）。电机 `begin()` 失败（0x1F 无应答）不阻塞启动，只打印 ERROR 并标记离线——离线电机的 `moveTo` 直接视为到达，扫描状态机不会死等；离线轴由主循环每 `MOTOR_RECHECK_MS`（5 秒）轮转重探测一个轴。Z 轴电机开机即使能锁定（防重力下坠），OLED 先于 WiFi 初始化——即使传感器失败也能看到启动画面，方便排查。

---

## 4. 主循环架构

`loop()` 以 **最大可行速率运行（无延迟轮询）**，每次迭代执行以下固定顺序的任务队列：

```
loop() 单次迭代
│
├─ 0. WiFi 轮询
│   wifiServer.update()        // 非阻塞状态检查 + accept + 读 socket 入命令队列
│
├─ 1. 按钮检测
│   noiseButton.update()        // 消抖状态机，~2μs
│   if (consumeToggle())        // 检测到下降沿
│       noiseEnabled = !noiseEnabled
│       filter.setEnabled(...)  // 重新使能时清空窗口
│       filterBx.setEnabled(...) // BX 同步开关
│
├─ 2. 串口命令接收
│   while (Serial.available())   // USB CDC；缓冲上限 512 字节，超长丢整行
│       逐字符读取，遇 \n/\r 触发 processIncomingCommand()
│   while (Serial0.available())  // UART0 同上
│
├─ 3. WiFi 命令接收
│   wifiServer.readCommand()    // 从 TCP 命令队列取一条（队列空返回空串）
│   processIncomingCommand()    // 解析 JSON 命令
│
├─ 4. 传感器 I2C 健康探测 (每 1s)
│   sensor.checkConnection()    // 仅已初始化时探测（1s 节流）
│   if !isConnected(): sensor.begin()   // 内部 5s 重连节流
│
├─ 5. 电机离线自愈 (每 MOTOR_RECHECK_MS = 5s，轮转一个轴)
│   s->recheck() 成功后 scanner.invalidateHoming() + WARNING
│
├─ 6. 传感器采集 (条件触发)
│   if (now - lastSampleTime >= 2ms)  // FILTER_SAMPLE_INTERVAL_MS 只是下限门限
│       双通道同拍读 rawB / rawBx（每帧两次单次转换，各 ≈2.1ms，一轮 ≈4.8ms）
│       NAN 不进滤波器；filteredField / filteredFieldBx = filter.update(raw)
│
├─ 7. 电机状态更新 (仅非扫描期)
│   if (!scanner.isScanning()):
│       motorX.update(); motorY.update(); motorZ.update()
│   // 扫描期由 scanner.update() 内部驱动，避免双重更新
│
├─ 8. 扫描数据输出（每轮最多 MAX_TX_PER_LOOP=8 条）
│   for (i = 0; i < MAX_TX_PER_LOOP && scanner.hasOutputData(); i++)
│       String data = scanner.popOutputData()
│       Serial.println(data)                  // USB CDC
│       #if SERIAL0_SCAN_DATA → Serial0.println(data)  // =0 时仅跳过 "SCAN," 行，控制行照发
│       wifiServer.send(data.c_str())         // WiFi TCP
│
├─ 9. 扫描模式专属逻辑
│   if scanner.isScanning():
│       scanner.setFieldValue(rawFieldLatest, rawFieldLatestBx)
│       scanner.update()        // 驱动状态机 + 电机
│       if DISPLAY_REFRESH_SCAN_MS(500ms) 显示间隔:
│           display.updateScan(进度, X, Y, B, BX)
│
└─ 10. 普通模式专属逻辑
    if !scanner.isScanning():
        if 100ms 发送间隔:
            transmitData(B=..., F=1/0, W=窗口, T=runtimeSec, BX=...)
            输出到 Serial + Serial0 + WiFi TCP（NAN 通道输出 ERR）
        if 200ms 显示间隔:
            display.update(运行时间, 磁场, BX, 滤波状态, 窗口)
```

### 4.1 定时节拍总结

| 事件 | 间隔 | 触发条件 |
|------|------|---------|
| 传感器采样 + 滤波 | 2ms 门限（实际一轮双通道 ≈4.8ms） | `now - lastSampleTime >= FILTER_SAMPLE_INTERVAL_MS` |
| 传感器 I2C 健康探测 | 1s | `now - lastSensorCheckMs >= 1000` |
| 电机离线重探测 | 5s（`MOTOR_RECHECK_MS`，每轮一个轴） | `now - lastMotorRecheckMs >= MOTOR_RECHECK_MS` |
| 普通模式数据发送 | 100ms | `now - lastTransmitTime >= DATA_SEND_INTERVAL_MS` |
| 普通模式显示刷新 | 200ms | `now - lastDisplayTime >= DISPLAY_REFRESH_MS` |
| 扫描模式显示刷新 | 500ms | `now - lastDisplayTime >= DISPLAY_REFRESH_SCAN_MS` |
| 扫描线采样 | 每个网格点 | 位置追赶采样：当前位置到达下一个整数网格点 |
| 电机到位状态轮询 | 30ms（仅运动中） | 0x3A，`now - _lastStatusPollMs >= 30` |
| 电机实时位置轮询 | 6ms（仅运动中） | 0x32（输入脉冲数），线扫追赶采样用，`now - _lastPosPollMs >= 6`；与状态轮询按"超期比例"公平交替，谁都不会被饿死 |
| 按钮消抖 | 50ms | `now - _lastDebounceTime > 50` |

> 电机轮询走共用 UART1 总线：每次 `Stepper::update()` 最多发起一次 UART 事务；状态轮询与位置轮询都到期时按"超期比例"公平交替（原为状态优先的硬 `else if`，循环一圈 ≥30ms 时位置轮询会被彻底饿死）。定长寄存器（0x32/0x3A/0x27）收齐完整帧即返回，单次查询典型耗时 ~1ms；长度不定的命令应答仍按 `MOTOR_FRAME_GAP_MS`(20ms) 字节间隔判帧，观察窗口为 `MOTOR_ACK_WINDOW_MS`(150ms)。

---

## 5. 传感器子系统

### 5.1 数据流

```
TMR265x(BZ)              ADS1115                    Sensor                   Filter
┌──────────┐            ┌──────────┐              ┌──────────┐             ┌──────────┐
│ VOUT2    ├──AIN2──────►│ PGA=2x (GAIN_TWO)  │──16bit──►   │ diff→V   │──mV/Gs──►  │ 滑动窗口 │──►rawB/(filtered)
│ VREF2    ├──AIN3──────►│ ±2.048V            │   raw       │ raw→mag  │  各通道   │ 均值×2   │
└──────────┘  差分      └──────────┘              └──────────┘             └──────────┘
TMR265x(BX) 同构: VOUT1/VREF1 → AIN0/AIN1。两通道同拍交替读取,各配一个 Filter 实例,输出 BZ 与 BX。
⚠ 代码里的 SENSOR_CH_B/_BX 是逻辑角色 ID，不是 AIN 编号；物理映射只在 sensor.cpp 中。
```

### 5.2 关键公式

```
差分电压:  V_diff = raw × (2.048V / 32768)          // raw ∈ [-32768, 32767]，GAIN_TWO 满量程
磁场强度:  B_Gs   = V_diff × 1000 / TMR_SENSITIVITY_{B|BX}  // 两通道独立标定,默认 10.89 mV/Gs
```

### 5.3 Sensor::begin() 异常路径

```
begin()
  ├─ if (_initialized) return;      // 已初始化则直接返回（防止重复初始化泄漏内存）
  ├─ 距上次重连不足 5s 则直接返回（重连节流）
  ├─ 创建 Wire1 实例 (GPIO9, GPIO10, 400kHz)
  ├─ ads->begin(0x48, Wire1)
  │   ├─ 成功 → setGain(GAIN_TWO) + setDataRate(475SPS) → 双通道各试读一次 → _initialized = true
  │   └─ 失败 → 释放 _ads / _adcWire 后 return（未置 true，仍为未初始化）
  │
  └─ 返回后，调用方检查 isConnected()
      ├─ true  → 继续启动
      └─ false → 打印 ERROR 并继续启动；后台 1s 探测 / 5s 节流重连
```

**readMagneticField() 容错**：如果 `_initialized == false`，`readRawDifferentialVoltage()` 直接返回 `NAN`（不是 0），不会崩溃；读取超时会置 `_initialized = false` 并返回 `NAN`，读数饱和（|raw| ≥ 32700）同样返回 `NAN`，数据行如实输出 `ERR`。

---

## 6. 滤波子系统

### 6.1 算法：滑动窗口均值滤波

- **窗口大小**：8 个样本（`FILTER_WINDOW_SIZE`）
- **时间复杂度**：O(1) — 每次只需一次减法、一次赋值、一次加法、一次除法
- **空间复杂度**：O(N) — 环形缓冲区

```cpp
// 核心逻辑 (filter.cpp:31-43)
_sum -= _window[_index];                    // 减去最旧值
_window[_index] = rawValue;                 // 存入新值
_sum += rawValue;                           // 累加新值
_index = (_index + 1) % _activeWindowSize;  // 环形指针前进(按当前窗口大小取模)
if (_count < _activeWindowSize) _count++;   // 窗口未满时计数递增
_filteredValue = _sum / (float)_count;      // 返回均值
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

## 7. 闭环电机子系统（ZDT_XS UART）

三轴 ZDT_XS 闭环步进驱动器挂在同一条 UART 总线上：MCU 只负责下发位置命令并轮询到位，速度规划与电机闭环全部由驱动器内部完成。MCU 侧不再有 LEDC PWM、S-Curve 与速度补偿。

### 7.1 驱动方式

三轴共用 UART1（Serial1，115200 8N1），靠从机地址区分（1=X，2=Y，3=Z）。帧格式为 `[地址][功能码][参数...][0x6B]`，帧尾固定 `0x6B`。主要命令：

| 命令 | 帧内容 | 说明 |
|------|--------|------|
| 位置运动 | `0xFD 方向 RPM 加减速档 脉冲数` | 运动模式 **0x02**（相对当前实时位置），同步标志 0（立即执行） |
| 停止 | `FE 98 00` | 立即停止 |
| 使能 | `F3 AB 01 / 00` | 01=使能锁定，00=松轴 |
| 位置清零 | `0A 6D` | 上电位置定义为软件零点 |
| 解除堵转保护 | `0E 52` | 保护触发后恢复 |
| 状态标志 | `0x3A` | bit1 已到达 / bit2 堵转 / bit3 堵转保护触发 |
| 实时位置 | `0x32` | 输入脉冲数（位置寄存器）——位置真源；`0x36` 编码器寄存器用于自检/诊断打印与归零搜索的"编码器无位移"兜底，不参与位置换算 |

**位置基准同步**：位置命令固定用运动模式 0x02（相对当前实时位置），每次发运动命令前当场读一次 `0x32` 同步参考点——每程都从电机实际所在处重算，急停/堵转打断后误差不累积；读不到时按软件位置推算，总线偶发错误也能走。

### 7.2 坐标映射

软件坐标 `s`（scanner 看到的脉冲坐标）与驱动器坐标 `q` 的换算：

```
q = _coordOffset + _dirSign × s
```

- **逐轴方向取反**：当前三轴 `_dirSign` 均为 −1（`MOTOR_X/Y/Z_INVERTED=true` 逐轴 `invertDirection(true)`），把软件坐标整体翻成 q = 偏移 − s
- **`setPosition(p)`**：以位置寄存器（0x32）实测值重算 `_coordOffset`，把当前物理位置定义为 `p`（软件零点设定用）；读不到时按旧映射推算，保持偏移连续
- `begin()` 时执行 0x0A 位置清零：上电位置即软件零点，偏移归零

### 7.3 加减速

由驱动器内部梯形加减速完成，MCU 只下发目标速度与脉冲数：

- **加减速档位** `MOTOR_ACCEL_LEVEL = 200`：速度每 `(256 - 档位) × 50µs` 变化 1RPM（200 → 每 2.8ms 变化 1RPM，现场验证值）；档位 0 = 直接启动
- **速度语义为 mm/s**：`setSpeed(mmPerSec)` 内部换算为 RPM 下发——`RPM = mm/s × 800脉冲/mm × 60 ÷ 3200脉冲/圈 = mm/s × 15`
- 不再有 MCU 侧 S-Curve、LEDC 频率校准与高速速度补偿

### 7.4 到位检测（两阶段）

```
moveTo() → 读 0x32 实时位置 → 计算增量 → 发 0xFD(模式 0x02) → _moving = true
   │
   ▼  update() 中每 30ms 轮询 0x3A 状态标志
┌────────────────────────────────────────────────┐
│ 阶段一: bit1(到位)=0 → _sawClear = true         │ 等旧到位标志清零,确认新目标生效
│ 阶段二: bit1(到位)=1 → 满足以下之一才认可到位:   │
│           ① _sawClear == true(已观察到清零)     │
│           ② 运动时长 ≥ 预估时长(从未清零的兜底)  │
└────────────────────────────────────────────────┘
   │ 认可到位 → _finishArrive()（读 0x32 校验，见 7.5）
   ▼
超时兜底: 预估时长 ×2 + 2s 仍未到位 → 急停(FE 98 00) + 位置重同步 + 报警
```

两阶段判定杜绝上一次运动的残留到位标志造成"瞬间误判到达"。预估时长 = 巡航段 + 加减速段（每 RPM 变化 (256-档)×50µs）+ 300ms 余量。

### 7.5 位置反馈

- **运动中**：每 6ms（`MOTOR_POS_POLL_MS`）读 0x32 位置寄存器刷新 `_currentPos`，供线扫描位置追赶采样使用（定长应答收齐即返，一次 ~1ms；与 30ms 的状态轮询公平交替）
- **到位校验**：`_finishArrive()` 再读一次 0x32，|实测 − 目标| > `MOTOR_POS_TOL_PULSES`（80 脉冲 = 0.1mm）打印报警（不阻塞），位置以实测为准；读不到则信任软件目标
- **急停重同步**：`stop()` 后立即读 0x32 重同步——位置轮询有 6ms 滞后，高速下急停位置会偏
- **使能重同步**：`enable()` 时同样以 0x32 位置重同步，松轴期间被手动挪动也能跟踪

### 7.6 异常处理

```
0x3A bit2(堵转) / bit3(堵转保护) 置位
   │
   ├─ 有剩余重试次数 → 0x0E 52 解除保护 → 重发运动命令(_retryLeft--)
   └─ 无剩余次数     → 停止电机 + 报警（视为到达，避免扫描状态机死等）
```

- 运动命令应答 `0xE2`（保护错误）时同样先查堵转保护标志，解除后重发一次
- 应答 `12 / 22`（条件不满足：已在零点/限位）按已到达处理
- 其它明确失败（`EE` 格式错误 / 持续 `E2`）→ 不动作，按已到目标处理并打印 ERROR
- **离线电机**（`begin()` 时 0x1F 无应答）：所有运动命令直接视为到达，每 2s 节流打印告警提醒排查；主循环每 `MOTOR_RECHECK_MS`（5s）轮转重探测一个轴，恢复在线后清离线标记并作废归零状态（需重新归零）

### 7.7 关键参数

| 参数 | 值 | 说明 |
|------|-----|------|
| MOTOR_ACCEL_LEVEL | 200 | 加减速档位：每 (256-档)×50µs 变化 1RPM（现场验证值），0=直接启动 |
| MOTOR_POS_POLL_MS | 6 | 运动中实时位置轮询间隔（线扫追赶采样用） |
| MOTOR_STATUS_POLL_MS | 30 | 到位标志轮询间隔 |
| MOTOR_UART_RX_TIMEOUT_MS | 100 | 单次查询应答总超时 |
| MOTOR_POS_TOL_PULSES | 80 | 到位校验容差 0.1mm，超差报警 |
| MOTOR_MAX_RETRY | 1 | 堵转保护解除后自动重发次数 |
| 速度范围 | 0.5~100 mm/s | ≈7.5~1500 RPM，换算 RPM = mm/s × 15 |

**`update()` 调度约束**：非阻塞，每次调用最多发起一次 UART 事务——状态轮询（0x3A）与位置轮询（0x32）都到期时按"超期比例"公平交替。定长寄存器查询收齐完整帧即返回，单次典型耗时 ~1ms；应答总超时 100ms。

---

## 8. 扫描控制子系统

### 8.1 命令路由

```
processIncomingCommand(cmd)              // main.cpp:61-65
    │
    └─ scanner.processCommand(cmd)       // 取 JSON 的 "cmd" 字段分发 (scanner.cpp:382-424)
        ├─ "scan_point" → _startPointScan(cmd)
        ├─ "scan_line"  → _startLineScan(cmd)
        ├─ "home"       → _cmdHome(speed, 缺省 MOTOR_HOME_SPEED_MMPS)
        ├─ "move"       → _cmdMove(cmd)
        ├─ "stop"       → _cmdStop()
        ├─ "config"     → _cmdConfig(cmd)
        ├─ "wifi"       → _cmdWifi(cmd)
        ├─ "defect"     → _cmdDefect(cmd)
        └─ 其它         → Serial/Serial0 打印 "ERROR: Unknown command: <cmd>"
```

### 8.2 两种扫描模式对比

| 特性 | scan_point (点扫描) | scan_line (线扫描) |
|------|---------------------|---------------------|
| 快速轴移动方式 | 步进→停止→采集→步进 | 连续移动→位置追赶采样 |
| 数据采集时机 | 每个点停留 200ms 后 | 位置追赶采样——每经过一个网格点采样一次 |
| 行间返回方式 | 行末返回 0（不采样），下一行仍从 0 正向扫描 | 行末返回 0（不采样），下一行仍从 0 正向扫描 |
| 采样密度 | 由 resolution 决定 | 由 resolution + 速度决定 |
| 适用场景 | 精确磁场分布测量 | 快速大面积巡扫 |

### 8.3 扫描状态机（共 12 个枚举态：11 扫描阶段 + 1 归零阶段）

```
                          ┌──────────────────────────────────────────┐
                          │              scanner.update()             │
                          └──────────────────────────────────────────┘

    （前置：PHASE_MOVE_XY → PHASE_Z_APPROACH 对刀(堵转) → PHASE_Z_LIFT 提离，扫描面定义为 Z=0）

    PHASE_Z_LIFT 提离到位
        │
        ├── scan_line  ──► PHASE_LINE_FAST   快轴 0→total 连续移动 + 位置追赶采样
        │
        └── scan_point ──► PHASE_MOVE_FAST ──► PHASE_DWELL(驻留 200ms 累加平均)
                                                    │ 发射本点数据
                                                    ▼
                                            未到行尾 → 更新目标快轴 → PHASE_MOVE_FAST
                                                    │ 到行尾(本行最后一点)
                                                    ▼
                     ┌───────────────────────────────────────────────┐
                     │ 慢轴 moveTo(下一行) 与 _startRowReturn() 同时发起
                     │   └─► PHASE_FAST_RETURN：快轴 total→0（不采样）
                     └───────────────────┬───────────────────────────┘
                                         ▼
                     PHASE_STEP_SLOW   等慢轴与快轴都停稳
                                         ▼
                     PHASE_SETTLE      150ms 等待机械振荡衰减
                                         │
                         ┌───────────────┴───────────────┐
                    scan_line                        scan_point
                         ▼                               ▼
                   PHASE_LINE_FAST                  PHASE_MOVE_FAST
                   (新行 0→total)                   (新行首点) → PHASE_DWELL
                         │                               │
                         └───────────────┬───────────────┘
                                         ▼
                    最后一行结束 → PHASE_COMPLETE
                    发 "SCAN,OVERFLOW=n"(若有) + "SCAN,DONE"，X/Y 松轴，Z 保持使能锁定
```

### 8.4 扫描参数解析

`scan_point` 和 `scan_line` 命令支持的 JSON 参数：

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `x0`, `y0` | 0 | 扫描起点 (mm) |
| `x1`, `y1` | 平台尺寸 | 扫描终点 (mm) |
| `x`, `y` | 平台尺寸 | 兼容旧版：end range |
| `z` | 0 | 提离距离 (mm)：Z 对刀接触样品后正向退回的距离，0 = 不提离（扫描面=接触点） |
| `res` / `resx` / `resy` | 1.0 | 分辨率 (mm) |
| `speed` | 10 | 扫描速度 (mm/s)，范围 0.5~100 |
| `dir` | "x" | 扫描方向："x"=沿X轴（默认），"y"=沿Y轴，指定轴为快速扫描轴 |

参数容错：
- 超出平台范围自动钳位（X [0,平台X]、Y [Y下限,Y上限]、`z` 提离 ≤ 平台Z）
- `x0 > x1` → `x0 = x1`（范围归零：快轴补一个网格步长，每行采样 2 个点（0 与 1 步），行数仍由慢轴分辨率决定）
- `resX` / `resY` 最小值 1 步

### 8.5 坐标系统

- **软件零点**：`home` 命令做物理寻端（Z 正向 / X 负向 / Y 负向搜索至堵转）后定义：
  X∈[0,平台X]、Y∈[0,平台Y]（负止点=0）、Z∈[-平台Z,0]（顶部=0，向下为负）；上电时 `0A 6D` 清零使上电位置暂为 0，归零后才与机械端点对齐
- **位置追踪**：`_currentPos`（脉冲）←→ `_stepsToMm()` (毫米)；运动中由位置寄存器 0x32 轮询实时刷新
- **扫描坐标**：`home` 用三轴堵转寻端定义平台绝对零点（X/Y 负止点、Z 顶止点）。扫描时 `x0/y0` 是平台绝对坐标，X/Y 先移动到该点并执行一次 `home` 之后的绝对映射；内部行计数器以扫描原点为 0，SCAN 输出时用 `_absOffsetSteps*` 换算回平台绝对坐标（恒为 x0..x1 / y0..y1）。Z 对刀接触样品、提离后把该处定义为扫描面 Z=0。快轴每行固定 0→终点单向采样，行末返回 0 不采样；返回 0 若落在快轴负止点（沿 X 扫且 `x0≈0`，或沿 Y 扫且 `y0≈0`），用 `searchTo(-_mmToSteps(MOTOR_RETURN_MARGIN_MM, _fastSpm()))`（2mm 短搜索）收尾：命中且距零点 ≤ `MOTOR_RETURN_ANCHOR_TOL_MM`(2mm) 则重锚 0，命中过远或搜索未命中且未越过零点则判卡阻中止，未命中但已越过零点则退回 0；返回段（`PHASE_FAST_RETURN`）不采样，搜索期间只按相电流(0x27)/编码器(0x36)判堵转，不轮询位置、不发射采样点。整批最后一次扫描结束后由上位机自动执行 `home` 重建绝对零点。未归零时固件拒绝扫描
- **纯软件限位**：无物理限位开关，`move` 按上述坐标系钳位（X [0,平台X]、Y [Y下限,Y上限]、Z [-平台Z,0]）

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
                     │ Serial.println│  ← USB CDC(原生 USB 口,COMx)
                     │ Serial0.println│ ← 物理 UART0 TX/RX (GPIO43/44,板载 USB-UART 桥 = 另一个 COMx)
                     └──────────────┘
```

数据通过 Serial (USB CDC) + Serial0 (UART0, GPIO43/44) + WiFi TCP 三通道发送，**WiFi TCP 仅当客户端已连接时才发送**。
**UART0 也发扫描数据**（`SERIAL0_SCAN_DATA = 1`，默认）：上位机可能连的就是 UART0（板载 USB-UART 桥）——两个 COM 口的空闲状态行一模一样，光看"收到 `B=...Gs`"分不出连的是哪个，关掉会表现成"扫描时图表全空、日志却还有空闲读数"。
一条 SCAN 行 ~4.4ms 的阻塞写已由 UART0 的 TX 环形缓冲（`SERIAL0_TX_BUFFER_SIZE`，环满仍阻塞不丢字节）吸收，主循环不再被它拖长；日志/告警/搜索明细行同样走 UART0。

### 9.2 数据格式

**普通模式**（每 100ms）：
```
B=125.300Gs F=1 W=8 T=123s BX=-2.310Gs
│           │       │
│           │       └── 系统运行时间 (秒)
│           └────────── 滤波状态 (1=开启, 0=关闭)
└────────────────────── 磁场值 (高斯, 3位小数, 无正号前缀；NAN 输出 ERR)
```

**扫描模式**（点扫: 每点一次; 线扫: 每个网格点）：
```
SCAN,X=10.000,Y=5.000,Z=2.000,B=125.300,BX=-12.300
     │        │       │       │
     │        │       │       └── 磁场值 (B 为 BZ 通道, BX 为切向通道)
     │        │       └────────── Z 坐标 (mm)
     │        └────────────────── Y 坐标 (mm)
     └─────────────────────────── X 坐标 (mm)
```

**扫描完成**：
```
SCAN,DONE
```

### 9.3 命令接收

三个通道并行接收命令：

- **Serial (USB CDC)**：逐字符缓冲，遇 `\n` 或 `\r` 触发解析（单行上限 512 字节，超长丢整行）
- **Serial0 (UART0, GPIO43/44)**：逐字符缓冲，遇 `\n` 或 `\r` 触发解析（同上）
- **WiFi TCP**：`wifiServer.update()` 内逐字符读取 socket，遇 `\n` 或 `\r` 把完整一行压入命令队列（队列上限 `CMD_QUEUE_SIZE`，单行缓冲 512 字节）
- 每个 `loop()` 迭代中，`wifiServer.readCommand()` 从命令队列取出一条（队列空返回空串，未收完的半条数据不返回）

命令统一由 `scanner.processCommand()` 解析——简单的字符串匹配（非完整 JSON 解析），以 `"cmd"` 字段路由到对应处理函数。

---

## 10. 显示子系统

### 10.1 两种显示模式

**普通模式** (`display.update()`):

```
┌──────────────────────────────┐
│ Runtime: 00:05:30            │  ← 运行时间
│──────────────────────────────│
│  125.30 Gs                   │  ← 大号磁场值 (2x字体; 正数前先打一个空格, NAN 显示 --)
│ BX -2.31 Gs                  │  ← BX 通道 (y34 小字一行)
│ Filter: ON(8)                │  ← 滤波器状态 + 当前窗口大小
│──────────────────────────────│
│ UART S:2ms                   │  ← 输出通道 + 采样门限常量 FILTER_SAMPLE_INTERVAL_MS
└──────────────────────────────┘
```

**扫描模式** (`display.updateScan()`):

```
┌──────────────────────────────┐
│ SCANNING 45%                 │  ← 进度百分比
│──────────────────────────────│
│ X=50.0 Y=25.0                │  ← 当前位置
│ BX -2.31 Gs                  │  ← BX 通道 (y24 小字一行)
│  125.30 Gs                   │  ← 大号实时磁场值
│                              │
│ ████████████░░░░░░░░░░░░░░░░ │  ← 进度条 (128 宽 × 10 高, y=54)
└──────────────────────────────┘
```

### 10.2 OLED 初始化失败处理

`display.begin()` 中如果 `oled->begin()` 失败，函数直接 `return`，后续 `update()` / `updateScan()` 检查 `_oled` 指针为空则跳过——**不会导致系统崩溃**。

---

## 11. 命令协议

### 11.1 命令一览

| 命令 | 参数 | 说明 |
|------|------|------|
| `home` | speed(可选) | 物理寻端归零（三轴同时）：X 负向 / Y 负向 / Z 正向搜索堵转端点，定义软件零点；speed 覆盖缺省搜索速度(20mm/s) |
| `stop` | — | 立即停止 X/Y 并释放使能；Z 仅停车、保持锁定（防重力下坠） |
| `move` | x, y, z, speed | 相对当前软件坐标的位移（mm），speed 可选；扫描进行中会被拒绝 |
| `scan_point` | x0,x1,y0,y1,z,res,resx,resy,speed,dir | 单向点扫（每行 0→终点采样，返回段不采样） |
| `scan_line` | x0,x1,y0,y1,z,res,resx,resy,speed,dir | 单向线扫（每行 0→终点采样，返回段不采样） |
| `config` | x, y 或 ymin/ymax, z | 运行时修改平台尺寸限位（`y` 为旧字段，等价 [0,y]；`ymin`/`ymax` 优先，上限 9999mm） |
| `wifi` | ssid, password | 运行时修改 WiFi 凭据；TCP 端口固定为 `WIFI_TCP_PORT`(8888)，不随命令改变 |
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
帧0:  MOVE_XY  → X/Y 并行移动到扫描原点 (x0, y0)
       ...
帧N:  MOVE_XY完成
       ├─ _absOffsetSteps* += getPosition(); setPosition(0) ×2 ← 记录平台绝对偏移，X/Y 软件坐标清零
       ├─ 设定速度：X/Y = 扫描速度，Z = 对刀速度（MOTOR_PROBE_SPEED_MMPS = 5mm/s）
       └─ Z 负向 searchTo 找样品（相电流判堵转）
帧N+1: Z_APPROACH → 接触样品(堵转)即停
帧M:  Z_APPROACH完成
       ├─ 命中 → Z 提升 `z` mm → Z_LIFT
       └─ 未命中 → ERROR（对刀失败）+ 松 X/Y、_homed=false、回 IDLE
帧M+1: Z_LIFT   → 提离到位 → setPosition(0) ← 扫描面定义为 Z=0
       │
帧M+2: MOVE_FAST  → 快轴 moveTo(0)（本行首点）
       ...
帧M+K: MOVE_FAST完成
       │
帧M+K+1: DWELL  → 驻留 200ms（每帧累加原始值，NAN 跳过）
       ...
       200ms到
       ├─ _emitData() → 输出 "SCAN,X=...,Y=...,Z=...,B=...,BX=..."（驻留期均值，双通道成对快照）
       ├─ targetFast += fastStepSize
       ├─ 未到行末? → MOVE_FAST（移动到下一个点）→ DWELL …
       └─ 到行末?
           ├─ 最后一行? → COMPLETE（发 "SCAN,DONE"，X/Y 松轴、Z 保持锁定）
           └─ 非最后行（以下同帧发起，并行推进）:
               ├─ 慢轴 moveTo(下一行)
               ├─ _startRowReturn() → FAST_RETURN：快轴 total→0（不采样；止点处短搜索收尾并重锚 0）
               ├─ FAST_RETURN 停稳 → STEP_SLOW：等慢轴与快轴都停稳
               ├─ SETTLE → 等待 150ms（机械振荡衰减）
               └─ MOVE_FAST → 新一行首点(0)
```

### 12.2 线扫完整时序

```
帧0:  MOVE_XY  → X/Y 移动到扫描原点 (x0, y0)
       ...
帧N:  MOVE_XY完成
       ├─ _absOffsetSteps* += getPosition(); setPosition(0) ×2
       └─ Z 负向 searchTo 对刀
帧N+1: Z_APPROACH 对刀(堵转) → Z_LIFT 提离 → setPosition(0) ← 扫描面定义为 Z=0
       │  （线扫在 Z_LIFT 分支直接进入 LINE_FAST 并 moveTo(totalFastSteps)）
帧M:   LINE_FAST → 快轴 0→total 连续移动
       ├─ 位置追赶采样：每越过一个网格点 _emitData() 一次（成对快照）
       ├─ 现场值过期保护：超过 FIELD_TIMEOUT_MS 未更新则暂停发射
       └─ 终点补点：停稳后若计数器停在端点，补发最后一个网格点
       ...
帧M':  LINE_FAST完成（快轴到达本行终点）
       ├─ 慢轴 moveTo(下一行) + _startRowReturn() → FAST_RETURN（返回段不采样）
       ├─ STEP_SLOW → 等两轴都停稳
       ├─ SETTLE → 等待 150ms
       └─ LINE_FAST → 下一行仍从 0 正向扫描
       ...
最后一行完成 → COMPLETE
       ├─ 缓冲有溢出 → 先发 "SCAN,OVERFLOW=n"
       └─ 再发 "SCAN,DONE"，X/Y 松轴、Z 保持锁定
```

### 12.3 home 命令的特殊逻辑

```
_cmdHome():
  1. 停止三轴、清空扫描状态，设三轴搜索速度（可选 speed 参数，缺省 MOTOR_HOME_SPEED_MMPS），
     进入 PHASE_HOME_ALL，三轴同时发起 searchTo
  2. X 负向 / Y 负向 / Z 正向同时搜索至堵转（三轴共用 UART 总线，按地址轮询，各轴独立判停）
  3. 三轴全部停稳后统一设坐标：X/Y/Z 均 setPosition(0)（Y 负止点即软件零点，无退回）
     → 空闲，打印 "HOME,DONE"；任一轴未命中 → ERROR + 回空闲
  ⚠ 三轴同时行动，水平移动不再等 Z 先抬顶——归零前须确认探针不会与样品水平干涉
  每段由 Stepper::searchTo() 驱动：相电流(0x27)超阈值即停；归零同时轮询 0x36，
  判定窗口内编码器无位移也判命中（串口打印「命中(编码器无位移)」），
  防止某些止点相电流升不到阈值时电机触底后继续走
  归零阶段并入 ScanPhase 枚举（isScanning() 为真），由主循环持续驱动 update()
```

---

## 13. 数据时序图

```
时间轴 →

传感器:    |──≈4.8ms──|──≈4.8ms──|──≈4.8ms──|──≈4.8ms──|
           S1          S2          S3          S4
           ↑ 门限 FILTER_SAMPLE_INTERVAL_MS=2ms 只是下限：每轮双通道各做一次单次转换(各 ≈2.1ms)，
             实际一轮 ≈4.8ms → 每通道 ≈200Hz

滤波器:    sum-=old, window[i]=S, sum+=S, avg=sum/count  (每个样本执行一次)

普通模式:
  发送:    |───────────100ms───────────|───────────100ms───────────|
           发送(B,F,W,T,BX)             发送(B,F,W,T,BX)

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

电机:     每帧 update（最大可行速率轮询，每次最多一次 UART 事务）
           └─ 状态轮询 0x3A(30ms，到位/堵转) ↹ 位置轮询 0x32(6ms，输入脉冲数) 按超期比例交替
```

---

## 14. 异常处理与边界条件

### 14.1 传感器异常

| 场景 | 处理方式 |
|------|---------|
| ADS1115 初始化失败 | 打印 ERROR 并继续启动；主循环每 1s 做 I2C 健康探测，`begin()` 内部 5s 重连节流；采样读取失败路径另有 30s 一次重新 `begin()` |
| ADC 读取时未初始化 | `readRawDifferentialVoltage()` 返回 `NAN`（不返回 0），数据行输出 `ERR` |
| 单次转换超时 | 10ms 截止；超时置 `_initialized = false` 并返回 `NAN`，由主循环重新探测/重连 |
| 读数饱和（\|raw\| ≥ 32700） | 返回 `NAN`（告警按 `ADC_SAT_WARN_INTERVAL_MS` 节流），数据行输出 `ERR` |

### 14.2 电机异常

| 场景 | 处理方式 |
|------|---------|
| 电机无应答（离线） | `begin()` 打印 ERROR 并标记离线；`moveTo` 直接视为到达（跳过），告警按 2s 节流；主循环每 5s（`MOTOR_RECHECK_MS`）轮转重探测一个轴 |
| 堵转 / 堵转保护（0x3A bit2/bit3） | `0x0E 52` 解除保护并自动重发一次（`MOTOR_MAX_RETRY`），再失败则停止并报警 |
| 到位误差超差 | >80 脉冲（0.1mm）打印报警，不阻塞；位置以 0x32 实测为准 |
| 运动超时 | 预估时长 ×2 + 2s 仍未到位 → 急停 + 位置重同步 + 报警（ERROR 带目标/当前 0x32、0x3A 状态、是否搜索段） |
| 运动无位移（普通 moveTo） | 0x32 在 `MOTOR_MOVE_STALL_MS`(1000ms) 内变化 < 8 脉冲：已在目标 0.1mm 容差内 → 按到位收尾；否则重发位置命令（最多 `MOTOR_MOVE_KICK_MAX`=2 次，模式 0x02 从当场位置重算，不叠加距离）；仍不动 → 停车报 `ERROR: … 轴运动无位移` |
| 位置命令无应答（0xFF） | 按“已下发”处理并打印 WARNING（2s 节流）；随后由上面的无位移兜底重发/收尾，不再静默空等 2×预估+2s |
| 目标位置 = 当前位置 | `moveTo()` 直接返回，不动作 |
| 超平台边界 | `move` 命令钳位：X [0,平台X]、Y [Y下限,Y上限]、Z [-平台Z,0] |
| 未使能时调用 moveTo | 按已到位返回（`NOT_ENABLED`），告警按 2s 节流 |

### 14.3 扫描异常

| 场景 | 处理方式 |
|------|---------|
| 扫描中收到新命令 | `scan_point` / `scan_line` 被拒并回 `ERROR: 扫描进行中,忽略新的扫描命令`；`move` 被忽略并回 ERROR；`home` 会先停车再进入归零；`stop` 中止扫描 |
| 扫描范围为零 (x0==x1) | 快轴总步数归零后取一个网格步长，每行 2 个点（0 与 1 步），行数仍由慢轴分辨率决定，不是单点 |
| stop 命令 | 立即停止所有电机 + 释放 X/Y 使能（Z 保持锁定）+ 状态归零（含中止归零/对刀） |
| 扫描中轴离线 / 有故障 | `update()` 消费故障并 `_abortScan()`，经环形缓冲上报 ERROR，避免带着假坐标跑完 |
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
| `I2C_ADC_SDA` | GPIO9 | 硬件(ADC I2C1 SDA) |
| `I2C_ADC_SCL` | GPIO10 | 硬件(ADC I2C1 SCL) |
| `I2C_OLED_SDA` | GPIO14 | 硬件(OLED I2C0 SDA) |
| `I2C_OLED_SCL` | GPIO13 | 硬件(OLED I2C0 SCL) |
| `BTN_NOISE_TOGGLE` | GPIO4 | 硬件(降噪切换按钮, INPUT_PULLUP) |
| `SCREEN_WIDTH` | 128 | 显示(OLED 宽) |
| `SCREEN_HEIGHT` | 64 | 显示(OLED 高) |
| `OLED_ADDR` | 0x3C | 显示(SSD1306 地址) |
| `FILTER_WINDOW_SIZE` | 8 | 滤波（普通模式窗口） |
| `FILTER_WINDOW_SIZE_DEFECT` | 3 | 滤波（暗伤模式窗口） |
| `FILTER_WINDOW_MAX` | 8 | 滤波（窗口数组上限） |
| `FILTER_SAMPLE_INTERVAL_MS` | 2 | 采样门限 (ms，实际一轮 ≈4.8ms) |
| `TMR_SENSITIVITY_B` | 10.89 | 传感器(BZ 通道, mV/Gs) |
| `TMR_SENSITIVITY_BX` | 10.89 | 传感器(BX 通道, mV/Gs) |
| `ADC_USED_ADDR` | 0x48 | 传感器(双通道) |
| `SENSOR_CH_B` | 0 | 传感器(逻辑角色 ID:BZ，非 AIN 编号) |
| `SENSOR_CH_BX` | 1 | 传感器(逻辑角色 ID:BX，非 AIN 编号) |
| `ADC_MAX_RAW` | 32767 | 传感器(16 位有符号 ADC 正满量程，代码内未引用) |
| `ADC_GAIN` | GAIN_TWO (±2.048V) | 传感器 |
| `ADC_FSR_VOLTAGE` | 2.048f | 传感器(满量程电压，编译期与 GAIN 校验) |
| `ADC_SAT_WARN_INTERVAL_MS` | 2000 | 传感器(饱和告警节流) |
| `MOTOR_PULSES_PER_REV` | 3200 | 电机(16 细分 = 3200 脉冲/圈) |
| `MOTOR_PULSES_PER_MM` | 800.0 | 电机 |
| `MOTOR_UART_TX` | GPIO11 | 电机(总线 TX) |
| `MOTOR_UART_RX` | GPIO12 | 电机(总线 RX) |
| `MOTOR_UART_BAUD` | 115200 | 电机 |
| `MOTOR_ADDR_X` | 0x01 | 电机(从机地址 X) |
| `MOTOR_ADDR_Y` | 0x02 | 电机(从机地址 Y) |
| `MOTOR_ADDR_Z` | 0x03 | 电机(从机地址 Z) |
| `MOTOR_X_INVERTED` | true | 电机(坐标映射取反) |
| `MOTOR_Y_INVERTED` | true | 电机(坐标映射取反) |
| `MOTOR_Z_INVERTED` | true | 电机(坐标映射取反) |
| `MOTOR_DEFAULT_SPEED_MMPS` | 10.0 | 电机 |
| `MOTOR_MIN_SPEED_MMPS` | 0.5 | 电机 |
| `MOTOR_MAX_SPEED_MMPS` | 100.0 | 电机 |
| `MOTOR_HOME_SPEED_MMPS` | 20.0 | 电机(归零搜索) |
| `MOTOR_PROBE_SPEED_MMPS` | 5.0 | 电机(Z 对刀) |
| `MOTOR_ACCEL_LEVEL` | 200 | 电机 |
| `MOTOR_POS_POLL_MS` | 6 | 电机 |
| `MOTOR_STATUS_POLL_MS` | 30 | 电机 |
| `MOTOR_UART_RX_TIMEOUT_MS` | 100 | 电机 |
| `MOTOR_POS_TOL_PULSES` | 80 | 电机 |
| `MOTOR_MAX_RETRY` | 1 | 电机 |
| `MOTOR_MOVE_STALL_MS` | 1000 | 电机(普通 moveTo 无位移判定窗口) |
| `MOTOR_MOVE_STALL_PULSES` | 8 | 电机(窗口内位移小于该值判无位移) |
| `MOTOR_MOVE_KICK_MAX` | 2 | 电机(无位移后重发位置命令次数上限) |
| `MOTOR_STALL_CURRENT_MA` | 800 | 电机(归零与行末返回堵转阈值) |
| `MOTOR_PROBE_STALL_CURRENT_MA` | 80 | 电机(对刀堵转阈值) |
| `MOTOR_SEARCH_CURRENT_POLL_MS` | 20 | 电机(搜索中相电流轮询间隔) |
| `MOTOR_SEARCH_STALL_SAMPLES` | 3 | 电机(连续超阈值次数才判堵转) |
| `MOTOR_SEARCH_IGNORE_MS` | 400 | 电机(搜索起步忽略窗口) |
| `MOTOR_SEARCH_CURRENT_ERR_MAX` | 5 | 电机(0x27 连续读失败上限) |
| `MOTOR_SEARCH_ENCODER_POLL_MS` | 50 | 电机(搜索中 0x36 轮询间隔) |
| `MOTOR_SEARCH_ENCODER_FREEZE_MS` | 100 | 电机(编码器无位移判定窗口) |
| `MOTOR_SEARCH_ENCODER_FREEZE_DELTA` | 15 | 电机(窗口内计数变化阈值) |
| `MOTOR_SEARCH_ENCODER_ERR_MAX` | 3 | 电机(0x36 连续读失败上限 → 关兜底) |
| `MOTOR_HOME_MARGIN_MM` | 20.0 | 电机(归零搜索余量) |
| `MOTOR_RETURN_MARGIN_MM` | 2.0 | 扫描(行末越过零点余量) |
| `MOTOR_RETURN_ANCHOR_TOL_MM` | 2.0 | 扫描(终端零点重锚容差) |
| `MOTOR_SETTLE_MS` | 150 | 电机 |
| `MOTOR_BOOT_DELAY_MS` | 2000 | 电机(上电就绪等待) |
| `MOTOR_RECHECK_MS` | 5000 | 电机(离线轴重探测) |
| `MOTOR_MOVE_MODE` | 0x02 | 电机(相对当前实时位置) |
| `MOTOR_ACK_WINDOW_MS` | 150 | 电机(应答观察窗口) |
| `MOTOR_FRAME_GAP_MS` | 20 | 电机(变长应答判帧) |
| `MOTOR_BUS_DIAG` | 1 | 电机(开机打印总线自检) |
| `MOTOR_POS_DIAG` | 0 | 电机(每次到位打印 0x32/0x36，标定用) |
| `MOTOR_SELFTEST` | 0 | 电机(开机逐寄存器自检，排查用) |
| `MOTOR_BUS_LOOPBACK_TEST` | 0 | 电机(UART1 片内回环自检，默认关) |
| `SCAN_PLATFORM_X_MM` | 150.0 | 扫描 |
| `SCAN_PLATFORM_Y_MIN_MM` | 0.0 | 扫描 |
| `SCAN_PLATFORM_Y_MAX_MM` | 130.0 | 扫描 |
| `SCAN_PLATFORM_Z_MM` | 100.0 | 扫描 |
| `SCAN_DEFAULT_RESOLUTION_MM` | 1.0 | 扫描 |
| `SCAN_MAX_RESOLUTION_MM` | 10.0 | 扫描 |
| `MOTOR_POS_SANE_PULSES` | 240000 | 电机(0x32 读数合理性上限，= 平台X×800×2) |
| `WIFI_TCP_PORT` | 8888 | 通信(WiFi TCP) |
| `OUTPUT_BUFFER_SIZE` | 256 | 扫描(环形输出缓冲条数) |
| `DISPLAY_REFRESH_MS` | 200 | 系统 |
| `DISPLAY_REFRESH_SCAN_MS` | 500 | 系统(扫描期显示刷新) |
| `DATA_SEND_INTERVAL_MS` | 100 | 系统 |
| `SERIAL0_SCAN_DATA` | 1 | 系统(UART0 是否发扫描数据) |
| `SERIAL0_TX_BUFFER_SIZE` | 2048 | 系统(UART0 TX 环形缓冲字节) |
| `MAX_TX_PER_LOOP` | 8 | 系统 |

---

## 附录 B：文件依赖关系

```
main.cpp                 → <Arduino.h>, config.h, sensor.h, filter.h, display.h, button.h, stepper.h, scanner.h, wifi_server.h
├── config.h             (所有硬件宏定义) → <Arduino.h>, <Wire.h>, config_secrets.h(必需：#if __has_include 找不到即 #error)
├── config_secrets.h     (WiFi 凭据，已 .gitignore；模板为 config_secrets.h.example) → 无
├── sensor.h/cpp         → config.h, Adafruit_ADS1X15, Wire (私建 TwoWire(1) 走 I2C1)
├── filter.h/cpp         → config.h
├── display.h/cpp        → config.h, Adafruit_SSD1306(含 Adafruit_GFX), Wire (I2C0)
├── button.h/cpp         → config.h
├── stepper.h/cpp        → config.h, HardwareSerial (ZDT_XS UART1 总线),
│                          driver/uart.h (仅 MOTOR_BUS_LOOPBACK_TEST 回环自检用到)
├── scanner.h/cpp        → config.h, stepper.h, filter.h(仅 .cpp，defect 命令用 filter/filterBx 改窗口)
└── wifi_server.h/cpp    → config.h, <Arduino.h>, WiFi.h (WiFi / WiFiServer / WiFiClient)
```

编译入口：`main.cpp` → `setup()` → `loop()`。全局单例分散定义在各自 `.cpp`（`sensor`, `filter`/`filterBx`, `display`, `noiseButton`, `wifiServer`），电机与扫描器在 `main.cpp` 内以 `static` 定义（`motorX/Y/Z`, `scanner`）。除 OLED / ADC(I2C1 的 `TwoWire`) / WiFi 服务端对象在 `begin()` 中 `new` 分配外（`display.cpp:9`、`sensor.cpp:19,22`、`wifi_server.cpp:18`）无动态内存管理。
