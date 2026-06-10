# CUPEC 2026 — 基于TMR线性传感器的高精度磁场测量系统

## 项目简介

本项目为第十二届全国大学生物理实验竞赛（创新）参赛作品，基于ESP32-S3-WROOM-1-N16R8 主控模组、TMR265x隧道磁阻传感器与ADS1115高精度ADC，实现高精度磁场测量。系统支持WiFi (TCP) 与双串口 (USB CDC + UART0) 多通道数据输出，配备OLED实时显示和滑动窗口降噪滤波，并支持三轴步进电机自动扫描平台。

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

上电后自动进入，无需任何操作。

- **串口输出**：波特率 `115200`，数据格式 `B=±X.XXXGs F=1 T=XXXs`，通过 USB CDC + UART0 COM 口双通道同步输出
- **WiFi 输出**：ESP32 作为 STA 连入局域网路由器，开启 TCP 端口 8888，上位机通过局域网 IP 连接后接收实时数据
- **降噪切换**：按下 PCB 上 SW1 按钮即可打开/关闭滑动窗口均值滤波，OLED 屏上会实时显示开关状态
- **OLED 显示**：实时显示系统运行时间（时:分:秒）、当前磁场值（高斯 Gs）、降噪状态、采样间隔

### 扫描控制模式

通过串口（115200 baud）或 WiFi TCP 发送 JSON 命令控制扫描平台。

**数据输出格式**：扫描期间每条数据格式为 `SCAN,X=10.0,Y=5.0,Z=2.0,B=125.300`，扫描完成后输出 `SCAN,DONE`。

**OLED 显示**：扫描期间切换为进度百分比 + 当前位置（X, Y）+ 实时磁场值 + 进度条。

#### 命令参考

| 命令 | 说明 | 示例 |
|------|------|------|
| `{"cmd":"move","x":5,"speed":500}` | **相对位移**：从当前位置移动 | x/y/z 任意组合，speed 可选 |
| `{"cmd":"home"}` | 回零 | 所有轴物理移动到软件零点(0,0,0)，到位后停止 |
| `{"cmd":"stop"}` | 停止 | 立即停止所有电机，**释放电机** |
| `{"cmd":"scan_point","x":50,"y":50,"z":10,"res":1,"speed":500}` | S形点扫 | x/y/z=扫描范围(mm), res=分辨率(mm), speed=频率(Hz) |
| `{"cmd":"scan_line","x":100,"y":100,"z":10,"res":1,"speed":500}` | S形线扫 | 同上（X轴连续移动，基于位置的网格采样） |
| `{"cmd":"config","x":100,"y":100,"z":186}` | 配置软件限位 | 设置平台各轴行程(mm) |

> `move` 命令为**相对位移**。`x=5` 表示从当前位置前进 5mm；`x=-5` 表示后退 5mm。超出平台边界自动钳位。

#### 典型操作流程

```json
# 1. 归零
{"cmd":"home"}

# 2. 测试电机（低速前进 5mm，再后退 5mm）
{"cmd":"move","x":5,"speed":50}
{"cmd":"move","x":-5,"speed":50}

# 3. 小范围点扫测试（20×20mm, 2mm分辨率）
{"cmd":"scan_point","x":20,"y":20,"z":0,"res":2,"speed":500}

# 4. 全平台线扫
{"cmd":"scan_line","x":100,"y":100,"z":10,"res":1,"speed":500}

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
│   ├── stepper.h/cpp     # 步进电机 LEDC PWM 驱动（S-Curve 加减速）
│   ├── scanner.h/cpp     # 扫描控制器 — JSON 解析 + S形状态機 + 输出缓冲
│   └── wifi_server.h/cpp # WiFi STA + TCP Server（端口 8888）
├── host_app/             # 上位机应用（Python/PyQt6）
│   ├── main.py           # 应用入口
│   ├── app/
│   │   ├── main_window.py              # 主窗口
│   │   ├── communication/              # 通信层（串口 + WiFi）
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
- **ADS1115 增益**：4倍（GAIN_FOUR），满量程 ±1.024V
- **差分输入**：VOUT3 - VREF3（零磁场时差分电压接近零）
- **双串口输出**：USB CDC（`Serial`）+ UART0 COM 口（`Serial0`, GPIO43/44）
- **WiFi 输出**：ESP32 STA 模式连接路由器，TCP Server 端口 8888

## 电机速度曲线

每个电机运行采用 **S-Curve（Hermite 平滑插值）** 速度曲线，消除加减速起止时的加速度突变：

1. **S-Curve 加速阶段** (`MOTOR_ACCEL_RAMP_MS=600ms`)：从起始频率 200Hz 以 S 形曲线加速至目标频率，smoothstep 保证起止端加速度为零
2. **匀速阶段**：以目标频率恒速运行
3. **S-Curve 减速阶段** (`MOTOR_DECEL_ZONE_MM=3mm`)：距目标位置 3mm 时开始以 S 形曲线减速，到达时速降至 200Hz 停止
4. **方向切换缓冲**：端点反转时先 S-Curve 降速 → 停止 → 等待机械振荡衰减(`MOTOR_DIR_SWITCH_DELAY_US=2000us`) → S-Curve 加速至目标速度，避免换向机械顿挫

对于 X 轴（平台边界 100mm），当移动接近边界时，电机会在最后 3mm 自动减速，确保在边界处平稳停止。相关参数可在 `config.h` 中调整：

```cpp
#define MOTOR_DECEL_ZONE_MM       3.0f   // 减速区长度(mm)
#define MOTOR_ACCEL_START_HZ      200    // 启停最低频率
#define MOTOR_ACCEL_RAMP_MS       600    // 加速斜坡时间(ms)，高速下自动延长
#define MOTOR_DECEL_RAMP_MS       150    // 减速斜坡时间(ms)
#define MOTOR_DIR_SWITCH_DELAY_US 2000   // 方向切换缓冲延时(us)
```
- **速度算法**：`smoothstep(t) = 3t² - 2t³`，一阶导在 t=0 和 t=1 处为零，确保加速度平缓过渡
- **电机驱动**：EN 高电平使能（LOW=休眠），STEP LEDC PWM（上升沿=1步=1.8°），DIR 控制方向
- **限位方式**：纯软件限位（通过平台尺寸和步数计算边界）
- **LEDC 8-bit 校准**：补偿硬件频率取整误差，20ms 节流避免脉冲毛刺
- **扫描输出缓冲**：环形缓冲区（64条）解耦采集与发送，消除串口阻塞对采样的影响
- **线扫描追赶采样**：基于位置的网格采样，确保每个分辨率格点都有数据点，热力图完整连续

---

## 可调参数（config.h）

### 步进电机参数

| 宏 | 默认值 | 说明 |
|----|--------|------|
| `MOTOR_STEPS_PER_MM_X` | 52.88 | X 轴每毫米步数（500Hz 实测校准: 50→49.8mm, 52.67×50/49.8） |
| `MOTOR_STEPS_PER_MM_Y` | 501.6 | Y 轴每毫米步数 |
| `MOTOR_STEPS_PER_MM_Z` | 52.88 | Z 轴每毫米步数 |
| `MOTOR_DEFAULT_FREQ_HZ` | 1000 | 默认步进频率 |
| `MOTOR_MIN_FREQ_HZ` | 10 | 最低频率 |
| `MOTOR_MAX_FREQ_HZ` | 20000 | 最高频率 |
| `MOTOR_ACCEL_START_HZ` | 200 | 加速度起始频率 |
| `MOTOR_ACCEL_RAMP_MS` | 600 | S-Curve 加速斜坡时间（ms） |
| `MOTOR_DECEL_RAMP_MS` | 150 | S-Curve 减速斜坡时间（ms） |
| `MOTOR_DIR_SWITCH_DELAY_US` | 2000 | 方向切换机械振荡衰减等待（us） |
| `MOTOR_DECEL_ZONE_MM` | 3.0 | 减速区长度（mm） |
| `MOTOR_RETURN_FREQ_HZ` | 5000 | X 轴点扫描返回速度 |

### 扫描平台参数

| 宏 | 默认值 | 说明 |
|----|--------|------|
| `SCAN_PLATFORM_X_MM` | 100.0 | X 轴平台行程（mm） |
| `SCAN_PLATFORM_Y_MM` | 100.0 | Y 轴平台行程（mm） |
| `SCAN_PLATFORM_Z_MM` | 186.0 | Z 轴平台行程（mm） |
| `SCAN_DEFAULT_RESOLUTION_MM` | 1.0 | 默认扫描分辨率（mm） |

### 传感器/滤波参数

| 宏 | 值 | 说明 |
|----|-----|------|
| `TMR_SENSITIVITY` | 3.3 | 传感器灵敏度（mV/Gs），**需根据芯片实际编程值校准** |
| `ADC_GAIN` | GAIN_FOUR | ADS1115 增益（满量程 ±1.024V） |
| `FILTER_WINDOW_SIZE` | 8 | 滑动窗口样本数 |
| `FILTER_SAMPLE_INTERVAL_MS` | 10 | 传感器采样间隔（ms） |
| `DATA_SEND_INTERVAL_MS` | 100 | 普通模式数据发送间隔（ms） |

### WiFi 参数

| 宏 | 默认值 | 说明 |
|----|--------|------|
| `WIFI_STA_SSID` | your_router_ssid | **需修改**：路由器 SSID |
| `WIFI_STA_PASSWORD` | your_router_password | **需修改**：路由器密码 |
| `WIFI_TCP_PORT` | 8888 | TCP Server 监听端口 |
| `OUTPUT_BUFFER_SIZE` | 64 | 扫描数据环形缓冲区容量 |

---

## 上位机

上位机 `CUPEC_Controller.exe` 基于 Python/PyQt6 开发，提供图形化控制界面。

### 功能面板

| 面板 | 功能 |
|------|------|
| **设备连接** | 串口（自动扫描 COM 口）或 WiFi（输入 ESP32 局域网 IP:8888） |
| **电机控制** | 三轴独立点动（相对位移）、归零、停止、方向切换降速 |
| **扫描控制** | 点扫描/线扫描、范围/分辨率/速度设置、启动/终止 |
| **热力图** | 实时 2D 磁场分布热力图（pyqtgraph） |
| **分析面板** | 统计指标（min/max/mean/std/峰峰值/中位数）、截面曲线、实时趋势 |
| **数据导出** | CSV 格式导出（X/Y/Z/B 四列） |

### 运行与打包

```bash
# 开发模式运行
pip install -r host_app/requirements.txt
python host_app/main.py

# 打包为 exe
cd host_app
python build_exe.py
# 输出: host_app/dist/CUPEC_Controller.exe
```

---

## 校准指南

校准的目标是让软件中配置的参数与实际机械平台匹配。**校准顺序很重要**，请严格按照以下步骤操作。

### Step 1: STEPS_PER_MM 校准（必做）

公式：`STEPS_PER_MM = (电机步数/圈 × 细分) ÷ 导程(mm)`

1.8°电机 + 4细分 + 6mm导程 → 理论值 133.33 steps/mm

但实际受细分精度影响，建议低速实测：

1. 归零后发命令 `{"cmd":"move","x":50,"speed":500}`
2. 用直尺测量实际移动距离 D
3. 新值 = 当前值 × (50 / D)
4. 重复验证 2-3 次直到误差 <0.5%

### Step 2: 最高可靠频率

1. 从 500Hz 开始测试 `{"cmd":"move","x":50,"speed":500}`
2. 逐次增加 speed，听声音观察是否丢步
3. 安全最高频率 = 丢步临界频率 × 0.7
4. 更新 `MOTOR_MAX_FREQ_HZ`

### Step 3: 平台尺寸

1. 归零后手动将平台移到机械零点
2. 低速移动到机械终点，记录最大行程
3. 各轴重复，填入 `SCAN_PLATFORM_X/Y/Z_MM`
4. 验证：`{"cmd":"move","x":999,"speed":500}` 应在边界停止

### Step 4: 传感器灵敏度

1. 将传感器置于已知磁场中（标准永磁体或参考高斯计）
2. 记录读数 B_read，记录真实值 B_real
3. 新值 = TMR_SENSITIVITY × (B_read / B_real)

---

## 性能参数

| 指标 | 数值 |
|------|------|
| ADC 分辨率 | 16位（ADS1115） |
| 传感器量程 | ±500 Gs (TMR2652D) / ±1000 Gs (TMR2651D) |
| 采样间隔 | 10ms（100 SPS等效） |
| 滤波算法 | 滑动窗口均值滤波（8样本，O(1) 时间复杂度） |
| LEDC PWM 分辨率 | 8-bit |
| 电机频率范围 | 10 Hz ~ 20 kHz |
| 加速度斜坡 | S-Curve (Hermite)，600ms 动态延长 |
| 数据输出 | WiFi TCP + 双串口三通道同步 |
| 扫描采样方式 | 点扫（驻留 200ms）+ 线扫（基于位置追赶采样） |

---

## 故障排查

| 现象 | 可能原因 | 解决 |
|------|---------|------|
| 上电电机抖动不转 | 加速度不足 | 降低 `MOTOR_ACCEL_START_HZ` 或加大 `MOTOR_ACCEL_RAMP_MS` |
| move 命令第一次有效，第二次无效 | 相对位移 `x=0` 不会动 | 确保 `x` 不为 0 |
| 电机方向相反 | DIR 接线反了 | 交换电机 A+/A- 或 B+/B- 两根线 |
| 串口无输出 | 波特率不对或 USB 枚举未完成 | 上电后等 2 秒再打开串口监视器，波特率 115200 |
| WiFi 连接失败 | SSID/密码不对或信号弱 | 设备仍可通过串口工作。检查 `config.h` 中 WiFi 配置 |
| 热力图数据不连续（零散的点） | 线扫描串口阻塞导致跳过网格位置 | 已修复：基于位置的追赶采样 + 环形输出缓冲区 |
| ADS1115 检测失败，系统挂起 | I2C 接线松动 | 检查 GPIO9(SDA)/GPIO10(SCL) 连接 |
