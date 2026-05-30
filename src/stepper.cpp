#include "stepper.h"

Stepper::Stepper(uint8_t enPin, uint8_t stepPin, uint8_t dirPin, uint8_t ledcChannel)
    : _enPin(enPin)
    , _stepPin(stepPin)
    , _dirPin(dirPin)
    , _ledcChannel(ledcChannel)
    , _enabled(false)
    , _moving(false)
    , _ramping(false)
    , _decelZoneSteps(0)
    , _currentPos(0)
    , _targetPos(0)
    , _direction(1)
    , _freqHz(MOTOR_DEFAULT_FREQ_HZ)
    , _actualFreqHz(MOTOR_DEFAULT_FREQ_HZ)
    , _lastUpdateUs(0)
    , _rampStartUs(0)
{
}

void Stepper::begin()
{
    pinMode(_enPin, OUTPUT);
    pinMode(_dirPin, OUTPUT);
    pinMode(_stepPin, OUTPUT);

    digitalWrite(_enPin, LOW);
    digitalWrite(_dirPin, LOW);
    digitalWrite(_stepPin, LOW);

    if (_ledcChannel < 8)
    {
        ledcSetup(_ledcChannel, MOTOR_DEFAULT_FREQ_HZ, MOTOR_LEDC_RESOLUTION);
        ledcWrite(_ledcChannel, 0);
        ledcAttachPin(_stepPin, _ledcChannel);
    }
}

void Stepper::enable()
{
    digitalWrite(_enPin, HIGH);
    _enabled = true;
}

void Stepper::disable()
{
    _stopPWM();
    _moving = false;
    digitalWrite(_enPin, LOW);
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
    _actualFreqHz = freqHz;

    ledcChangeFrequency(_ledcChannel, (uint32_t)freqHz, MOTOR_LEDC_RESOLUTION);
}

void Stepper::stop()
{
    _stopPWM();
    _moving = false;
    _ramping = false;
}

void Stepper::moveTo(long targetSteps)
{
    if (!_enabled) return;

    if (targetSteps > _currentPos)
    {
        if (_direction < 0) { _stopPWM(); delayMicroseconds(800); }
        setDirection(true);
    }
    else if (targetSteps < _currentPos)
    {
        if (_direction > 0) { _stopPWM(); delayMicroseconds(800); }
        setDirection(false);
    }
    else
        return;

    _targetPos = targetSteps;
    _moving = true;
    _ramping = true;
    _rampStartUs = micros();

    // 减速区不能超过总行程一半，避免短行程时减速区过大
    long totalDist = abs(_targetPos - _currentPos);
    _decelZoneSteps = MOTOR_DECEL_ZONE_STEPS;
    if (_decelZoneSteps > totalDist / 2)
        _decelZoneSteps = totalDist / 2;

    _actualFreqHz = MOTOR_ACCEL_START_HZ;
    ledcChangeFrequency(_ledcChannel, MOTOR_ACCEL_START_HZ, MOTOR_LEDC_RESOLUTION);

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

    // 加速阶段：按时间线性提升频率
    if (_ramping)
    {
        unsigned long rampElapsed = nowUs - _rampStartUs;
        unsigned long rampUs = (unsigned long)MOTOR_ACCEL_RAMP_MS * 1000;

        if (rampElapsed >= rampUs || _freqHz <= MOTOR_ACCEL_START_HZ)
        {
            _ramping = false;
            _actualFreqHz = _freqHz;
            ledcChangeFrequency(_ledcChannel, (uint32_t)_freqHz, MOTOR_LEDC_RESOLUTION);
        }
        else
        {
            float ratio = (float)rampElapsed / (float)rampUs;
            _actualFreqHz = MOTOR_ACCEL_START_HZ + (_freqHz - MOTOR_ACCEL_START_HZ) * ratio;
            ledcChangeFrequency(_ledcChannel, (uint32_t)_actualFreqHz, MOTOR_LEDC_RESOLUTION);
        }
    }

    // 减速阶段：距目标不足减速区时，按剩余距离线性降频
    if (!_ramping)
    {
        long remaining = abs(_targetPos - _currentPos);
        if (remaining <= _decelZoneSteps && _decelZoneSteps > 0)
        {
            float ratio = (float)remaining / (float)_decelZoneSteps;
            _actualFreqHz = MOTOR_ACCEL_START_HZ + (_freqHz - MOTOR_ACCEL_START_HZ) * ratio;
            if (_actualFreqHz < MOTOR_ACCEL_START_HZ)
                _actualFreqHz = MOTOR_ACCEL_START_HZ;
            ledcChangeFrequency(_ledcChannel, (uint32_t)_actualFreqHz, MOTOR_LEDC_RESOLUTION);
        }
    }

    unsigned long elapsedUs = nowUs - _lastUpdateUs;
    _lastUpdateUs = nowUs;

    long stepsTaken = (long)(_actualFreqHz * elapsedUs / 1000000.0f);

    // 防止过冲：即将到达目标时限制步数不超过剩余距离
    long remaining = abs(_targetPos - _currentPos);
    if (stepsTaken > remaining)
        stepsTaken = remaining;

    _currentPos += stepsTaken * _direction;

    if (_direction > 0 && _currentPos >= _targetPos)
    {
        _currentPos = _targetPos;
        _stopPWM();
        _moving = false;
        _ramping = false;
    }
    else if (_direction < 0 && _currentPos <= _targetPos)
    {
        _currentPos = _targetPos;
        _stopPWM();
        _moving = false;
        _ramping = false;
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
