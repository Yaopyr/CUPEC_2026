#ifndef CONFIG_H
#define CONFIG_H

#include <Arduino.h>
#include <Wire.h>
#include <Adafruit_SSD1306.h>
#include <Adafruit_GFX.h>

// ==================== I2C 引脚 ====================
#define I2C_ADC_SDA       GPIO_NUM_9
#define I2C_ADC_SCL       GPIO_NUM_10
#define I2C_OLED_SDA      GPIO_NUM_14
#define I2C_OLED_SCL      GPIO_NUM_13

// ==================== ADS1115 ====================
#define ADC_U2_ADDR       0x49
#define ADC_USED_ADDR     ADC_U2_ADDR
#define ADC_GAIN          GAIN_EIGHT
#define ADC_FSR_VOLTAGE   0.512f
#define ADC_MAX_RAW       32767

// ==================== TMR265x ====================
#define TMR_SENSITIVITY   5.0f

// ==================== 按钮 ====================
#define BTN_NOISE_TOGGLE  GPIO_NUM_4

// ==================== 采样与滤波 ====================
#define FILTER_WINDOW_SIZE      8
#define FILTER_SAMPLE_INTERVAL_MS  10

// ==================== OLED ====================
#define SCREEN_WIDTH  128
#define SCREEN_HEIGHT 64
#define OLED_ADDR     0x3C

// ==================== 步进电机引脚 ====================
// EN=HIGH使能, LOW休眠; STEP上升沿触发; DIR=HIGH正转
// X轴
#define MOTOR_X_EN    GPIO_NUM_8
#define MOTOR_X_STEP  GPIO_NUM_11
#define MOTOR_X_DIR   GPIO_NUM_12
// Y轴
#define MOTOR_Y_EN    GPIO_NUM_15
#define MOTOR_Y_STEP  GPIO_NUM_16
#define MOTOR_Y_DIR   GPIO_NUM_17
// Z轴
#define MOTOR_Z_EN    GPIO_NUM_18
#define MOTOR_Z_STEP  GPIO_NUM_21
#define MOTOR_Z_DIR   GPIO_NUM_38

// ==================== 步进电机参数 ====================
// STEPS_PER_MM = (200步/圈 × 细分) ÷ 导程(mm)
// 当前: (200 × 1/4) ÷ 8mm = 6.25, ATD5984 1/4微步 8mm导程
#define MOTOR_STEPS_PER_MM     6.25f
#define MOTOR_DEFAULT_FREQ_HZ  1000
#define MOTOR_MIN_FREQ_HZ      10
#define MOTOR_MAX_FREQ_HZ      20000
#define MOTOR_ACCEL_START_HZ   200
#define MOTOR_ACCEL_RAMP_MS    150
#define MOTOR_DECEL_RAMP_MS    150
#define MOTOR_DIR_SWITCH_DELAY_US  2000
#define MOTOR_DECEL_ZONE_MM    3.0f
#define MOTOR_DECEL_ZONE_STEPS ((long)(MOTOR_DECEL_ZONE_MM * MOTOR_STEPS_PER_MM))

// ==================== LEDC PWM ====================
#define MOTOR_LEDC_RESOLUTION  14
#define MOTOR_LEDC_DUTY_50     (1 << (MOTOR_LEDC_RESOLUTION - 1))
#define MOTOR_LEDC_CH_X        0
#define MOTOR_LEDC_CH_Y        1
#define MOTOR_LEDC_CH_Z        2

// ==================== 扫描平台 ====================
// 单程距离(mm) = 平台尺寸 × MOTOR_STEPS_PER_MM 步
// X: 115mm × 6.25 = 718步 | Y: 132mm × 6.25 = 825步
#define SCAN_PLATFORM_X_MM     115.0f
#define SCAN_PLATFORM_Y_MM     132.0f
#define SCAN_PLATFORM_Z_MM     80.0f
#define SCAN_DEFAULT_RESOLUTION_MM 1.0f
#define SCAN_MAX_RESOLUTION_MM     10.0f

// ==================== 系统定时 ====================
#define DISPLAY_REFRESH_MS       200
#define DATA_SEND_INTERVAL_MS    100

#endif
