// 全局配置常量：引脚、ADS1115/TMR 标定、滤波窗口、闭环电机协议与时序、扫描平台、串口发送缓冲。
// 改动数值前先读同段注释里的实测依据——多处阈值/单位互相耦合（如 FSR 与 GAIN、导程与脉冲当量）。
#ifndef CONFIG_H
#define CONFIG_H

#include <Arduino.h>
#include <Wire.h>

// ==================== I2C 引脚 ====================
#define I2C_ADC_SDA       GPIO_NUM_9
#define I2C_ADC_SCL       GPIO_NUM_10
#define I2C_OLED_SDA      GPIO_NUM_14
#define I2C_OLED_SCL      GPIO_NUM_13

// ==================== ADS1115（双传感器:两通道共用 0x48） ====================
// 0x48 (ADDR→GND) 两路差分通道接双传感器探头。现场实测接线:
//   通道0 AIN0/AIN1 = VOUT1 接口 = BX(切向) —— 逻辑 BX 角色
//   通道1 AIN2/AIN3 = VOUT2 接口 = BZ(法向) —— 逻辑 BZ 角色,沿用原"B"的全部上游/下游
// 原 0x49 (ADDR→VCC,VOUT3) 通道弃用:双探头不接它,代码不再读取
//
// ⚠ SENSOR_CH_B / SENSOR_CH_BX 是**逻辑角色 ID**,不是 ADS1115 的 AIN 通道号:
//    它们用于 _lastRaw[]/_satWarned[] 数组下标和灵敏度选择;物理 AIN 映射只写在
//    sensor.cpp::readRawDifferentialVoltage()。不要交换这两个数值来"纠正接线"——
//    那只会对调角色 ID,物理读取不变。
#define ADC_USED_ADDR     0x48
#define SENSOR_CH_B       0       // 逻辑角色 0:BZ(法向),物理接 VOUT2/AIN2+AIN3
#define SENSOR_CH_BX      1       // 逻辑角色 1:BX(切向),物理接 VOUT1/AIN0+AIN1
static_assert(SENSOR_CH_B == 0 && SENSOR_CH_BX == 1,
              "SENSOR_CH_* 是数组下标(0/1),不能改成 AIN 编号");
#define ADC_GAIN          GAIN_TWO               // 取值来自 Adafruit_ADS1X15 枚举
#define ADC_FSR_VOLTAGE   2.048f   // GAIN_TWO 对应满量程 ±2.048V ≈ ±188 Gs（10.89 mV/Gs）
                                   // 原 GAIN_FOUR(±1.024V≈±94 Gs) 在 BZ 背景约 -23 Gs、伤峰更深时
                                   // 会顶到负满量程(raw=-32768→NAN)。降一档换取量程翻倍，
                                   // 分辨率由 31µV/LSB 降到 62.5µV/LSB(≈0.006 Gs/LSB)，仍远小于噪声。
#define ADC_MAX_RAW       32767   // 16位有符号ADC正最大值，负满量程为-32768；电压转换用2^15=32768作除数
// 编译期校验 FSR 与 GAIN 匹配（GAIN_TWO=2 时 FSR≈2.048V）
static_assert(ADC_FSR_VOLTAGE > 1.5f && ADC_FSR_VOLTAGE < 2.5f,
              "ADC_FSR_VOLTAGE mismatch — expected ~2.048V for GAIN_TWO");

// ADS1115 饱和告警节流间隔(ms):同一路首次立即打印(带定位提示),之后最短该间隔一条。
// 不节流时:两通道 475SPS 交替读 ≈4.8ms/帧 → 单路饱和刷出约 200 条/s(≈9kB/s),
// 会淹没上位机日志并掩盖真正有用的告警
#define ADC_SAT_WARN_INTERVAL_MS  2000

// ==================== TMR265x ====================
// 有效灵敏度 = 传感器固有灵敏度(mV/V/Gs) × 供电电压(V) = 3.3 mV/V/Gs × 3.3V = 10.89 mV/Gs
// 不同型号：TMR2652D ~3.3, TMR2651D ~1.5
// 两颗实物灵敏度有百分之几的散布,直接影响 B/BX 合成矢量的角度——分通道各留标定旋钮,
// 标定法:同一匀强磁场(如亥姆霍兹)下比较两通道读数,按比例修正对应常量(同类器件同初值)。
// ⚠ 旋钮按逻辑角色命名:当前 B 角色接 VOUT2 探头、BX 角色接 VOUT1 探头。
//   若两颗探头分别标定过且两值不同,换线/换角色时必须让数值跟随物理探头,不能只按旧角色名沿用。
#define TMR_SENSITIVITY_B   10.89f
#define TMR_SENSITIVITY_BX  10.89f

// ==================== 按钮 ====================
#define BTN_NOISE_TOGGLE  GPIO_NUM_4

// ==================== 采样与滤波 ====================
#define FILTER_WINDOW_SIZE      8       // 普通模式窗口大小（默认）
#define FILTER_WINDOW_SIZE_DEFECT 3     // 暗伤模式窗口大小
#define FILTER_WINDOW_MAX       8       // 窗口数组最大容量（勿小于上述两者）
#define FILTER_SAMPLE_INTERVAL_MS  2

// ==================== OLED ====================
#define SCREEN_WIDTH  128
#define SCREEN_HEIGHT 64
#define OLED_ADDR     0x3C

// ==================== 闭环电机 UART 总线(ZDT_XS) ====================
// 三轴共用 UART1 总线:ESP32 TX 并接各电机 R/A/H(RX),
// 各电机 T/B/L(TX) 接二极管阴极,二极管阳极并接 ESP32 RX(共阳极,4.7kΩ 上拉)
#define MOTOR_UART_TX       GPIO_NUM_11
#define MOTOR_UART_RX       GPIO_NUM_12
#define MOTOR_UART_BAUD     115200
#define MOTOR_ADDR_X        0x01
#define MOTOR_ADDR_Y        0x02
#define MOTOR_ADDR_Z        0x03
// 逐轴方向取反:把软件坐标 s 与驱动器坐标 q 的映射整体翻成 q = 偏移 − s。
// 装反了/丝杆旋向相反/编码器朝向与机械正向不一致的轴,置 true 即可,不要动 DIR_POS/DIR_NEG ——
// 位置增量符号必须与方向字节同向,交换方向字节会破坏这个不变式(test1 修订 8:
// 交换后手动移动朝反方向走、自动来回每程都往同一侧跑 100mm 一路跑飞)。
// 开环版用 STEP/DIR,方向由引脚极性决定;换闭环 UART 驱动器后约定变了,
// 所以开环时代的方向设置不能直接沿用,要按实测逐个确认。
#define MOTOR_X_INVERTED    true
#define MOTOR_Y_INVERTED    true    // 沿用开环版设置,实测正常
#define MOTOR_Z_INVERTED    true

// ⚠ 驱动器必须是 Emm 固件,不能是 X 固件。
// ZDT 板卡内置 Emm / X 两套固件(菜单 FWType,或命令 D5 69 00 00/01 6B 切换,切换前须停机)。
// 两者**位置模式 FD 的帧长不同**:Emm = 13 字节(脉冲数 4B),X = 梯形 16 字节(位置是 0.1° 角度)。
// 本工程与 test1 都按 Emm 的 13 字节发。若驱动器跑 X 固件,它只会把 13 字节当成
// "一帧还没收完"而**保持完全沉默**——读命令(1F/3A/32/36…)帧长两套一致所以全部正常应答,
// 唯独运动命令零应答。现场表现是"总线通、自检全绿、已使能已到位、电机一动不动、无任何报错"。
// 用 0x1F 读固件版本 + 0x42 参数块应答的长度字节(0x21=33 字节 Emm / 0x25=37 字节 X)判定。

// ==================== 闭环电机参数 ====================
// GX28-T6*4: 16 细分 = 3200 脉冲/圈,丝杆导程 4mm → 800 脉冲/mm
#define MOTOR_PULSES_PER_REV      3200
#define MOTOR_PULSES_PER_MM       800.0f
#define MOTOR_DEFAULT_SPEED_MMPS  10.0f   // ≈150 RPM
#define MOTOR_MIN_SPEED_MMPS      0.5f    // ≈7.5 RPM
#define MOTOR_MAX_SPEED_MMPS      100.0f  // =1500 RPM,上限 3000 留安全余量
#define MOTOR_HOME_SPEED_MMPS     20.0f   // 归零堵转搜索速度(mm/s),三轴共用;缺省值,可被 home 命令 "speed" 覆盖
#define MOTOR_PROBE_SPEED_MMPS     5.0f   // 扫描起始 Z 对刀(接触下降)速度(mm/s)
// 加减速档位:每 (256-档)×50µs 变化 1RPM;0 = 直接启动(无加减速)
// 爬升时间 = RPM × (256-档) × 0.05ms,档越大越硬(端点冲击越大,易触发堵转/低压保护):
//   240 → 0.8ms/RPM(10mm/s=150RPM 仅 120ms,端点冲击大,易触发堵转/低压保护)
//   200 → 2.8ms/RPM(150RPM 420ms,test1 现场验证值)
#define MOTOR_ACCEL_LEVEL         200
#define MOTOR_POS_POLL_MS         6       // 运动中实时位置轮询间隔(线扫追赶采样用)。
                                          // 它就是线扫坐标新鲜度的决定量:刷新周期 ≈ 该值 + 一次读取耗时。
                                          // 定长寄存器收齐即返后一次 0x32 只需 ~1ms,故 6ms 可达;
                                          // 原 12ms 从来没达成过 —— 读取固定等满 MOTOR_FRAME_GAP_MS(20ms),
                                          // 再叠加"状态轮询每圈独占",实测退化成 70~90ms(7~9 个网格点同值)
#define MOTOR_STATUS_POLL_MS      30      // 到位标志轮询间隔
#define MOTOR_UART_RX_TIMEOUT_MS  100     // 单次查询应答总超时(官方例程以 100ms 无数据判帧结束;test1 用 150ms 窗口)
#define MOTOR_POS_TOL_PULSES      80      // 到位校验容差 0.1mm,超差报警
#define MOTOR_MAX_RETRY           1       // 堵转保护解除后自动重发次数(搜索移动不适用)
// ---- 普通 moveTo 的"无位移"兜底 ----
// 0xFD 无应答(0xFF)目前按"已下发"处理。若帧在总线上丢了、或驱动器收到却没执行,
// 软件会一直空等到 2×预估时长+2s 才报"运动超时"——扫描中表现为一行结束后轴一动不动、
// 半分钟后整批中止(现场 2026-11-04 的 X 轴、2026-10-31 的 Y 轴都是这个形态)。
// 这里用 0x32(输入脉冲位置)观察位移:窗口内位置不变就重发位置命令。模式 0x02 每次都
// 从当场读回的当前位置重算行程,重发不会叠加距离;若已经停在目标上,重发时 delta==0
// 直接按到位收尾,把"到位标志不来"变成正常结束,而不是等到超时。
#define MOTOR_MOVE_STALL_MS      1000    // 位移无变化的判定窗口(ms)
#define MOTOR_MOVE_STALL_PULSES  8       // 窗口内 0x32 变化小于该值视为无位移(≈0.01mm)
#define MOTOR_MOVE_KICK_MAX      2       // 无位移后重发位置命令的次数上限,仍不动则报故障
// ---- 搜索移动的堵转判定(归零寻端 / 扫描对刀) ----
// 搜索期间固件轮询驱动器相电流(0x27),超阈值即判堵转停车;驱动器自身堵转保护(驱动参数
// 17/19/20,默认需顶住 2s 才触发)只作兜底,须保持参数 17 开启。
#define MOTOR_STALL_CURRENT_MA       800  // 相电流阈值(mA),用于归零寻端与行末返回的终端搜索。⚠需实测标定:
                                          // 高于正常走行电流、低于驱动器堵转检测电流(参数19),
                                          // 步骤见 README
#define MOTOR_PROBE_STALL_CURRENT_MA 80  // Z 对刀(接触样品)专用相电流阈值(mA)。⚠需实测标定:
                                          // 高于 Z 正常走行电流、低于探针接触样品时的电流
#define MOTOR_SEARCH_CURRENT_POLL_MS  20  // 搜索中相电流(0x27)轮询间隔(ms)
#define MOTOR_SEARCH_STALL_SAMPLES     3  // 连续 N 次超阈值才判堵转(抗单次噪声)
#define MOTOR_SEARCH_IGNORE_MS       400  // 起步加速段忽略窗口(ms),躲开启动冲击电流
#define MOTOR_SEARCH_CURRENT_ERR_MAX   5  // 0x27 连续读失败上限 → 中止搜索(拒绝盲推)
// ---- 归零搜索的"编码器无位移"兜底 ----
// 相电流判据依赖驱动器实际把电流推到阈值以上;某些机械止点(或闭环电流上限设得低)触底后
// 电流升不到 MOTOR_STALL_CURRENT_MA,表现为"触底后电机仍在走"。归零搜索因此同时轮询
// 0x36 实时位置:一个判定窗口内编码器几乎不动即判堵转。只比较原始值是否变化,
// 不依赖 0x36 的单位(65536/圈 或 脉冲)——test1 修正 9 的坑是拿它做位置换算,不是判冻结。
#define MOTOR_SEARCH_ENCODER_POLL_MS      50  // 0x36 轮询间隔(ms)
#define MOTOR_SEARCH_ENCODER_FREEZE_MS   100  // 判定窗口(ms);编码器判据不受起步电流影响,
                                              // 不套用 MOTOR_SEARCH_IGNORE_MS,触底后约 100~150ms 停车
                                              // (原 250ms 实测堵转噪声持续约 0.3s,压到 100ms 减半)
#define MOTOR_SEARCH_ENCODER_FREEZE_DELTA 15  // 窗口内原始计数变化小于该值 → 判无位移。
                                              // 最低搜索速度 0.5mm/s、0x36 按脉冲口径时
                                              // 100ms 仍有约 40 脉冲位移,阈值 15 留 2.6 倍余量
#define MOTOR_SEARCH_ENCODER_ERR_MAX       3  // 0x36 连续读失败上限 → 关闭兜底(退回电流判据)
#define MOTOR_HOME_MARGIN_MM       20.0f  // 搜索行程 = 平台行程 + 该余量(mm)
// ---- 行末返回：快轴 0 点压在负止点(沿 X 扫 x0≈0 / 沿 Y 扫 y0≈0)时的终端搜索 ----
// 归零把堵转压入点定义为 0;若行末返回用普通 moveTo(0) 收尾,驱动器顶住止点后
// 误差不清零、到位标志不来,会卡到超时(旧实现实测 20 余秒,见 ec84cf7)。
// 因此返回改用“越过零点”的堵转搜索,命中即停并重新锚定 0;该搜索段全程不采样、
// 不发射,收尾后进入 PHASE_STEP_SLOW。
#define MOTOR_RETURN_MARGIN_MM      2.0f  // 搜索目标越过零点的余量(mm):驱动器够不到目标才会持续顶住,
                                          // 相电流才涨得起来(与归零的 MOTOR_HOME_MARGIN_MM 同一原理)
#define MOTOR_RETURN_ANCHOR_TOL_MM  2.0f  // 命中点离零点的最大重锚容差(mm):超过判为途中卡阻,
                                          // 中止扫描(避免把错误位置当 0 点继续采集)
#define MOTOR_SETTLE_MS           150     // 急停/换向后等机械停稳再读位置(ms),test1 REVERSE_SETTLE_MS 同款
#define MOTOR_BOOT_DELAY_MS       2000    // 上电后等驱动器就绪的延时:不留的话首轮在线检测必然全部超时
#define MOTOR_RECHECK_MS          5000    // 离线轴重探测间隔(每次只轮转探测一个轴)
#define MOTOR_BUS_DIAG            1       // 开机打印总线自检(引脚/RX 空闲电平/广播探测)
// 每次到位打印驱动器原始读数(0x32 输入脉冲 / 0x36 编码器角度 / 软件目标)。
// 用于标定"脉冲/圈":命令 ΔN 脉冲后读 Δ0x36,实际脉冲/圈 = ΔN × 65536 / Δ0x36
// —— 与导程无关,纯驱动器换算;再结合实测位移就分离出导程。
// ⚠ 上式按 0x36 为 "65536/圈" 口径的驱动器固件成立;固件若把 0x36 直接报脉冲,系数要相应改,
//   否则会差 20.48 倍(与 stepper.h 开头"单位随固件不同"同一坑)。
// ⚠ 只在标定时开:每次到位都会打两行,扫描有成千上万次移动,开着会把串口刷爆。
#define MOTOR_POS_DIAG            0
#define MOTOR_SELFTEST            0       // 开机对在线轴逐寄存器打印 hex + 0x3A 状态位译码 + 相电流
                                          // 还包括 0x42 参数块(细分/电机类型/电流三项)
                                          // 排查电机问题时临时置 1。注意:每轴约 +0.7s 启动时间,
                                          // 而 setup() 期间不取 USB CDC 数据 —— 上位机若在开完串口
                                          // 立刻发命令(开串口会复位板子)就会写超时
                                          // 轴 1/3 接线与校准都确认好后保持 0
// 位置命令(0xFD)的运动模式字节(协议 V1.0.5 三值定义,见 docs/ZDT_XS...驱动文档.md §6.1.2):
//   0x00 = 相对上一输入目标位置(常用)
//   0x01 = 相对坐标零点绝对运动(坐标零点 = 上电位置或 0A 6D 清零处)
//   0x02 = 相对当前实时位置
// 用 0x02:每程都从电机实际所在处重算,急停/堵转打断后误差不累积(test1 现场验证方案)。
// 注意 0x01 不可用于双向轴 —— 协议规定 FD 的脉冲数是**32 位无符号**,
// 而 _dirSign=-1 的轴(当前 X/Y/Z 三轴均如此)目标会落在驱动器坐标负半轴,绝对模式表达不了。
#define MOTOR_MOVE_MODE           0x02
// UART 片内回环自检:能证明"MCU 侧 UART 外设/驱动/波特率"正常,但它自身有风险 ——
// 某些 IDF 版本关闭回环后不会把 RX 重新挂回引脚,之后总线上一个字节都收不到,
// 而空闲电平与回环自检看起来都正常(完美伪装成片外接线故障)。已知能跑通的
// test1 启动路径里没有它,故默认关闭;需要单独确认 MCU 侧串口时才临时开。
#define MOTOR_BUS_LOOPBACK_TEST   0
#define MOTOR_ACK_WINDOW_MS       150     // 命令应答观察窗口(test1 现场验证值;原 100ms 偏紧)
#define MOTOR_FRAME_GAP_MS        20      // 帧结束判定:字节间隔超过该值即认为一帧读完(test1 同款)。
                                          // 只用于长度不定、可能粘其他帧的应答(命令 ACK 等);
                                          // 0x32/0x3A/0x27 这类定长寄存器改按长度收齐即返(见 busReadReply),
                                          // 否则每次读取固定耗掉这 20ms,位置轮询(6~12ms)永远排不上

// ==================== 扫描平台 ====================
// X: 150 × 800 = 120000脉冲 | Y: 130 × 800 = 104000脉冲 | Z: 100 × 800 = 80000脉冲
// 坐标系(归零后生效):X ∈ [0, SCAN_PLATFORM_X_MM]          负止点为零点
//                     Y ∈ [SCAN_PLATFORM_Y_MIN_MM, SCAN_PLATFORM_Y_MAX_MM]
//                         负止点(归零堵转点)=0,正止点=+130,总行程130mm
//                     Z ∈ [-SCAN_PLATFORM_Z_MM, 0]          顶部止点为零点,向下为负
#define SCAN_PLATFORM_X_MM     150.0f
#define SCAN_PLATFORM_Y_MIN_MM   0.0f
#define SCAN_PLATFORM_Y_MAX_MM  130.0f
#define SCAN_PLATFORM_Z_MM     100.0f
#define SCAN_DEFAULT_RESOLUTION_MM 1.0f
#define SCAN_MAX_RESOLUTION_MM     10.0f

// 位置读数合理性上限(脉冲):0x32 读数超出 ±该值视为异常,退回软件跟踪值
// 取最长轴(150mm)的两倍,容忍驱动器坐标零点不在平台边角的情况
#define MOTOR_POS_SANE_PULSES  ((long)(SCAN_PLATFORM_X_MM * MOTOR_PULSES_PER_MM * 2))

// ==================== WiFi (STA 模式) ====================
// ESP32 作为 STA 连入局域网路由器
// 实际凭据放在 src/config_secrets.h（已 .gitignore，不会提交）
// 首次使用请复制 config_secrets.h.example → config_secrets.h 并填入你的凭据
#if __has_include("config_secrets.h")
#include "config_secrets.h"
#else
#error "Please copy config_secrets.h.example to config_secrets.h and fill in your WiFi credentials"
#endif
#define WIFI_TCP_PORT       8888
#define OUTPUT_BUFFER_SIZE  256

// ==================== 系统定时 ====================
#define DISPLAY_REFRESH_MS       200
#define DISPLAY_REFRESH_SCAN_MS  500     // 扫描期间的显示刷新周期。一次全屏 1024B@400kHz ≈23ms 阻塞,
                                         // 每 200ms 一次会在采样数据里留下 2~3 个重复点(约占 1~2%);
                                         // 降到 500ms 后残留到千分之几,代价是扫描中进度刷新变慢
#define DATA_SEND_INTERVAL_MS    100
// 扫描数据是否也发 UART0(Serial0,硬件串口 @115200)。默认 1 = 发:
// 上位机可能连的就是 UART0 —— 开发板上插一根 USB 线会同时出现 "USB CDC" 与 "USB-UART 桥(UART0)"
// 两个 COM 口,上位机的串口下拉框不区分二者,而空闲状态行两个口都有、看起来都"连上了"。
// 关掉它会表现成"扫描时图表全空、日志却还有空闲读数"(2026-10-16 踩过)。
// 该开关只留给"UART0 确实没接设备、要省一点主循环时间"的场合;省阻塞的正确手段是下面的 TX 环形缓冲。
// 日志/告警/搜索明细行不受此开关影响。
#define SERIAL0_SCAN_DATA        1
// UART0 发送环形缓冲(字节)。有空间时 println 立即返回,不再每条 SCAN 行阻塞 4.4ms(每圈最多 8 条 ≈35ms);
// 环满时仍是阻塞等待、不丢字节(IDF 用 portMAX_DELAY),与旧行为同语义,只是多了约 178ms 余量。
// ⚠ 必须大于 128:HardwareSerial 把 ≤128 当成"不要环形缓冲"而静默退回 FIFO 路径
// ⚠ 绝不能给 Serial1(电机总线)装环 —— flush() 只看硬件 FIFO,装了环就不再保证命令已上线
#define SERIAL0_TX_BUFFER_SIZE   2048
// 每轮 loop 最多向启用通道发送多少条扫描数据。仍限量,避免一次把环形缓冲泼出去后长时间不服务
// USB CDC(CDC 写是阻塞的,主机侧无限期阻塞写会与之互相等成死锁)。
// 一条 SCAN 行约 51 字节 @115200 ≈ 4.4ms(旧注释的 3.4ms 是按 39 字节的状态行算的)
#define MAX_TX_PER_LOOP          8

#endif
