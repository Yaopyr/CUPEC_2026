// ADS1115 双通道差分读取实现：mux 2_3 = 逻辑 BZ(VOUT2)，mux 0_1 = 逻辑 BX(VOUT1)。
// 差分转换自实现带 10ms 截止时间，避免 I2C 断线时库函数永久卡死；失败置未初始化交给主循环重连。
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
    // 用带截止时间的 _readDiff:库自带的 readADC_Differential_* 在 I2C 断线时
    // 会在 while(!conversionComplete()) 里永久卡死。
    // 顺手把码值记进 _lastRaw:饱和告警要用"另一路"的最新读数分流"芯片级/输入级"故障,
    // 不记的话首次告警可能打出未采样的初值 0(看起来像正常读数,会误判)。
    // ⚠ _lastRaw 的下标是逻辑角色(0=BZ, 1=BX),不是 AIN 编号:
    //    现场实测 VOUT1(AIN0/1) 接的是 BX(切向),VOUT2(AIN2/3) 接的是 BZ(法向)。
    int16_t rawBz, rawBx;
    if (!_readDiff(rawBz, ADS1X15_REG_CONFIG_MUX_DIFF_2_3) ||   // 逻辑 BZ = VOUT2
        !_readDiff(rawBx, ADS1X15_REG_CONFIG_MUX_DIFF_0_1))     // 逻辑 BX = VOUT1
    {
        _cleanup();
        _lastRetryMs = millis();
        return;
    }
    _lastRaw[0] = rawBz;
    _lastRaw[1] = rawBx;
    _initialized = true;
    _lastRetryMs = 0;
}

float Sensor::readRawDifferentialVoltage(uint8_t ch)
{
    // 未初始化或掉线→返回NAN，避免静默输出0 Gs误导用户
    if (!_initialized) return NAN;

    // 角色归一化:非法 ch 按 BZ 角色处理(与旧行为一致),同时保证下面数组索引不越界。
    // idx 是逻辑角色索引(0=BZ, 1=BX),不是 ADS1115 的 AIN 通道号。
    const uint8_t idx = (ch == SENSOR_CH_BX) ? 1u : 0u;

    // 两个 TMR 共用 0x48,靠 mux 切换轮流读取。
    // 现场实测接线与早期标注相反:
    //   逻辑 BZ(法向) = VOUT2 = AIN2/AIN3 → 差分 2_3
    //   逻辑 BX(切向) = VOUT1 = AIN0/AIN1 → 差分 0_1
    // 下游(灵敏度选择/饱和告警/_lastRaw)全部按逻辑角色索引,所以只交换这里的读取,
    // 不要把 SENSOR_CH_B/_BX 的数值对调 —— 那只会对调角色 ID,物理读取反而不变。
    int16_t raw;
    if (!_readDiff(raw, idx ? ADS1X15_REG_CONFIG_MUX_DIFF_0_1
                            : ADS1X15_REG_CONFIG_MUX_DIFF_2_3))
    {
        // 读取超时:I2C 可能已断。标记未连接,让主循环 1s 探测/5s 重连接手;
        // 本次返回 NAN,数据行如实输出 ERR/nan,而不是卡死主循环。
        _initialized = false;
        return NAN;
    }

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

    // GAIN_TWO 满量程 ±2.048V（config.h 中 ADC_GAIN 可调，需同步修改 FSR）
    // 16位有符号ADC, 双极模式有效码值数为 2^15 = 32768
    float voltage = raw * (ADC_FSR_VOLTAGE / 32768.0f);
    return voltage;
}

// 带截止时间的差分转换读取。
// 库自带的 readADC_Differential_* 内部是 while (!conversionComplete());
// I2C 断线时 readRegister 返回的 buffer[0] 仍是寄存器号 0x01(bit15 恒 0),
// 循环永不退出 —— 主循环会永久卡死,1s 一次的 checkConnection 也没机会跑。
// 这里改用库的 startADCReading/conversionComplete/getLastConversionResults 自己轮询,
// 超时返回 false,由上层置 _initialized=false 走进现有重连路径。
bool Sensor::_readDiff(int16_t& raw, uint16_t mux)
{
    if (!_ads) return false;

    _ads->startADCReading(mux, false);
    const unsigned long start = millis();
    while (!_ads->conversionComplete())
    {
        if (millis() - start >= 10) return false;  // 475SPS 单次转换约 2.1ms,10ms 足够
        delayMicroseconds(100);
    }
    raw = _ads->getLastConversionResults();
    return true;
}

float Sensor::readMagneticField(uint8_t ch)
{
    float diffVoltage = readRawDifferentialVoltage(ch);
    if (isnan(diffVoltage)) return NAN;  // 传播错误状态

    // 零磁场时VOUT≈VREF，差分电压接近零
    // 差分电压(mV) / 灵敏度(mV/Gs) = 磁场(Gs);两通道灵敏度独立标定。
    // 灵敏度按逻辑角色选取:交换物理读取后,B 对应 VOUT2 探头、BX 对应 VOUT1 探头,
    // 若两颗探头分别标定过,标定值要跟着各自物理探头走(不能只按旧的角色名沿用)。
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
