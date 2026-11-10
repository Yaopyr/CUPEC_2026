// 滑动窗口均值滤波器（O(1) 更新），BZ/BX 各一个独立实例。
// 窗口大小可在 1..FILTER_WINDOW_MAX 间运行期调整；begin() 不清窗口大小，只有 setWindowSize() 改它。
#ifndef FILTER_H
#define FILTER_H

#include "config.h"

class Filter
{
public:
    void begin();
    float update(float rawValue);
    void setEnabled(bool enabled);
    bool isEnabled() const;
    float getFilteredValue() const;

    void setWindowSize(uint8_t size);
    uint8_t getWindowSize() const { return _activeWindowSize; }

private:
    float _window[FILTER_WINDOW_MAX];
    uint8_t _index;
    uint8_t _count;
    uint8_t _activeWindowSize = FILTER_WINDOW_SIZE;  // 默认窗口;begin() 不重置,仅 setWindowSize 修改
    float _sum;
    float _filteredValue;
    bool _enabled;
};

extern Filter filter;    // 主通道(BZ)
extern Filter filterBx;  // 新通道(BX):参数与主滤波器同步(按钮/defect 命令处同时设置)

#endif
