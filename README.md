# CUPEC 2026 — 双电机磁场测量与螺旋扫描平台

## 项目简介

第十二届全国大学生物理实验竞赛（创新）参赛作品。基于 ESP32-S3-WROOM-1-N16R8 主控模组、3 路并排 TMR265x 隧道磁阻传感器与双 ADS1115 高精度 ADC，实现三通道高精度磁场测量。系统配备丝杆前后移动平台与旋转电机，支持 WiFi (TCP) 与 UART0 串口（通过 CP2102 USB-UART 桥接）数据输出，配备 OLED 实时显示和滑动窗口降噪滤波，螺旋自动扫描功能可生成二维磁场分布。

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
cd CUPEC_2026
```

使用 VS Code 打开项目文件夹，PlatformIO 扩展会自动安装依赖库。

## 运行方法

1. 首次使用请复制 `src/config_secrets.h.example` → `src/config_secrets.h` 并填入 WiFi 凭据
2. 将主控板通过 USB 连接至电脑
3. 在 PlatformIO 工具栏中选择对应串口
4. 点击 **Upload and Monitor** 即可编译烧录并打开串口监视器
5. 串口监视器会打印 ESP32 获取到的局域网 IP 地址

> 如果不需要 WiFi 功能或连接失败，设备仍可通过串口正常工作。

---

## 使用说明

### 普通测量模式（默认）

上电后自动进入。

- **串口输出**：波特率 `115200`，格式 `B1=±X.XXX B2=±X.XXX B3=±X.XXX F=1 T=XXXs L=XX.Xmm R=XX.Xdeg`，UART0 通过板载 CP2102 USB-UART 输出，每 100ms 一条
- **WiFi 输出**：ESP32 STA 连接路由器，TCP Server 端口 8888
- **降噪切换**：按下 PCB 上 SW1 按钮打开/关闭 3 通道 8 样本滑动窗口均值滤波
- **OLED 显示**：运行时间、丝杆位置 (mm)、旋转角度 (deg)、3 通道磁场值 (B1/B2/B3, Gs)、滤波状态

### 螺旋扫描模式

通过串口（115200 baud）或 WiFi TCP 发送 JSON 命令控制扫描平台。

#### 命令参考

| 命令 | 说明 | 示例 |
|------|------|------|
| `{"cmd":"home"}` | **归零**：丝杆和旋转电机回到软件零点 | — |
| `{"cmd":"stop"}` | **停止**：立即停止所有电机并释放（也接受 `cancel`） | — |
| `{"cmd":"move","x":5,"speed":500}` | **丝杆相对位移**：`x`=mm, `speed` 可选 (Hz) | 前进 5mm |
| `{"cmd":"move","x":-5}` | 负值表示反向移动 | 后退 5mm |
| `{"cmd":"move_to","x":100,"speed":500}` | **丝杆绝对定位**：`x`=目标 mm | 定位到 100mm |
| `{"cmd":"rotate","angle":90,"speed":300}` | **旋转相对角度**：`angle`=deg, `speed` 可选 (Hz) | 旋转 90° |
| `{"cmd":"rotate_to","angle":180,"speed":500}` | **旋转绝对角度**：`angle`=deg | 转到 180° |
| `{"cmd":"scan","step":10,"speed":400}` | **螺旋扫描**：从当前丝杆位置开始 | 每 10mm 步进 |
| `{"cmd":"scan_home","step":5,"speed":300}` | **螺旋扫描+归零**：先归零双电机再开始 | 每 5mm 步进 |
| `{"cmd":"config","x":180}` | **配置丝杆最大行程** | — |
| `{"cmd":"wifi","ssid":"...","password":"..."}` | **动态修改 WiFi 凭据** | — |
| `{"cmd":"filter","val":"1"}` | **开关滤波**：`"1"`=开, `"0"`=关 | — |

**螺旋扫描流程**：丝杆前进指定步距 → 旋转电机转一圈 (360°) → 每 10° 发射一行采样数据 → 丝杆再前进 → 重复至平台限位 (180mm) 自动停止。

**扫描数据格式**：每行 `angle,B1,B2,B3,screw_mm`（如 `10.0,0.523,0.340,0.055,20.0`），完成后输出 `SCAN,DONE`。

#### 典型操作流程

```json
// 1. 归零
{"cmd":"home"}

// 2. 丝杆定位到 20mm
{"cmd":"move_to","x":20,"speed":500}

// 3. 旋转 90°
{"cmd":"rotate","angle":90,"speed":300}

// 4. 螺旋扫描：每 10mm 步进，400Hz 旋转速度
{"cmd":"scan","step":10,"speed":400}

// 5. 开关滤波
{"cmd":"filter","val":"0"}

// 6. 随时停止
{"cmd":"stop"}
```

---

## 项目结构

```
CUPEC_2026/
├── platformio.ini            # PlatformIO 项目配置（含库依赖）
├── src/
│   ├── config.h              # 硬件引脚定义与全部可调参数
│   ├── main.cpp              # 主程序入口 — 调度核心（3通道传感器+双电机）
│   ├── sensor.h/cpp          # 双 ADS1115 + 3 路 TMR265x 传感器采集
│   ├── filter.h/cpp          # 滑动窗口均值滤波（O(1)）
│   ├── display.h/cpp         # OLED 128×64 显示驱动（3通道+位置+角度）
│   ├── button.h/cpp          # 物理按钮消抖处理
│   ├── stepper.h/cpp         # 步进电机 LEDC PWM 驱动（S-Curve 加减速）
│   ├── scanner.h/cpp         # 螺旋扫描控制器 — JSON 命令路由 + 状态机 + 环形输出缓冲
│   └── wifi_server.h/cpp     # WiFi STA + TCP Server（端口 8888）
├── host_app/                 # 上位机应用（Python/PyQt6）
│   ├── main.py               # 应用入口
│   ├── app/
│   │   ├── main_window.py              # 主窗口 — 4 Tab 布局
│   │   ├── communication/              # 通信层（串口 + WiFi TCP）
│   │   ├── panels/                     # 面板（控制 / 波形 / 热力图 / 分析 / 极坐标）
│   │   ├── models/data_store.py        # 数据存储与热力图网格生成
│   │   └── utils/protocol.py           # 协议定义与命令构建
│   └── dist/                 # 可执行文件发布
├── docs/                     # 项目文档
│   ├── 项目工作流程.md        # 详细工作流程说明
│   ├── workflow-logic.md     # 代码逻辑详解
│   ├── config参数详解.md      # config.h 参数参考
│   └── 代码优化建议.md        # 代码审查优化建议
└── Means/                    # 硬件参考（数据手册、PCB 网表等）
```

## 硬件架构

| 功能 | 芯片/器件 | 连接引脚 |
|------|----------|---------|
| 主控 | ESP32-S3-WROOM-1-N16R8 | — |
| ADC 1 (U1) | ADS1115 | I2C1: GPIO9(SDA) / GPIO10(SCL), 地址 0x49 |
| ADC 2 (U2) | ADS1115 | I2C1: GPIO9(SDA) / GPIO10(SCL), 地址 0x48 |
| 传感器 1 | TMR265x (SEN1) | ADC2 (0x48) 差分通道 AIN0 - AIN1 |
| 传感器 2 | TMR265x (SEN2) | ADC2 (0x48) 差分通道 AIN2 - AIN3 |
| 传感器 3 | TMR265x (SEN3) | ADC1 (0x49) 差分通道 AIN0 - AIN1 |
| 显示 | OLED 128×64 (SSD1306) | I2C0: GPIO14(SDA) / GPIO13(SCL) |
| 按钮 | SW1 (降噪切换) | GPIO4, 内部上拉, 按下→GND |
| 丝杆电机 | 步进电机 (D36A CH1) | EN=GPIO8, STEP=GPIO11(LEDC_CH0), DIR=GPIO12 |
| 旋转电机 | 步进电机 (D36A CH2) | EN=GPIO15, STEP=GPIO16(LEDC_CH1), DIR=GPIO17 |

- **三传感器分布**：3 个 TMR 传感器并排安装于丝杆平台上，用于多点磁场分布验证
- **双 I2C 总线**：ADC (I2C1) 和 OLED (I2C0) 独立总线，避免相互阻塞；双 ADS1115 共用 I2C1
- **ADS1115 增益**：GAIN_FOUR (±1.024V)，差分输入
- **传感器灵敏度**：`TMR_SENSITIVITY = 10.89 mV/Gs`（3.3 mV/V/Gs × 3.3V）
- **电机驱动器**：[WHEELTEC] D36A 双路步进电机驱动模块，细分设置 4 步微（每圈 800 步）
- **数据输出**：UART0 COM 口 (GPIO43/44, 板载 CP2102 桥接) + WiFi TCP
- **扫描输出缓冲**：64 条环形缓冲区，解耦采样与发送，溢出自动告警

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

**速度补偿**：>1000Hz 时 stepper 追加补偿步数（≤2500: +5.0%, >2500: +4.3%），抵消高频 LEDC 毛刺导致的丢步。≤1000Hz 不补偿。

---

## 可调参数（config.h）

### 步进电机参数

| 宏 | 默认值 | 说明 |
|----|--------|------|
| `MOTOR_STEPS_PER_MM` | 52.88 | 丝杆每毫米步数（经 500Hz 实测校准） |
| `MOTOR_STEPS_PER_REV` | 800 | 旋转电机每圈步数 = 200 步/圈 × 4 细分 |
| `MOTOR_STEPS_PER_DEGREE` | 2.222 | 每度步数 = 800 ÷ 360 |
| `MOTOR_DEFAULT_FREQ_HZ` | 1000 | 默认步进频率 |
| `MOTOR_MIN_FREQ_HZ` | 10 | 最低频率 |
| `MOTOR_MAX_FREQ_HZ` | 20000 | 最高频率（丢步临界 × 0.7） |
| `MOTOR_ACCEL_START_HZ` | 200 | 启停最低频率 |
| `MOTOR_ACCEL_RAMP_MS` | 600 | S-Curve 加速最短时间，高速自动延长 |
| `MOTOR_DIR_SWITCH_DELAY_US` | 2000 | 方向切换机械振荡等待 |

### 扫描平台参数

| 宏 | 默认值 | 说明 |
|----|--------|------|
| `SCAN_PLATFORM_MAX_MM` | 180.0 | 丝杆最大行程 (mm) |
| `SCAN_DEFAULT_STEP_MM` | 10.0 | 螺旋扫描默认步距 (mm) |
| `SCAN_SAMPLE_INTERVAL_DEG` | 10.0 | 螺旋扫描采样角度间隔 (°) |
| `SCAN_DEFAULT_ROTARY_HZ` | 400 | 扫描时旋转电机默认频率 (Hz) |

### 传感器/滤波参数

| 宏 | 值 | 说明 |
|----|-----|------|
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

基于 Python/PyQt6 + pyqtgraph 开发，支持串口 / WiFi 双通道连接。

### 功能面板

| 面板 | 功能 |
|------|------|
| **控制面板** | 串口/WiFi 连接、丝杆/旋转电机控制、螺旋扫描设置、平台参数配置、深色模式切换 |
| **波形面板** | 3 条实时磁场曲线（红=SEN1, 绿=SEN2, 蓝=SEN3），环形缓冲 |
| **热力图面板** | 传感器下拉切换(1/2/3)，2D 磁场分布热力图（X=丝杆位置, Y=旋转角度），鼠标悬停显示坐标与磁场值 |
| **分析面板** | 统计指标(min/max/mean/std/峰峰值/中位数)、截面曲线、实时趋势（按传感器着色） |
| **极坐标面板** | QPainter 自绘极坐标图（角度轴 0-360°, 径向轴 0-180mm），标注波形落差 > 37 Gs 的异常点，3 色圆圈分传感器着色 |
| **数据导出** | CSV 格式导出 |

### 运行与打包

```bash
# 开发模式
pip install -r host_app/requirements.txt
python host_app/main.py

# 打包为 exe
cd host_app
python build_exe.py
# 输出: host_app/dist/CUPEC_Controller.exe
```

---

## 校准指南

**校准顺序很重要**，请严格按以下步骤操作。

### Step 1: MOTOR_STEPS_PER_MM（丝杆必做）

1. 归零后发命令 `{"cmd":"move","x":50,"speed":200}`
2. 用直尺测量实际移动距离 D
3. `新值 = 当前值 × (50 / D)`
4. 重复 2-3 次直到误差 < 0.5%

### Step 2: MOTOR_STEPS_PER_REV（旋转电机验证）

1. 归零后发命令 `{"cmd":"rotate","angle":360,"speed":300}`
2. 观察是否精确旋转一整圈
3. 如有偏差，调整 `MOTOR_STEPS_PER_REV`

### Step 3: 最高可靠频率

1. 从 500Hz 逐步增加，发 `{"cmd":"move","x":50,"speed":500}` 等
2. 听声音判断是否丢步
3. `安全最高频率 = 丢步临界 × 0.7`，填入 `MOTOR_MAX_FREQ_HZ`

### Step 4: 平台尺寸

1. 归零后手动将平台移到机械零点，发 `{"cmd":"home"}`
2. 低速移到机械终点，记录丝杆最大行程
3. 填入 `SCAN_PLATFORM_MAX_MM`
4. 验证：`{"cmd":"move","x":999,"speed":500}` 应在边界自动停止

### Step 5: 传感器灵敏度

1. 将传感器置于已知磁场中（标准永磁体或参考高斯计）
2. 记录读数 `B_read` 和标准值 `B_real`
3. `新灵敏度因子 = 10.89 × (B_real / B_read)`，修改 `TMR_SENSITIVITY`

---

## 性能参数

| 指标 | 数值 |
|------|------|
| ADC 分辨率 | 16 位（ADS1115 × 2） |
| 传感器通道 | 3 路并排 TMR265x |
| 传感器量程 | ±500 Gs (TMR2652D) / ±1000 Gs (TMR2651D) |
| 采样间隔 | 10ms（100 SPS/通道 等效） |
| 滤波算法 | 滑动窗口均值滤波（8 样本 × 3 通道，O(1)） |
| LEDC PWM 分辨率 | 8-bit（312.5kHz 基础频率） |
| 电机频率范围 | 10 Hz ~ 20 kHz |
| 加速度斜坡 | S-Curve（smoothstep），600ms 动态延长 |
| 数据输出 | WiFi TCP + UART0 串口同步 |
| 扫描方式 | 螺旋扫描（丝杆步进 + 旋转 360°，每 10° 采样） |
| 丝杆行程 | 0 - 180mm |

---

## 故障排查

| 现象 | 可能原因 | 解决 |
|------|---------|------|
| 上电后电机抖动不转 | 启始频率过高或加速不足 | 降低 `MOTOR_ACCEL_START_HZ` 或加大 `MOTOR_ACCEL_RAMP_MS` |
| move 命令无效 | 位移量为 0 | 确保 x 参数不为 0 |
| 电机方向相反 | DIR 接线反了 | 交换电机 A+/A- 或 B+/B- |
| 串口无输出 | 波特率不对或串口监视器打开过快 | 关闭监视器，上电后等 1 秒再打开，波特率 115200；如 COM 口反复断连，检查 platformio.ini 中 ARDUINO_USB_MODE=0 |
| WiFi 连接失败 | SSID/密码错误或信号弱 | 设备仍可通过串口工作 |
| ADS1115 检测失败 | I2C 接线松动或地址错 | 检查 GPIO9(SDA) / GPIO10(SCL) 和地址 0x48/0x49 |
| 扫描缓冲区溢出 | 数据产出速度超过发送速度 | 降低扫描速度 |
| 磁场读数偏差大 | 灵敏度未校准 | 用标准磁场校准 `TMR_SENSITIVITY` |
| OLED 不显示 | I2C 接线问题 | 检查 GPIO13/14 接线，SSD1306 地址 0x3C |

---

## 版本历史

### v2.2 (2026-06-18)
- **固件**：修复 `home` 与 `scan_home` 归零逻辑 — `setPosition(0)` 后调用 `moveTo(0)` 无物理运动；现改为先物理移动到 0mm / 最近 0°，到位后再设软件零点，新增 `PHASE_HOMING` 状态。`scanner.h` 重写与 `scanner.cpp` 对齐
- **上位机**：修复串口通信锁竞争（`_read_loop` 仅读操作持锁，解析/emit 在锁外执行）；极坐标异常检测改为按丝杆位置分组比较相邻角度差值；极坐标画布 QColor 拷贝避免修改共享对象；新增深色/浅色主题切换（视图菜单）

### v2.1 (2026-06-18)
- **固件**：新增 `{"cmd":"filter","val":"1"/"0"}` 远程滤波切换命令；`"cancel"` 作为 `"stop"` 别名接受
- **上位机**：修复 4 处协议不匹配问题 — 丝杆移动改用 `move_to` 绝对定位, 取消扫描发送 `stop`, WiFi 密码键名统一为 `password`, 归零扫描直接使用 `scan_home` 命令

### v2.0
- 从单传感器 XYZ 三轴改为 3 路 TMR265x + 双电机螺旋扫描
- ESP32-S3 USB CDC 重枚举修复（改用 UART0+CP2102）
- 上位机完全重写（PyQt6 深色主题）
