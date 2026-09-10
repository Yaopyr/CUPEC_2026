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

// ==================== 闭环电机 UART 总线(ZDT_XS) ====================
// 三轴共用 UART1 总线:ESP32 TX 并接各电机 R/A/H(RX),
// 各电机 T/B/L(TX) 经肖特基二极管隔离后并接 ESP32 RX(共阴极,4.7kΩ 上拉)
#define MOTOR_UART_TX       GPIO_NUM_11
#define MOTOR_UART_RX       GPIO_NUM_12
#define MOTOR_UART_BAUD     115200
#define MOTOR_ADDR_X        0x01
#define MOTOR_ADDR_Y        0x02
#define MOTOR_ADDR_Z        0x03
#define MOTOR_Y_INVERTED    true    // Y 轴机械安装反向,坐标取反(沿用开环版设置)

// ==================== 闭环电机参数 ====================
// GX28-T6*4: 16 细分 = 3200 脉冲/圈,丝杆导程 4mm → 800 脉冲/mm
#define MOTOR_PULSES_PER_REV      3200
#define MOTOR_PULSES_PER_MM       800.0f
#define MOTOR_DEFAULT_SPEED_MMPS  10.0f   // ≈150 RPM
#define MOTOR_MIN_SPEED_MMPS      0.5f    // ≈7.5 RPM
#define MOTOR_MAX_SPEED_MMPS      100.0f  // =1500 RPM,上限 3000 留安全余量
#define MOTOR_ACCEL_LEVEL         240     // 加减速档位:每(256-档)×50µs 变化 1RPM;0=直接启动
#define MOTOR_POS_POLL_MS         12      // 运动中实时位置轮询间隔(线扫追赶采样用)
#define MOTOR_STATUS_POLL_MS      30      // 到位标志轮询间隔
#define MOTOR_UART_RX_TIMEOUT_MS  25      // 单次查询应答总超时
#define MOTOR_POS_TOL_PULSES      80      // 到位校验容差 0.1mm,超差报警
#define MOTOR_MAX_RETRY           1       // 堵转保护解除后自动重发次数

// ==================== 扫描平台 ====================
// X: 100 × 800 = 80000脉冲 | Y: 100 × 800 = 80000脉冲 | Z: 186 × 800 = 148800脉冲
#define SCAN_PLATFORM_X_MM     100.0f
#define SCAN_PLATFORM_Y_MM     100.0f
#define SCAN_PLATFORM_Z_MM     186.0f
#define SCAN_DEFAULT_RESOLUTION_MM 1.0f
#define SCAN_MAX_RESOLUTION_MM     10.0f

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
