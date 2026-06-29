#include "filter.h"

Filter::Filter()
    : _prevOutput(0.0f)
    , _inSpike(false)
    , _deadzone(FILTER_DEADZONE_GS)
    , _spikeThreshold(FILTER_SPIKE_THRESHOLD_GS)
    , _hystLow(FILTER_HYST_LOW)
    , _alpha(FILTER_EMA_ALPHA)
    , _enabled(true)
    , _initialized(false)
{
}

void Filter::begin()
{
    _prevOutput = 0.0f;
    _inSpike = false;
    _enabled = true;
    _initialized = false;
    _deadzone = FILTER_DEADZONE_GS;
    _spikeThreshold = FILTER_SPIKE_THRESHOLD_GS;
    _hystLow = FILTER_HYST_LOW;
    _alpha = FILTER_EMA_ALPHA;
}

float Filter::update(float raw)
{
    if (!_enabled)
    {
        _prevOutput = raw;
        return raw;
    }

    // 首样本直接初始化，避免冷启动跳变
    if (!_initialized)
    {
        _prevOutput = raw;
        _initialized = true;
        _inSpike = false;
        return raw;
    }

    float delta = raw - _prevOutput;
    float absDelta = (delta >= 0.0f) ? delta : -delta;

    if (_inSpike)
    {
        // 已在尖峰直通模式：下降至滞回低阈值以下才退出
        if (absDelta < _hystLow)
        {
            _inSpike = false;
        }
        _prevOutput = raw;  // 直通输出
    }
    else
    {
        if (absDelta < _deadzone)
        {
            // 噪声波动：输出锁定不变，OLED 零跳动
        }
        else if (absDelta > _spikeThreshold)
        {
            // 陡峭跳变：进入尖峰直通，完整保留缺陷峰
            _inSpike = true;
            _prevOutput = raw;
        }
        else
        {
            // 过渡带：EMA 平滑跟随基线漂移
            _prevOutput = _alpha * raw + (1.0f - _alpha) * _prevOutput;
        }
    }

    return _prevOutput;
}

float Filter::getFilteredValue() const
{
    return _prevOutput;
}

void Filter::setEnabled(bool enabled)
{
    if (enabled && !_enabled)
    {
        // 重新使能时清空历史
        _initialized = false;
    }
    _enabled = enabled;
}

bool Filter::isEnabled() const
{
    return _enabled;
}

void Filter::setDeadzone(float gs)
{
    if (gs >= 0.0f) _deadzone = gs;  // 允许 gs=0 完全关闭死区
}

void Filter::setSpikeThreshold(float gs)
{
    if (gs > 0.0f)
    {
        _spikeThreshold = gs;
        // 滞回退出阈值为尖峰阈值的 60%
        _hystLow = gs * 0.6f;
    }
}

void Filter::setAlpha(float alpha)
{
    if (alpha > 0.0f && alpha <= 1.0f) _alpha = alpha;
}
