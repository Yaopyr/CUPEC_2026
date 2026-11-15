#include "filter.h"

Filter::Filter()
    : _ringIdx(0)
    , _ringCount(0)
    , _prevOutput(0.0f)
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
    _ringIdx = 0;
    _ringCount = 0;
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
        _ringBuf[0] = raw;
        _ringIdx = 0;
        _ringCount = 1;
        return raw;
    }

    // 写入环形缓冲区
    _ringIdx = (_ringIdx + 1) % RING_SIZE;
    _ringBuf[_ringIdx] = raw;
    if (_ringCount < RING_SIZE) _ringCount++;

    // 窗口化 delta: 当前值 vs 窗口大小前的值
    // 缓冲区未满时退化为 per-sample delta 逻辑
    float windowDelta;
    if (_ringCount < RING_SIZE)
    {
        // 缓冲区未满 (<5s): 使用与前一个样本的差值
        int prevIdx = (_ringIdx - 1 + RING_SIZE) % RING_SIZE;
        windowDelta = raw - _ringBuf[prevIdx];
    }
    else
    {
        // 缓冲区已满: 使用与 5 秒前值的差值
        int oldestIdx = (_ringIdx + 1) % RING_SIZE;  // 下一个将被覆盖的位置 = 最旧的
        windowDelta = raw - _ringBuf[oldestIdx];
    }
    float absWindowDelta = (windowDelta >= 0.0f) ? windowDelta : -windowDelta;

    if (_inSpike)
    {
        // 已在尖峰直通模式：窗口内累积变化低于滞回阈值才退出
        if (absWindowDelta < _hystLow)
        {
            _inSpike = false;
        }
        _prevOutput = raw;  // 直通输出
    }
    else
    {
        if (absWindowDelta < _deadzone)
        {
            // 噪声波动：输出锁定不变
        }
        else if (absWindowDelta > _spikeThreshold)
        {
            // 窗口内累积变化超过阈值：进入尖峰直通，完整保留缺陷峰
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
