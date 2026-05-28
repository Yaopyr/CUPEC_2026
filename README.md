# CUPEC 2026 — 基于TMR线性传感器的高精度磁场测量系统

## 项目简介

本项目为第十二届全国大学生物理实验竞赛（创新）参赛作品，基于ESP32-S3 N16R8主控芯片、TMR265x隧道磁阻传感器与ADS1115高精度ADC，实现高精度磁场测量。系统支持BLE蓝牙与串口双通道数据输出，配备OLED实时显示和滑动窗口降噪滤波，并支持三轴步进电机自动扫描平台。

## 环境要求

- **PlatformIO** (推荐使用 VS Code 扩展安装)
- **ESP32-S3 DevKitM-1** 开发板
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

1. 将 ESP32-S3 DevKitM-1 通过 USB 连接至电脑
2. 在 PlatformIO 工具栏中选择对应串口
3. 点击 **Upload and Monitor** 即可编译烧录并打开串口监视器

## 使用说明

### 普通测量模式
- **蓝牙连接**：设备名称 `CUPEC-TMR-Meter`，使用 BLE 调试工具连接后可接收实时磁场数据
- **串口输出**：波特率 `115200`，数据格式 `B=±X.XXXGs F=1 T=XXXs`
- **降噪切换**：按下 PCB 上 SW1 按钮即可打开/关闭滑动窗口均值滤波，OLED 屏上会实时显示开关状态
- **OLED 显示**：实时显示系统运行时间（时:分:秒）、当前磁场值（高斯 Gs）、降噪状态

### 扫描控制模式
- **命令输入**：通过串口（115200）或 BLE 发送 JSON 命令
- **数据格式**：扫描期间输出 `SCAN,X=10.0,Y=5.0,Z=2.0,B=125.300`
- **OLED 显示**：扫描期间显示进度百分比、当前位置、磁场值、进度条

#### 支持的命令

| 命令 | 说明 | 参数 |
|------|------|------|
| `{"cmd":"scan_point","x":100,"y":100,"z":10,"res":1,"speed":1000}` | S形点扫 | x/y/z=扫描范围(mm), res=分辨率(mm), speed=步进频率(Hz) |
| `{"cmd":"scan_line","x":100,"y":100,"z":10,"res":1,"speed":2000}` | S形线扫 | 同上（线扫X轴连续移动，定时采样） |
| `{"cmd":"home"}` | 回零 | 将所有轴位置重置为零 |
| `{"cmd":"move","x":10,"y":20,"z":5,"speed":500}` | 移动 | x/y/z=目标位置(mm)，可选 speed |
| `{"cmd":"stop"}` | 停止 | 立即停止扫描 |
| `{"cmd":"config","x":100,"y":100,"z":50}` | 配置限位 | 设置平台软件限位(mm) |

## 项目结构

```
Code_2.0/
├── platformio.ini        # PlatformIO 项目配置（含库依赖）
├── src/
│   ├── config.h          # 硬件引脚定义与系统参数
│   ├── main.cpp          # 主程序入口（系统调度核心）
│   ├── sensor.h/cpp      # ADS1115 + TMR265x 传感器采集
│   ├── filter.h/cpp      # 滑动窗口均值滤波降噪
│   ├── display.h/cpp     # OLED 128×64 显示驱动
│   ├── button.h/cpp      # 物理按钮消抖处理
│   ├── stepper.h/cpp     # 步进电机 LEDC PWM 驱动
│   └── scanner.h/cpp     # 扫描控制器（JSON解析+S形状态机）
├── lib/
│   └── BLE/
│       └── BLE.h/cpp     # BLE 蓝牙通信库（含BLE2902 CCCD）
└── Means/                # 硬件参考文档（数据手册、PCB网表等）
```

## 硬件架构

| 功能 | 芯片/器件 | 连接引脚 |
|------|----------|---------|
| 主控 | ESP32-S3 N16R8 | — |
| ADC | ADS1115 (U2) | I2C: GPIO9(SDA)/GPIO10(SCL), ADDR→VCC(0x49) |
| 传感器 | TMR265x | 差分通道 AIN0(VOUT3)-AIN1(VREF3) |
| 显示 | OLED 128×64 (SSD1306) | I2C: GPIO14(SDA)/GPIO13(SCL) |
| 按钮 | SW1 (降噪切换) | GPIO4, 内部上拉, 按下→GND |
| X轴电机 | 步进电机 | EN=GPIO8, STEP=GPIO11(LEDC_CH0), DIR=GPIO12 |
| Y轴电机 | 步进电机 | EN=GPIO15, STEP=GPIO16(LEDC_CH1), DIR=GPIO17 |
| Z轴电机 | 步进电机 | EN=GPIO18, STEP=GPIO21(LEDC_CH2), DIR=GPIO38 |

- **ADS1115 增益**：8倍（GAIN_EIGHT），满量程 ±0.512V
- **差分输入**：VOUT3 - VREF3（零磁场时差分电压接近零）
- **电机驱动**：EN低电平使能，STEP使用LEDC PWM（每个上升沿转动1.8°），DIR控制方向
- **限位**：软件限位（通过平台尺寸计算最大步数）

## 性能参数

- **ADC 分辨率**：16位（ADS1115）
- **传感器量程**：±500 Gs（TMR2652D）/ ±1000 Gs（TMR2651D）
- **采样间隔**：10ms（可配置）
- **滤波算法**：滑动窗口均值滤波（8样本，O(1)时间复杂度）
- **数据输出**：BLE + 串口双通道同步发送
- **电机控制**：LEDC PWM 14-bit分辨率，频率 10Hz~20kHz，每毫米25步（可校准）
