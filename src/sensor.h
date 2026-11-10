// ADS1115 + 双 TMR265x 探头驱动：独立 I2C 总线 Wire1，共用地址 0x48，靠 mux 切换读两路差分。
// 未初始化/读取失败/饱和一律返回 NAN；数组下标是逻辑角色(BZ=0/BX=1)，不是 AIN 编号。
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

    // 饱和告警节流 + 诊断（索引 0=主 BZ, 1=新 BX, 是逻辑角色索引,不是 AIN 编号;
    // 物理映射见 sensor.cpp: VOUT1=BX, VOUT2=BZ）
    int16_t _lastRaw[2] = {0, 0};              // 每路最近一次原始码值(含饱和值),供"另一路"判读
    bool _satWarned[2] = {false, false};       // 该路是否已打过"首次告警"长文案
    unsigned long _lastSatWarnMs[2] = {0, 0};  // 该路上次饱和告警时间戳(millis)

    bool _readDiff(int16_t& raw, uint16_t mux);  // 带截止时间的差分转换读取
    bool _probeI2C();  // 零长度 I2C 写操作检测设备 ACK 响应
    void _cleanup();   // 释放 _ads/_adcWire 并将指针置空
};

extern Sensor sensor;

#endif
