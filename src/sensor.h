#ifndef SENSOR_H
#define SENSOR_H

#include "config.h"
#include <Adafruit_ADS1X15.h>
#include <Wire.h>

// 双 ADS1115 + 3 路 TMR265x 传感器采集
//   SEN1: ADC_U2 (0x49) AIN0-AIN1
//   SEN2: ADC_U2 (0x49) AIN2-AIN3
//   SEN3: ADC_U1 (0x48) AIN0-AIN1
class Sensor
{
public:
    Sensor() : _adc1(nullptr), _adc2(nullptr), _adcWire(nullptr), _initialized(false) {}
    void begin();
    bool isConnected();
    void readAllFields(float (&fields)[3]);

private:
    Adafruit_ADS1115 *_adc1;  // 0x48 — SEN3
    Adafruit_ADS1115 *_adc2;  // 0x49 — SEN1, SEN2
    TwoWire *_adcWire;
    bool _initialized;

    float _readOneSensor(Adafruit_ADS1115 *adc, uint8_t mux);
};

extern Sensor sensor;

#endif
