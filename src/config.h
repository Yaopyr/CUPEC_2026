#ifndef CONFIG_H
#define CONFIG_H

#include <Arduino.h>

// ==================== I2C 引脚定义 ====================
#define I2C_ADC_SDA   GPIO_NUM_9
#define I2C_ADC_SCL   GPIO_NUM_10
#define I2C_OLED_SDA  GPIO_NUM_14
#define I2C_OLED_SCL  GPIO_NUM_13

// ==================== ADS1115 配置 ====================
#define ADC_U1_ADDR       0x48
#define ADC_U2_ADDR       0x49
#define ADC_U2_ALERT_RDY  GPIO_NUM_48

// 使用U2（第二个ADS1115芯片）的通道0差分输入（VOUT3/VREF3）
// U2仅连接单个TMR265x传感器，符合"仅连接单个传感器的通道"要求
#define ADC_USED_ADDR     ADC_U2_ADDR
#define ADC_USED_CHANNEL  0

// ADS1115增益配置：8倍增益，满量程±0.512V
#define ADC_GAIN          GAIN_EIGHT
#define ADC_FSR_VOLTAGE   0.512f
#define ADC_MAX_RAW       32767

// ==================== TMR265x 传感器参数 ====================
// TMR265x工作电压（VCC-A供电）
#define TMR_VCC           3.3f
// 传感器灵敏度（mV/Gs），需根据实际编程值校准
#define TMR_SENSITIVITY   5.0f
// TMR2651D: ±1000Gs, TMR2652D: ±500Gs
#define TMR_RANGE_GS      500.0f

// ==================== 按钮定义 ====================
#define BTN_NOISE_TOGGLE  GPIO_NUM_4

// ==================== 滤波参数 ====================
#define FILTER_WINDOW_SIZE   8
#define FILTER_SAMPLE_INTERVAL_MS  10

// ==================== 步进电机引脚定义 ====================
// X轴电机
#define MOTOR_X_EN    GPIO_NUM_8
#define MOTOR_X_STEP  GPIO_NUM_11
#define MOTOR_X_DIR   GPIO_NUM_12

// Y轴电机
#define MOTOR_Y_EN    GPIO_NUM_15
#define MOTOR_Y_STEP  GPIO_NUM_16
#define MOTOR_Y_DIR   GPIO_NUM_17

// Z轴电机
#define MOTOR_Z_EN    GPIO_NUM_18
#define MOTOR_Z_STEP  GPIO_NUM_21
#define MOTOR_Z_DIR   GPIO_NUM_38

// ==================== 步进电机参数 ====================
#define MOTOR_STEP_ANGLE       1.8f
#define MOTOR_STEPS_PER_REV    200
#define MOTOR_STEPS_PER_MM     25

// ==================== LEDC PWM 配置 ====================
#define MOTOR_LEDC_TIMER       LEDC_TIMER_0
#define MOTOR_LEDC_MODE        LEDC_LOW_SPEED_MODE
#define MOTOR_LEDC_RESOLUTION  14
#define MOTOR_LEDC_DUTY_50     (1 << (MOTOR_LEDC_RESOLUTION - 1))
#define MOTOR_LEDC_CH_X        0
#define MOTOR_LEDC_CH_Y        1
#define MOTOR_LEDC_CH_Z        2

#define MOTOR_MIN_FREQ_HZ      10
#define MOTOR_MAX_FREQ_HZ      20000
#define MOTOR_DEFAULT_FREQ_HZ  1000

// ==================== 扫描平台参数 ====================
#define SCAN_PLATFORM_X_MM     100.0f
#define SCAN_PLATFORM_Y_MM     100.0f
#define SCAN_PLATFORM_Z_MM     50.0f
#define SCAN_DEFAULT_RESOLUTION_MM 1.0f
#define SCAN_MAX_RESOLUTION_MM     10.0f

// ==================== 显示刷新间隔 ====================
#define DISPLAY_REFRESH_MS       200
#define DATA_SEND_INTERVAL_MS    100
#define SCAN_COMMAND_INTERVAL_MS 50

#endif
