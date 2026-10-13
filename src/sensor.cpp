#include "sensor.h"

Sensor sensor;

void Sensor::begin()
{
    if (_initialized) return;  // 防止重复初始化泄漏内存

    // 重连节流：两次 begin() 之间至少间隔 5 秒，避免硬件故障时 busy-loop
    unsigned long now = millis();
    if (_lastRetryMs > 0 && now - _lastRetryMs < 5000) return;
    _lastRetryMs = now;

    // 重连路径：先释放上次可能残留的硬件对象
    _cleanup();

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
        _lastRetryMs = millis();
        return;
    }

    _ads->setGain(ADC_GAIN);
    // 双通道交替采样:升到 475SPS(每次转换≈2.1ms),两读一轮≈4.8ms → 每通道≈200Hz。
    // 库默认 128SPS(7.8ms/次)会让每通道只剩约 60Hz
    _ads->setDataRate(RATE_ADS1115_475SPS);

    // 两通道各热身读一次(切换 mux 后首帧最不稳定,丢弃),同时确认连接正常。
    // 顺手把码值记进 _lastRaw:饱和告警要用"另一路"的最新读数分流"芯片级/输入级"故障,
    // 不记的话首次告警可能打出未采样的初值 0(看起来像正常读数,会误判)
    _lastRaw[0] = _ads->readADC_Differential_0_1();
    _lastRaw[1] = _ads->readADC_Differential_2_3();
    _initialized = true;
    _lastRetryMs = 0;
}

float Sensor::readRawDifferentialVoltage(uint8_t ch)
{
    // 未初始化或掉线→返回NAN，避免静默输出0 Gs误导用户
    if (!_initialized) return NAN;

    // 通道归一化:非法 ch 按通道0处理(与旧行为一致),同时保证下面数组索引不越界
    const uint8_t idx = (ch == SENSOR_CH_BX) ? 1u : 0u;

    // 两个 TMR 共用 0x48,靠 mux 切换轮流读取:
    //   通道0 = AIN0/AIN1 = VOUT1(主 BZ);通道1 = AIN2/AIN3 = VOUT2(新 BX)
    int16_t raw = idx ? _ads->readADC_Differential_2_3()
                      : _ads->readADC_Differential_0_1();

    // 每次读出处无条件记录(含饱和值):"另一路"的读数必须是最新的,才能作为故障分流判据
    _lastRaw[idx] = raw;

    // 检测饱和（接近满量程时线性度下降，阈值 ±32700 留安全余量）
    if (raw >= 32700 || raw <= -32700)
    {
        // 节流:同通道首次立即打印(带定位提示),之后最短 ADC_SAT_WARN_INTERVAL_MS 一条。
        // 判"首次"用 _satWarned 而不是 "_lastSatWarnMs == 0":后者会把上电最初 2s 内的
        // 首次告警当成"刚打过"而吞掉,而首次告警是唯一带排查提示的那条
        const unsigned long now = millis();
        if (!_satWarned[idx] || (now - _lastSatWarnMs[idx]) >= ADC_SAT_WARN_INTERVAL_MS)
        {
            const uint8_t other = (uint8_t)(idx ^ 1u);  // 另一条路(0↔1)
            if (!_satWarned[idx])
            {
                _satWarned[idx] = true;
                // 首次携带"另一路"最新码值:两路同时满幅→芯片/共地级故障;
                // 只有本路满幅→本路探头输入级故障(接线/供电/探头本体),一条日志即可分流
                Serial.printf("WARNING: ADS1115 saturation ch=%u/%s raw=%d (另一路 ch=%u raw=%d) — 首次告警:探头远离样品仍持续饱和→查该路探头接线/供电;另一路读数正常即芯片与 I2C 正常\n",
                              (unsigned)idx, idx ? "BX" : "BZ", (int)raw,
                              (unsigned)other, (int)_lastRaw[other]);
                Serial0.printf("WARNING: ADS1115 saturation ch=%u/%s raw=%d (另一路 ch=%u raw=%d) — 首次告警:探头远离样品仍持续饱和→查该路探头接线/供电;另一路读数正常即芯片与 I2C 正常\n",
                               (unsigned)idx, idx ? "BX" : "BZ", (int)raw,
                               (unsigned)other, (int)_lastRaw[other]);
            }
            else
            {
                Serial.printf("WARNING: ADS1115 saturation ch=%u/%s raw=%d — 持续告警(每%lus最多1条)\n",
                              (unsigned)idx, idx ? "BX" : "BZ", (int)raw,
                              (unsigned long)(ADC_SAT_WARN_INTERVAL_MS / 1000));
                Serial0.printf("WARNING: ADS1115 saturation ch=%u/%s raw=%d — 持续告警(每%lus最多1条)\n",
                               (unsigned)idx, idx ? "BX" : "BZ", (int)raw,
                               (unsigned long)(ADC_SAT_WARN_INTERVAL_MS / 1000));
            }
            _lastSatWarnMs[idx] = now;
        }
        return NAN;  // 饱和读数标记为无效，避免线性换算引入更大误差
    }

    // GAIN_FOUR 满量程 ±1.024V（config.h 中 ADC_GAIN 可调，需同步修改 FSR）
    // 16位有符号ADC, 双极模式有效码值数为 2^15 = 32768
    float voltage = raw * (ADC_FSR_VOLTAGE / 32768.0f);
    return voltage;
}

float Sensor::readMagneticField(uint8_t ch)
{
    float diffVoltage = readRawDifferentialVoltage(ch);
    if (isnan(diffVoltage)) return NAN;  // 传播错误状态

    // 零磁场时VOUT≈VREF，差分电压接近零
    // 差分电压(mV) / 灵敏度(mV/Gs) = 磁场(Gs);两通道灵敏度独立标定
    float sens = (ch == SENSOR_CH_BX) ? TMR_SENSITIVITY_BX : TMR_SENSITIVITY_B;
    float fieldGs = (diffVoltage * 1000.0f) / sens;

    return fieldGs;
}

bool Sensor::isConnected()
{
    return _initialized;
}

void Sensor::checkConnection()
{
    // 仅已初始化状态需要探测；未初始化时由 loop() → begin() 尝试重连
    if (!_initialized || !_adcWire) return;

    unsigned long now = millis();
    // I2C 探测节流：每 1000ms 最多一次
    if (now - _lastProbeMs < 1000) return;
    _lastProbeMs = now;

    if (!_probeI2C())
    {
        _initialized = false;
        _cleanup();
    }
}

bool Sensor::_probeI2C()
{
    // 零长度 I2C 写操作：仅发送地址字节检测设备 ACK，不传输数据
    _adcWire->beginTransmission(ADC_USED_ADDR);
    return _adcWire->endTransmission() == 0;
}

void Sensor::_cleanup()
{
    if (_ads)
    {
        delete _ads;
        _ads = nullptr;
    }
    if (_adcWire)
    {
        delete _adcWire;
        _adcWire = nullptr;
    }
}
