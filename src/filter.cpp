// 滑动窗口均值滤波实现：减旧值/加新值维护 _sum，按已填充样本数取均值。
// 关闭时直通原值；重新使能或改窗口大小时清空窗口数据（不清窗口大小本身）。
#include "filter.h"

Filter filter;    // 主通道(BZ)
Filter filterBx;  // 新通道(BX):窗口/开关与主滤波器在写入点同步

void Filter::begin()
{
    _index = 0;
    _count = 0;
    _sum = 0.0f;
    _filteredValue = 0.0f;
    _enabled = true;
    // 注意:不重置 _activeWindowSize —— setWindowSize() 会先赋值再调 begin() 清空窗口数据,
    // 若此处重置窗口大小,defect 模式(窗口3)切换会被静默覆盖回默认值

    for (uint8_t i = 0; i < FILTER_WINDOW_MAX; i++)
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

    _index = (_index + 1) % _activeWindowSize;

    if (_count < _activeWindowSize)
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

void Filter::setWindowSize(uint8_t size)
{
    if (size < 1) size = 1;
    if (size > FILTER_WINDOW_MAX) size = FILTER_WINDOW_MAX;
    if (size == _activeWindowSize) return;
    _activeWindowSize = size;
    begin();  // 重置窗口，避免旧尺寸数据污染新窗口
}
