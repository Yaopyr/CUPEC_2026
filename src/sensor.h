#ifndef SENSOR_H
#define SENSOR_H

#include "config.h"
#include <Adafruit_ADS1X15.h>
#include <Wire.h>

class Sensor
{
public:
    void begin();
    float readRawDifferentialVoltage(uint8_t ch);  // ch: SENSOR_CH_B / SENSOR_CH_BX
    float readMagneticField(uint8_t ch);
    bool isConnected();
    void checkConnection();  // 周期 I2C 探测器，检测到断连则复位 _initialized 并释放硬件

private:
    Adafruit_ADS1115 *_ads = nullptr;
    TwoWire *_adcWire = nullptr;
    bool _initialized = false;
    unsigned long _lastProbeMs = 0;   // 上次 I2C 探测时间戳（millis），1s 节流
    unsigned long _lastRetryMs = 0;   // 上次重连尝试时间戳（millis），5s 节流

    bool _probeI2C();  // 零长度 I2C 写操作检测设备 ACK 响应
    void _cleanup();   // 释放 _ads/_adcWire 并将指针置空
};

extern Sensor sensor;

#endif
