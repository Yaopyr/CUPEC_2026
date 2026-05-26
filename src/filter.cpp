#include "filter.h"

Filter filter;

void Filter::begin()
{
    _index = 0;
    _count = 0;
    _sum = 0.0f;
    _filteredValue = 0.0f;
    _enabled = true;

    for (uint8_t i = 0; i < FILTER_WINDOW_SIZE; i++)
    {
        _window[i] = 0.0f;
    }
}

float Filter::update(float rawValue)
{
    if (!_enabled)
    {
        _filteredValue = rawValue;
        return rawValue;
    }

    // 滑动窗口均值滤波，O(1)时间复杂度，对实时性影响极低
    _sum -= _window[_index];
    _window[_index] = rawValue;
    _sum += rawValue;

    _index = (_index + 1) % FILTER_WINDOW_SIZE;

    if (_count < FILTER_WINDOW_SIZE)
    {
        _count++;
    }

    _filteredValue = _sum / (float)_count;
    return _filteredValue;
}

void Filter::setEnabled(bool enabled)
{
    if (enabled && !_enabled)
    {
        // 重新使能时清空窗口避免旧数据干扰
        begin();
    }
    _enabled = enabled;
}

bool Filter::isEnabled() const
{
    return _enabled;
}

float Filter::getFilteredValue() const
{
    return _filteredValue;
}
