#ifndef CONFIG_H
#define CONFIG_H

#include <Arduino.h>
#include <Wire.h>

// ==================== I2C 引脚 ====================
#define I2C_ADC_SDA       GPIO_NUM_9
#define I2C_ADC_SCL       GPIO_NUM_10

// ==================== ADS1115 ====================
#define ADC_U2_ADDR       0x49
#define ADC_USED_ADDR     ADC_U2_ADDR
#define ADC_GAIN          GAIN_FOUR
#define ADC_FSR_VOLTAGE   1.024f   // GAIN_FOUR 对应满量程 ±1.024V
#define ADC_MAX_RAW       32767

// ==================== TMR265x ====================
// 有效灵敏度 = 传感器固有灵敏度(mV/V/Gs) × 供电电压(V) = 3.3 mV/V/Gs × 3.3V = 10.89 mV/Gs
// 不同型号：TMR2652D ~3.3, TMR2651D ~1.5
#define TMR_SENSITIVITY   10.89f

// ==================== 按钮 ====================
#define BUTTON_NOISE_PIN  GPIO_NUM_4

// ==================== 采样与滤波 ====================
#define FILTER_SAMPLE_INTERVAL_MS      10
#define FILTER_DEADZONE_GS       1.0f   // 噪声门限(Gs): delta<此值输出锁死不变，消除稳态微小抖动
#define FILTER_SPIKE_THRESHOLD_GS 15.0f  // 尖峰进入阈值(Gs): 窗口内累积变化>此值进入直通模式
#define FILTER_HYST_LOW          9.0f    // 滞回退出阈值(Gs): 窗口内累积变化<此值退出直通（=spike×0.6）
#define FILTER_EMA_ALPHA         0.4f    // EMA平滑系数: 0.1=强平滑, 0.5=快跟随
#define FILTER_SPIKE_WINDOW_MS   5000    // 尖峰判定滑动窗口 (ms): 对比当前值与N毫秒前的值

// ==================== 步进电机引脚 ====================
// EN=HIGH使能, LOW休眠; STEP上升沿触发; DIR=HIGH正转
// 丝杆电机 (D36A CH1)
#define MOTOR_SCREW_EN    GPIO_NUM_8
#define MOTOR_SCREW_STEP  GPIO_NUM_11
#define MOTOR_SCREW_DIR   GPIO_NUM_12
// 旋转电机 (D36A CH2)
#define MOTOR_ROTARY_EN   GPIO_NUM_15
#define MOTOR_ROTARY_STEP GPIO_NUM_16
#define MOTOR_ROTARY_DIR  GPIO_NUM_17

// ==================== 步进电机参数 ====================
// 丝杆: STEPS_PER_MM = (200步/圈 × 4细分) ÷ 导程(mm) = 800 ÷ 1.0 = 800.0
// 步进电机 1.8°(200步/圈)，驱动器 4 微步(800步/圈)
// 旋转电机经 27:1 减速齿轮 → 输出轴每圈 800×27 = 21600 步
#define MOTOR_STEPS_PER_MM      800.0f
#define MOTOR_STEPS_PER_REV     21600   // 旋转电机每圈步数 = 200步/圈 × 4细分 × 27(减速比)
#define MOTOR_STEPS_PER_DEGREE  (MOTOR_STEPS_PER_REV / 360.0f)  // 每度步数 = 21600 ÷ 360 = 60 (精确)
#define MOTOR_DEFAULT_FREQ_HZ   1000
#define MOTOR_MIN_FREQ_HZ       10
#define MOTOR_MAX_FREQ_HZ       20000
#define MOTOR_ACCEL_START_HZ    200
#define MOTOR_ACCEL_RAMP_MS     600    // 加速斜坡(ms)，高速下需足够长避免丢步
#define MOTOR_DIR_SWITCH_DELAY_US  2000

// ==================== LEDC PWM ====================
// 8-bit分辨率 = 80MHz ÷ 256级 = 312.5kHz基础频率
#define MOTOR_LEDC_RESOLUTION  8
#define MOTOR_LEDC_DUTY_50     (1 << (MOTOR_LEDC_RESOLUTION - 1))
#define MOTOR_LEDC_CH_SCREW    0
#define MOTOR_LEDC_CH_ROTARY   1

// ==================== 扫描平台 ====================
// 螺旋扫描：丝杆最大行程 180mm，默认步距 10mm，旋转采样间隔 1°
#define SCAN_PLATFORM_MAX_MM      180.0f
#define SCAN_DEFAULT_STEP_MM      10.0f
#define SCAN_DEFAULT_ROTARY_HZ    100.0f  // 输出端 ~0.28 RPM (100Hz = 100/21600×60)
#define SCAN_SAMPLE_INTERVAL_DEG  1.0f

#define OUTPUT_BUFFER_SIZE  64

// ==================== 反向间隙补偿 ====================
// 行星齿轮箱换向时的齿隙补偿 (电机轴步数), 0=禁用
// 标定方法: 设为 0 扫描一次, 测量 CW/CCW 圈同一伤痕的角度差 Δθ,
//           BACKLASH_STEPS = Δθ × 60 (每度60步), 填入后重新扫描验证
// 行星齿轮箱典型值: 6~60 步 (0.1°~1°)
#define BACKLASH_STEPS          60      // 反向间隙补偿步数 (电机轴), 实测 Δθ=1° × 60步/°

// ==================== 系统定时 ====================
#define SERIAL_BAUDRATE          115200

#endif
