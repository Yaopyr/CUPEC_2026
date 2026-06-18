#ifndef BUTTON_H
#define BUTTON_H

#include <Arduino.h>

class Button
{
public:
    Button(uint8_t pin) : _pin(pin), _lastState(HIGH), _currentState(HIGH),
                          _toggleFlag(false), _lastDebounceTime(0) {}

    void begin();
    void update();
    bool consumeToggle();
    bool wasPressed() { return consumeToggle(); }  // 别名

private:
    uint8_t _pin;
    bool _lastState;
    bool _currentState;
    bool _toggleFlag;
    unsigned long _lastDebounceTime;
};

#endif
