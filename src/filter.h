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

private:
    float _window[FILTER_WINDOW_SIZE];
    uint8_t _index;
    uint8_t _count;
    float _sum;
    float _filteredValue;
    bool _enabled;
};

extern Filter filter;

#endif
