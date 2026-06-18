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

    _adc1 = new Adafruit_ADS1115();  // 0x48 — SEN3
    if (!_adc1->begin(0x48, _adcWire))
    {
        delete _adc1; _adc1 = nullptr;
    }

    _adc2 = new Adafruit_ADS1115();  // 0x49 — SEN1, SEN2
    if (!_adc2->begin(0x49, _adcWire))
    {
        delete _adc2; _adc2 = nullptr;
    }

    if (!_adc1 && !_adc2)
    {
        delete _adcWire; _adcWire = nullptr;
        return;
    }

    if (_adc1) _adc1->setGain(ADC_GAIN);
    if (_adc2) _adc2->setGain(ADC_GAIN);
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

    // SEN1: ADC_U2 (0x49), AIN0-AIN1  → mux=0b00
    // SEN2: ADC_U2 (0x49), AIN2-AIN3  → mux=0b11
    // SEN3: ADC_U1 (0x48), AIN0-AIN1  → mux=0b00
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

    int16_t raw = adc->readADC_Differential_0_1();  // default for 0x00 mux

    if (mux == 0x03)
    {
        // ADS1115 differential AIN2-AIN3: set MUX bits in config register
        // Register 0x01 (Config): bits [14:12] = MUX
        // 0b100 = AIN2 - AIN3
        adc->setGain(ADC_GAIN);  // resets config; then override MUX for DIFF_2_3
        // Direct register write approach:
        _adcWire->beginTransmission((uint8_t)0x49);
        _adcWire->write(0x01);  // Config register
        uint16_t cfg = 0x4383;  // GAIN_FOUR(±1.024V), 860 SPS, DIFF_0_1
        // Override MUX to DIFF_2_3
        cfg = (cfg & 0x8FFF) | 0x3000; // MUX = 0b011 (actually for ADS1115: DIFF_2_3 is 0b011=0x3)
        // Actually ADS1115 _DIFF_2_3 is 0x3 (AIN2-AIN3), _DIFF_0_1 is 0x0
        // The config register bits [14:12]: 000=AIN0-AIN1, 011=AIN2-AIN3
        _adcWire->write((uint8_t)(cfg >> 8));
        _adcWire->write((uint8_t)(cfg & 0xFF));
        _adcWire->endTransmission();
        delayMicroseconds(50);

        // Trigger single-shot read from conversion register (0x00)
        _adcWire->beginTransmission((uint8_t)0x49);
        _adcWire->write(0x00);
        _adcWire->endTransmission();
        _adcWire->requestFrom((uint8_t)0x49, (uint8_t)2);
        if (_adcWire->available() == 2)
        {
            raw = ((int16_t)_adcWire->read() << 8) | _adcWire->read();
        }
    }

    float voltage = (float)raw * (ADC_FSR_VOLTAGE / ADC_MAX_RAW);
    return (voltage * 1000.0f) / TMR_SENSITIVITY;
}
