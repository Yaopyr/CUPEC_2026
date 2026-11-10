// 噪声/滤波开关按钮：GPIO4 上拉输入，50ms 消抖，按下(下降沿)只置一次 toggle 标志。
// consumeToggle() 取走并清除该标志，保证一次按下只触发一次切换。
#ifndef BUTTON_H
#define BUTTON_H

#include "config.h"

class Button
{
public:
    void begin();
    void update();
    bool consumeToggle();

private:
    bool _lastState;
    bool _currentState;
    bool _toggleFlag;
    unsigned long _lastDebounceTime;
};

extern Button noiseButton;

#endif
