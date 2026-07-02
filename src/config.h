#ifndef CONFIG_H
#define CONFIG_H

#include <Arduino.h>
#include <Wire.h>

// ==================== I2C 引脚 ====================
#define I2C_ADC_SDA       GPIO_NUM_9
#define I2C_ADC_SCL       GPIO_NUM_10
#define I2C_OLED_SDA      GPIO_NUM_14
#define I2C_OLED_SCL      GPIO_NUM_13

// ==================== ADS1115 ====================
#define ADC_U2_ADDR       0x49
#define ADC_USED_ADDR     ADC_U2_ADDR
#define ADC_GAIN          GAIN_FOUR              // 取值来自 Adafruit_ADS1X15 枚举
#define ADC_FSR_VOLTAGE   1.024f   // GAIN_FOUR 对应满量程 ±1.024V
#define ADC_MAX_RAW       32767   // 16位有符号ADC正最大值，负满量程为-32768；电压转换用2^15=32768作除数
// 编译期校验 FSR 与 GAIN 匹配（GAIN_FOUR=1 时 FSR≈1.024V）
static_assert(ADC_FSR_VOLTAGE > 0.5f && ADC_FSR_VOLTAGE < 1.1f,
              "ADC_FSR_VOLTAGE mismatch — expected ~1.024V for GAIN_FOUR");

// ==================== TMR265x ====================
// 有效灵敏度 = 传感器固有灵敏度(mV/V/Gs) × 供电电压(V) = 3.3 mV/V/Gs × 3.3V = 10.89 mV/Gs
// 不同型号：TMR2652D ~3.3, TMR2651D ~1.5
#define TMR_SENSITIVITY   10.89f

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

// ==================== 步进电机引脚 ====================
// EN=HIGH使能, LOW休眠; STEP上升沿触发; DIR=HIGH正转
// X轴
#define MOTOR_X_STEP  GPIO_NUM_11
#define MOTOR_X_DIR   GPIO_NUM_12
#define MOTOR_X_EN    GPIO_NUM_8
// Y轴
#define MOTOR_Y_STEP  GPIO_NUM_16
#define MOTOR_Y_DIR   GPIO_NUM_17
#define MOTOR_Y_EN    GPIO_NUM_15
// Z轴
#define MOTOR_Z_EN    GPIO_NUM_18
#define MOTOR_Z_STEP  GPIO_NUM_21
#define MOTOR_Z_DIR   GPIO_NUM_38

// ==================== 步进电机参数 ====================
// STEPS_PER_MM = (200步/圈 × 细分) ÷ 导程(mm)
// X/Z 经500Hz实测校准: 50mm命令→49.8mm实际, 52.67×50/49.8≈52.88步/mm
#define MOTOR_STEPS_PER_MM_X   52.88f
// Y轴经10mm实测校准: 10mm命令→9mm实际, 501.6×10/9≈557.3步/mm
#define MOTOR_STEPS_PER_MM_Y   557.3f
#define MOTOR_STEPS_PER_MM_Z   52.88f
#define MOTOR_DEFAULT_FREQ_HZ  1000
#define MOTOR_MIN_FREQ_HZ      10
#define MOTOR_MAX_FREQ_HZ      20000
#define MOTOR_ACCEL_START_HZ   200
#define MOTOR_ACCEL_RAMP_MS    600   // 加速斜坡(ms)，高速下需足够长避免丢步
#define MOTOR_DIR_SWITCH_DELAY_US  2000

// ==================== LEDC PWM ====================
// 8-bit分辨率 = 80MHz ÷ 256级 = 312.5kHz基础频率
// 对比14-bit分辨率(4882.8Hz基础频率)，8-bit分辨率频率步进更细（312.5kHz基础 vs 4882.8Hz基础）
#define MOTOR_LEDC_RESOLUTION  8
#define MOTOR_LEDC_DUTY_50     (1 << (MOTOR_LEDC_RESOLUTION - 1))
#define MOTOR_LEDC_CH_X        0
#define MOTOR_LEDC_CH_Y        1
#define MOTOR_LEDC_CH_Z        2

// ==================== 扫描平台 ====================
// X: 100 × 52.88 = 5288步 | Y: 100 × 501.6 = 50160步 | Z: 186 × 52.88 = 9836步
#define SCAN_PLATFORM_X_MM     100.0f
#define SCAN_PLATFORM_Y_MM     100.0f
#define SCAN_PLATFORM_Z_MM     186.0f
#define SCAN_DEFAULT_RESOLUTION_MM 1.0f
#define SCAN_MAX_RESOLUTION_MM     10.0f

// ==================== 速度补偿系数 ====================
// LEDC 频率切换毛刺导致电机少走步数，补偿百分比
#define MOTOR_COMPENSATION_1000_2500  0.050f   // 1001~2500Hz 补偿 5.0%
#define MOTOR_COMPENSATION_OVER_2500  0.043f   // >2500Hz 补偿 4.3%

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
#define DATA_SEND_INTERVAL_MS    100

#endif
