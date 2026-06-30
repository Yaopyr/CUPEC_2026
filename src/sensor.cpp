#include "sensor.h"

Sensor sensor;

void Sensor::begin()
{
    if (_initialized) return;  // 防止重复初始化泄漏内存

    // ADS1115使用独立的I2C总线（Wire1）：GPIO9=SDA, GPIO10=SCL
    // 与OLED的I2C总线（Wire）分开，避免冲突
    _adcWire = new TwoWire(1);
    _adcWire->begin(I2C_ADC_SDA, I2C_ADC_SCL, 400000);

    _ads = new Adafruit_ADS1115();
    if (!_ads->begin(ADC_USED_ADDR, _adcWire))
    {
        delete _ads;
        _ads = nullptr;
        delete _adcWire;
        _adcWire = nullptr;
        return;
    }

    _ads->setGain(ADC_GAIN);

    // 读一次数据确认连接正常
    _ads->readADC_Differential_0_1();
    _initialized = true;
}

float Sensor::readRawDifferentialVoltage()
{
    // 未初始化或掉线→返回NAN，避免静默输出0 Gs误导用户
    if (!_initialized) return NAN;

    // 差分读取AIN0-AIN1，对应TMR265x的VOUT3-VREF3
    int16_t raw = _ads->readADC_Differential_0_1();

    // 检测饱和（接近满量程 ±32767 时线性度下降）
    if (raw >= 32700 || raw <= -32700)
    {
        Serial.print(F("WARNING: ADS1115 saturation (raw="));
        Serial.print(raw);
        Serial.println(F(")"));
        return NAN;  // 饱和读数标记为无效，避免线性换算引入更大误差
    }

    // GAIN_FOUR 满量程 ±1.024V（config.h 中 ADC_GAIN 可调，需同步修改 FSR）
    // 16位有符号ADC, 双极模式有效码值数为 2^15 = 32768
    float voltage = raw * (ADC_FSR_VOLTAGE / 32768.0f);
    return voltage;
}

float Sensor::readMagneticField()
{
    float diffVoltage = readRawDifferentialVoltage();
    if (isnan(diffVoltage)) return NAN;  // 传播错误状态

    // 零磁场时VOUT≈VREF，差分电压接近零
    // 差分电压(mV) / 灵敏度(mV/Gs) = 磁场(Gs)
    float fieldGs = (diffVoltage * 1000.0f) / TMR_SENSITIVITY;

    return fieldGs;
}

bool Sensor::isConnected()
{
    return _initialized;
}
