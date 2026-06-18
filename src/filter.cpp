#include "filter.h"

Filter::Filter()
    : _index(0)
    , _count(0)
    , _sum(0.0f)
    , _filtered(0.0f)
    , _enabled(true)
{
}

void Filter::begin()
{
    for (int i = 0; i < FILTER_WINDOW_SIZE; i++)
        _buffer[i] = 0.0f;
    _index = 0;
    _count = 0;
    _sum = 0.0f;
    _filtered = 0.0f;
    _enabled = true;
}

float Filter::update(float raw)
{
    if (!_enabled)
    {
        _filtered = raw;
        return raw;
    }

    // O(1): 减去最旧值, 加入新值, 平均
    if (_count == FILTER_WINDOW_SIZE)
    {
        _sum -= _buffer[_index];
    }
    else
    {
        _count++;
    }

    _buffer[_index] = raw;
    _sum += raw;
    _index = (_index + 1) % FILTER_WINDOW_SIZE;

    _filtered = _sum / (float)_count;
    return _filtered;
}

float Filter::getFilteredValue() const
{
    return _filtered;
}

void Filter::setEnabled(bool enabled)
{
    _enabled = enabled;
    if (!enabled)
    {
        // 关闭时清空历史，避免开关滤波时数值跳变
        for (int i = 0; i < FILTER_WINDOW_SIZE; i++)
            _buffer[i] = _filtered;
        _sum = _filtered * FILTER_WINDOW_SIZE;
        _count = FILTER_WINDOW_SIZE;
    }
}

bool Filter::isEnabled() const
{
    return _enabled;
}
