#include "sensor.h"

Sensor sensor;

void Sensor::begin()
{
    if (_initialized) return;  // 防止重复初始化泄漏内存

    // 释放上次初始化资源（如重复 begin）
    delete _adc1; _adc1 = nullptr;
    delete _adc2; _adc2 = nullptr;
    delete _adcWire; _adcWire = nullptr;

    _adcWire = new TwoWire(1);
    _adcWire->begin(I2C_ADC_SDA, I2C_ADC_SCL, 400000);

    _adc1 = new Adafruit_ADS1115();  // 0x49 — SEN3 (per README U1)
    if (!_adc1->begin(0x49, _adcWire))
    {
        delete _adc1; _adc1 = nullptr;
    }

    _adc2 = new Adafruit_ADS1115();  // 0x48 — SEN1, SEN2 (per README U2)
    if (!_adc2->begin(0x48, _adcWire))
    {
        delete _adc2; _adc2 = nullptr;
    }

    if (!_adc1 && !_adc2)
    {
        delete _adcWire; _adcWire = nullptr;
        return;
    }

    if (_adc1) { _adc1->setGain(ADC_GAIN); _adc1->setDataRate(RATE_ADS1115_860SPS); }
    if (_adc2) { _adc2->setGain(ADC_GAIN); _adc2->setDataRate(RATE_ADS1115_860SPS); }
    _initialized = true;
}

bool Sensor::isConnected()
{
    return _initialized;
}

void Sensor::readAllFields(float (&fields)[3])
{
    if (!_initialized)
    {
        fields[0] = 0.0f;
        fields[1] = 0.0f;
        fields[2] = 0.0f;
        return;
    }

    // SEN1: ADC2 U2 (0x48), A0-A1 diff  → mux=0b00
    // SEN2: ADC2 U2 (0x48), A2-A3 diff  → mux=0b11
    // SEN3: ADC1 U1 (0x49), A0-A1 diff  → mux=0b00
    //
    // ADS1115 differential mux values:
    //   DIFF_0_1 = 0b00 (AIN0 - AIN1)
    //   DIFF_2_3 = 0b11 (AIN2 - AIN3)

    fields[0] = _readOneSensor(_adc2, 0x00);  // SEN1
    fields[1] = _readOneSensor(_adc2, 0x03);  // SEN2
    fields[2] = _readOneSensor(_adc1, 0x00);  // SEN3
}

float Sensor::_readOneSensor(Adafruit_ADS1115 *adc, uint8_t mux)
{
    if (!adc) return 0.0f;

    int16_t raw;
    if (mux == 0x03)
        raw = adc->readADC_Differential_2_3();  // SEN2: A2-A3 diff
    else
        raw = adc->readADC_Differential_0_1();  // SEN1/SEN3: A0-A1 diff

    float voltage = (float)raw * (ADC_FSR_VOLTAGE / ADC_MAX_RAW);
    return (voltage * 1000.0f) / TMR_SENSITIVITY;
}
