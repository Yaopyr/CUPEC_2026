#ifndef SENSOR_H
#define SENSOR_H

#include "config.h"
#include <Adafruit_ADS1X15.h>
#include <Wire.h>

// 双 ADS1115 + 3 路 TMR265x 传感器采集
//   ADC1 U1 (0x49): SEN3 (A0-A1 差分)
//   ADC2 U2 (0x48): SEN1 (A0-A1 差分) + SEN2 (A2-A3 差分)
class Sensor
{
public:
    Sensor() : _adc1(nullptr), _adc2(nullptr), _adcWire(nullptr), _initialized(false) {}
    void begin();
    bool isConnected();
    void readAllFields(float (&fields)[3]);

private:
    Adafruit_ADS1115 *_adc1;  // 0x49 — SEN3 (per README U1)
    Adafruit_ADS1115 *_adc2;  // 0x48 — SEN1, SEN2 (per README U2)
    TwoWire *_adcWire;
    bool _initialized;

    float _readOneSensor(Adafruit_ADS1115 *adc, uint8_t mux);
};

extern Sensor sensor;

#endif
