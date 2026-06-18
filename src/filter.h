#ifndef FILTER_H
#define FILTER_H

#include "config.h"

// O(1) 滑动窗口均值滤波
// 维护环形缓冲 + 累加和，每样本仅一次减法、一次加法、一次除法
class Filter
{
public:
    Filter();

    void begin();
    float update(float raw);
    float getFilteredValue() const;
    void setEnabled(bool enabled);
    bool isEnabled() const;

private:
    float _buffer[FILTER_WINDOW_SIZE];
    int _index;
    int _count;
    float _sum;
    float _filtered;
    bool _enabled;
};

#endif
