#ifndef STEPPER_H
#define STEPPER_H

#include "config.h"

class Stepper
{
public:
    Stepper(uint8_t enPin, uint8_t stepPin, uint8_t dirPin, uint8_t ledcChannel);

    void begin();
    void enable();
    void disable();
    bool isEnabled() const;

    void setDirection(bool forward);
    void setSpeed(float freqHz);
    void stop();

    void moveTo(long targetSteps);
    void moveRelative(long steps);
    bool isMoving() const;
    void update();

    long getPosition() const;
    void setPosition(long pos);

private:
    uint8_t _enPin, _stepPin, _dirPin, _ledcChannel;
    bool _enabled;
    bool _moving;
    long _currentPos;
    long _targetPos;
    long _direction;         // +1 或 -1
    float _freqHz;
    unsigned long _lastUpdateUs;

    void _startPWM();
    void _stopPWM();
};

#endif
