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
