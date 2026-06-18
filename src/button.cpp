#include "button.h"

static const unsigned long DEBOUNCE_DELAY_MS = 50;

void Button::begin()
{
    pinMode(_pin, INPUT_PULLUP);
    _lastState = HIGH;
    _currentState = HIGH;
    _toggleFlag = false;
    _lastDebounceTime = 0;
}

void Button::update()
{
    bool reading = digitalRead(_pin);

    if (reading != _lastState)
    {
        _lastDebounceTime = millis();
    }

    if ((millis() - _lastDebounceTime) > DEBOUNCE_DELAY_MS)
    {
        if (reading != _currentState)
        {
            _currentState = reading;
            if (_currentState == LOW)  // 下降沿
            {
                _toggleFlag = true;
            }
        }
    }

    _lastState = reading;
}

bool Button::consumeToggle()
{
    if (_toggleFlag)
    {
        _toggleFlag = false;
        return true;
    }
    return false;
}
