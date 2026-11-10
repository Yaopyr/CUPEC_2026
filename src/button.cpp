// 按钮消抖与边沿检测实现：轮询 digitalRead，电平稳定 50ms 后更新状态，下降沿置 _toggleFlag。
#include "button.h"

Button noiseButton;

static const unsigned long DEBOUNCE_DELAY_MS = 50;

void Button::begin()
{
    pinMode(BTN_NOISE_TOGGLE, INPUT_PULLUP);
    _lastState = HIGH;
    _currentState = HIGH;
    _toggleFlag = false;
    _lastDebounceTime = 0;
}

void Button::update()
{
    bool reading = digitalRead(BTN_NOISE_TOGGLE);

    if (reading != _lastState)
    {
        _lastDebounceTime = millis();
    }

    if ((millis() - _lastDebounceTime) > DEBOUNCE_DELAY_MS)
    {
        if (reading != _currentState)
        {
            _currentState = reading;
            // 下降沿：按钮按下
            if (_currentState == LOW)
            {
                _toggleFlag = true;
            }
        }
    }

    _lastState = reading;
}

// 读取并清除toggle标志，确保每次按下只触发一次切换
bool Button::consumeToggle()
{
    if (_toggleFlag)
    {
        _toggleFlag = false;
        return true;
    }
    return false;
}
