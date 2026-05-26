#ifndef SENSOR_H
#define SENSOR_H

#include "config.h"
#include <Adafruit_ADS1X15.h>
#include <Wire.h>

class Sensor
{
public:
    void begin();
    float readRawDifferentialVoltage();
    float readMagneticField();
    bool isConnected();

private:
    Adafruit_ADS1115 *_ads;
    TwoWire *_adcWire;
    bool _initialized;
};

extern Sensor sensor;

#endif
