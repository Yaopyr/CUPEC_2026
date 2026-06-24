# 管道磁损伤检测系统 (Pipeline MFL NDT)

三叶风扇状探头管道内部 MFL (Magnetic Flux Leakage) 探伤系统。
ESP32-S3 主控 + 淘晶驰 X570 HMI 屏 + Python 上位机。

## 系统架构

```
三探头霍尔传感器 (ADC)
        |
    ESP32-S3 (主控)
    ├── UART0 (USB) → 上位机 Python (数据存储/导出)
    ├── UART1       → 淘晶驰 X570 HMI 屏 (实时显示)
    └── GPIO        → Z/X/Y 轴步进电机驱动
```

通信协议：JSON 格式，波特率 115200。

---

## USART HMI 控件 ID 速查表

### Number 控件 (n) — 数值显示，用 `.val` 赋值

| ID | 用途 | 单位 | ESP32 推送指令 |
|----|------|------|---------------|
| n0 | 探头 A 磁场 | mT×10 | `n0.val=653` → 显示 65.3 |
| n1 | 探头 B 磁场 | mT×10 | `n1.val=712` → 显示 71.2 |
| n2 | 探头 C 磁场 | mT×10 | `n2.val=580` → 显示 58.0 |
| n3 | 采集点数 | 个 | `n3.val=1024` |
| n4 | 录制时长 | 秒 | `n4.val=30` |
| n5 | 轴向位置 | mm×10 | `n5.val=1234` → 显示 123.4（小数位=1） |

### 损伤记录列表 — 7行×4列

| 列 | 控件 ID 范围 | 含义 | 示例 |
|----|-------------|------|------|
| 序号 | n6 ~ n12 | 第1~7条序号 | `n6.val=1` |
| 角度 | n13 ~ n19 | 角度×10 | `n13.val=1200` → 120.0° |
| 宽度 | n20 ~ n26 | 宽度×10 mm | `n20.val=250` → 25.0mm |
| 轴向 | n27 ~ n33 | 轴向×10 m | `n27.val=4560` → 456.0m |

### Text 控件 (t) — 文字显示，用 `.txt` 赋值

| ID | 用途 | ESP32 推送指令 |
|----|------|---------------|
| p0 | 标题 "管道磁损伤检测系统" | 初始化时设好，运行中不变 |
| t1 | 状态文字 | `t1.txt="正在记录"` 或 `t1.txt="未记录"` |
| t2 | 警报文字 | `t2.txt="警报，检测到异常数值"` 或 `t2.txt=""` |

### 波形/图表控件 (s)

| ID | 用途 | 通道数 | RGB565 颜色 | ESP32 推送指令 |
|----|------|--------|------------|---------------|
| s0 | 极坐标图 | 3 通道 | 23892 / 50155 / 23507 | `add 0,0,<val>` / `add 0,1,<val>` / `add 0,2,<val>` |
| s1 | 探头 A 波形 | 1 通道 | 23892 | `add 1,0,<val>` |
| s2 | 探头 B 波形 | 1 通道 | 50155 | `add 2,0,<val>` |
| s3 | 探头 C 波形 | 1 通道 | 23507 | `add 3,0,<val>` |

### 按钮控件 (b)

| ID | 用途 | 事件 |
|----|------|------|
| b0 | 开始记录 | Press 事件发送 JSON |
| b1 | 停止记录 | Press 事件发送 JSON |
| b2 | 导出数据 (CSV) | Press 事件发送 JSON |
| b3 | 导出图片 (PNG) | Press 事件发送 JSON |

---

## HMI 事件代码（直接复制粘贴）

### b0 — 按下事件 (Press)

```
prints "{\"cmd\":\"scan_line\",\"x\":100,\"y\":100,\"res\":1,\"speed\":2000}",0
t1.txt="正在记录"
n3.val=0
n4.val=0
```

### b1 — 按下事件 (Press)

```
prints "{\"cmd\":\"stop\"}",0
t1.txt="未记录"
```

### b2 — 按下事件 (Press)

```
prints "{\"cmd\":\"export_csv\"}",0
```

### b3 — 按下事件 (Press)

```
prints "{\"cmd\":\"export_png\"}",0
```

### page0 — Postinitialize (页面初始化)

```
t1.txt="未记录"
t2.txt=""
n5.val=0
n0.val=0
n1.val=0
n2.val=0
n3.val=0
n4.val=0
```

> **注意**：b0~b3 不需要写弹起事件 (Release)，留空即可。

---

## HMI 事件脚本语法限制 (实测确认)

| 限制 | 说明 |
|------|------|
| 不支持 if/then/end | 条件判断全部放 ESP32 端处理 |
| 不支持 cle 操作波形变量 | 波形清空由 ESP32 在 scan_line 开始时推送 |
| Number 控件不能用 `.txt` | 只能用 `.val` 赋整数 |
| Text 控件不能用 `.val` | 只能用 `.txt` 赋字符串 |
| 只支持纯赋值和 `prints` | 不支持循环/函数调用等复杂逻辑 |

---

## JSON 命令协议

### ESP32 → 上位机 (UART0/USB)

所有响应和推送数据均为 JSON 格式，一行一条，`\n` 结尾。

| cmd | 方向 | 字段 | 说明 |
|-----|------|------|------|
| `scan_line` | HMI→ESP32 | x, y, res, speed | 开始扫描 |
| `scan_point` | 上位机→ESP32 | x, y, res, speed | 单点采样 |
| `move` | 上位机→ESP32 | x, y, z, speed | 电机移动 |
| `stop` | HMI/上位机→ESP32 | - | 停止所有运动 |
| `home` | 上位机→ESP32 | - | Z轴归零 |
| `config` | 上位机→ESP32 | x_limit, y_limit, z_limit | 设置软件限位 |
| `wifi` | 上位机→ESP32 | ssid, password | WiFi连接 |
| `export_csv` | HMI→ESP32 | - | 导出CSV数据 |
| `export_png` | HMI→ESP32 | - | 导出PNG图片 |

### 示例

HMI 按下 b0 时，屏端 prints 发送：
```json
{"cmd":"scan_line","x":100,"y":100,"res":1,"speed":2000}
```

ESP32 收到后回复上位机：
```json
{"cmd":"scan_line","status":"running","area_x_mm":100,"area_y_mm":100,"resolution_mm":1}
```

ESP32 采集数据后推送 HMI（原生指令，非 JSON）：
```
n0.val=653\xFF\xFF\xFF
n1.val=712\xFF\xFF\xFF
add 1,0,81\xFF\xFF\xFF
```

---

## ESP32 固件关键参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `HMI_BAUDRATE` | 115200 | HMI 屏通信波特率 |
| `SENS_ZERO_MV` | 1650.0 | 零磁场输出电压 (mV), VCC/2 (实测校准) |
| `SENS_SENS_MV_PER_G` | 1.4 | 灵敏度 mV/Gauss (SS49E:1.4, TMR265x:~350) |
| `ALARM_THRESHOLD_G` | 570.0 | 报警阈值 Gauss (=57 mT) |
| `Z_STEPS_PER_MM` | 80 | Z轴每毫米步数 (需校准) |
| `WAVE_BUF_SIZE` | 256 | 波形缓冲深度 |
| `SAMPLE_INTERVAL_MS` | 50 | 采样间隔 (ms) |

### 需要根据实际硬件校准的参数

1. **传感器灵敏度** — `SENS_SENS_MV_PER_G` 和 `SENS_ZERO_MV`，取决于传感器型号，需实测校准：
   - 无磁场时读取 ADC 值，计算零场电压即为 `SENS_ZERO_MV`
   - 用已知磁场(如磁铁表面值)反推 `SENS_SENS_MV_PER_G`
2. **步进电机细分** — `Z_STEPS_PER_MM`，取决于驱动器细分设置和机械传动比
3. **GPIO 引脚映射** — 当前按常见接线分配，需按实际板子调整
4. **损伤检测算法** — 当前简化版 (连续低于阈值记一条)，可迭代为峰峰值/梯度分析

---

## 编译与部署

```bash
# 编译
pio run

# 上传到 ESP32-S3
pio run --target upload

# 串口监控
pio device monitor
```

依赖库：ArduinoJson v7.2.1 (PlatformIO 自动下载)

---

## 上位机 Python 程序

位于 `pipeline_ndt/host/host_controller.py`

安装依赖：
```bash
pip install pyserial matplotlib
```

功能：
- USB 串口双向通信管理
- CSV 导出 (波形表 + 损伤表 + 统计摘要, UTF-8 BOM)
- PNG 导出 (极坐标图 + 组合波形 + 3 张独立波形, 200dpi)
- 极坐标图：120° 分布三探头，颜色 #6B8DFF / #2BD6C4 / #D35B6E

---

## 接线参考

| ESP32-S3 引脚 | 连接 | 说明 |
|---------------|------|------|
| GPIO7 (TX1) | HMI 屏 RX | UART1 通信 |
| GPIO8 (RX1) | HMI 屏 TX | UART1 通信 |
| GPIO4 (ADC1_CH3) | 探头 A TMR2652 VOUT | 模拟输入 (信号) |
| GPIO5 (ADC1_CH4) | 探头 B TMR2652 VOUT | 模拟输入 (信号) |
| GPIO6 (ADC1_CH5) | 探头 C TMR2652 VOUT | 模拟输入 (信号) |
| GPIO1 (ADC1_CH0) | 探头 A TMR2652 VREF | 模拟输入 (参考) |
| GPIO2 (ADC1_CH1) | 探头 B TMR2652 VREF | 模拟输入 (参考) |
| GPIO3 (ADC1_CH2) | 探头 C TMR2652 VREF | 模拟输入 (参考) |
| GPIO16 | Z轴 STEP | 步进电机脉冲 |
| GPIO17 | Z轴 DIR | 步进电机方向 |
| GPIO18 | Z轴 ENABLE | 步进电机使能 |
| GPIO38 | Z轴 MIN 限位 | 归零限位开关 |
| GPIO39 | Z轴 MAX 限位 | 行程限位开关 |
