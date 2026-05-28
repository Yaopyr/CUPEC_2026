#include "stepper.h"

Stepper::Stepper(uint8_t enPin, uint8_t stepPin, uint8_t dirPin, uint8_t ledcChannel)
    : _enPin(enPin)
    , _stepPin(stepPin)
    , _dirPin(dirPin)
    , _ledcChannel(ledcChannel)
    , _enabled(false)
    , _moving(false)
    , _currentPos(0)
    , _targetPos(0)
    , _direction(1)
    , _freqHz(MOTOR_DEFAULT_FREQ_HZ)
    , _lastUpdateUs(0)
{
}

void Stepper::begin()
{
    pinMode(_enPin, OUTPUT);
    pinMode(_dirPin, OUTPUT);
    pinMode(_stepPin, OUTPUT);

    digitalWrite(_enPin, HIGH);
    digitalWrite(_dirPin, LOW);
    digitalWrite(_stepPin, LOW);

    if (_ledcChannel < 8)
    {
        ledcSetup(_ledcChannel, MOTOR_DEFAULT_FREQ_HZ, MOTOR_LEDC_RESOLUTION);
        ledcAttachPin(_stepPin, _ledcChannel);
    }

    ledcWrite(_ledcChannel, 0);
}

void Stepper::enable()
{
    digitalWrite(_enPin, LOW);
    _enabled = true;
}

void Stepper::disable()
{
    _stopPWM();
    _moving = false;
    digitalWrite(_enPin, HIGH);
    _enabled = false;
}

bool Stepper::isEnabled() const
{
    return _enabled;
}

void Stepper::setDirection(bool forward)
{
    _direction = forward ? 1 : -1;
    digitalWrite(_dirPin, forward ? HIGH : LOW);
}

void Stepper::setSpeed(float freqHz)
{
    if (freqHz < MOTOR_MIN_FREQ_HZ) freqHz = MOTOR_MIN_FREQ_HZ;
    if (freqHz > MOTOR_MAX_FREQ_HZ) freqHz = MOTOR_MAX_FREQ_HZ;
    _freqHz = freqHz;

    ledcChangeFrequency(_ledcChannel, (uint32_t)freqHz, MOTOR_LEDC_RESOLUTION);
}

void Stepper::stop()
{
    _stopPWM();
    _moving = false;
}

void Stepper::moveTo(long targetSteps)
{
    if (!_enabled) return;

    if (targetSteps > _currentPos)
    {
        setDirection(true);
    }
    else if (targetSteps < _currentPos)
    {
        setDirection(false);
    }
    else
    {
        return;
    }

    _targetPos = targetSteps;
    _moving = true;
    _startPWM();
}

void Stepper::moveRelative(long steps)
{
    moveTo(_currentPos + steps);
}

bool Stepper::isMoving() const
{
    return _moving;
}

void Stepper::update()
{
    if (!_moving) return;

    unsigned long nowUs = micros();
    unsigned long elapsedUs = nowUs - _lastUpdateUs;
    _lastUpdateUs = nowUs;

    long stepsTaken = (long)(_freqHz * elapsedUs / 1000000.0f);
    _currentPos += stepsTaken * _direction;

    if (_direction > 0 && _currentPos >= _targetPos)
    {
        _currentPos = _targetPos;
        _stopPWM();
        _moving = false;
    }
    else if (_direction < 0 && _currentPos <= _targetPos)
    {
        _currentPos = _targetPos;
        _stopPWM();
        _moving = false;
    }
}

long Stepper::getPosition() const
{
    return _currentPos;
}

void Stepper::setPosition(long pos)
{
    _currentPos = pos;
}

void Stepper::_startPWM()
{
    _lastUpdateUs = micros();
    ledcWrite(_ledcChannel, MOTOR_LEDC_DUTY_50);
}

void Stepper::_stopPWM()
{
    ledcWrite(_ledcChannel, 0);
}
