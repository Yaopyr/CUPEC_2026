#include <Arduino.h>
#include "config.h"
#include "sensor.h"
#include "filter.h"
#include "display.h"
#include "button.h"
#include "BLE.h"

// ==================== 全局状态变量 ====================
static bool           noiseEnabled = true;
static float          currentField = 0.0f;
static unsigned long  systemStartTime = 0;

// ==================== 定时控制变量 ====================
static unsigned long  lastSampleTime = 0;
static unsigned long  lastDisplayTime = 0;

// ==================== 辅助函数：通过蓝牙和串口双通道发送数据 ====================
static void transmitData(float fieldValue, bool filterStatus, unsigned long runtime)
{
    char dataStr[64];
    snprintf(dataStr, sizeof(dataStr), "B=%.3fGs F=%d T=%lus",
             fieldValue, filterStatus ? 1 : 0, runtime);

    // 蓝牙发送
    BLE_sendStr(dataStr, 0);

    // 串口发送
    Serial.println(dataStr);
}

void setup()
{
    // 初始化串口（UART数据通道）
    Serial.begin(115200);
    delay(500);

    // 初始化蓝牙（BLE数据通道）
    BLE_init("CUPEC-TMR-Meter");

    // 初始化ADS1115+TMR265x传感器
    sensor.begin();
    if (!sensor.isConnected())
    {
        while (1)
        {
            delay(500);
        }
    }

    // 初始化滤波器
    filter.begin();
    filter.setEnabled(true);
    noiseEnabled = true;

    // 初始化OLED显示屏
    display.begin();

    // 初始化降噪切换按钮（SW1，GPIO4，内部上拉，按下为LOW）
    noiseButton.begin();

    // 记录系统启动时间
    systemStartTime = millis();
}

void loop()
{
    // ==================== 1. 按钮状态检测与降噪开关切换 ====================
    noiseButton.update();
    if (noiseButton.consumeToggle())
    {
        noiseEnabled = !noiseEnabled;
        filter.setEnabled(noiseEnabled);
    }

    // ==================== 2. 传感器数据采集与滤波 ====================
    unsigned long now = millis();
    if (now - lastSampleTime >= FILTER_SAMPLE_INTERVAL_MS)
    {
        lastSampleTime = now;

        float rawField = sensor.readMagneticField();
        currentField = filter.update(rawField);
    }

    // ==================== 3. 数据双通道传输（蓝牙 + 串口） ====================
    unsigned long runtimeSec = (now - systemStartTime) / 1000;
    transmitData(currentField, noiseEnabled, runtimeSec);

    // ==================== 4. OLED显示更新 ====================
    if (now - lastDisplayTime >= DISPLAY_REFRESH_MS)
    {
        lastDisplayTime = now;
        display.update(runtimeSec, currentField, noiseEnabled);
    }
}
