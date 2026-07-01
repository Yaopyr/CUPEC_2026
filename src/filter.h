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
    uint8_t _activeWindowSize;
    float _sum;
    float _filteredValue;
    bool _enabled;
};

extern Filter filter;

#endif
