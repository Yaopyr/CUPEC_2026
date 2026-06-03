#include "stepper.h"

Stepper::Stepper(uint8_t enPin, uint8_t stepPin, uint8_t dirPin, uint8_t ledcChannel)
    : _enPin(enPin)
    , _stepPin(stepPin)
    , _dirPin(dirPin)
    , _ledcChannel(ledcChannel)
    , _enabled(false)
    , _moving(false)
    , _ramping(false)
    , _decelEnabled(false)
    , _dirInverted(false)
    , _dirSwitchPhase(DIR_SWITCH_NONE)
    , _decelZoneSteps(0)
    , _currentPos(0)
    , _targetPos(0)
    , _direction(1)
    , _dirSwitchTarget(0)
    , _freqHz(MOTOR_DEFAULT_FREQ_HZ)
    , _actualFreqHz(MOTOR_DEFAULT_FREQ_HZ)
    , _decelFromFreqHz(0)
    , _lastUpdateUs(0)
    , _rampStartUs(0)
    , _dirSwitchStartUs(0)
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
    _dirSwitchPhase = DIR_SWITCH_NONE;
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
    bool pinLevel = _dirInverted ? !forward : forward;
    digitalWrite(_dirPin, pinLevel ? HIGH : LOW);
}

void Stepper::invertDirection(bool inverted)
{
    _dirInverted = inverted;
}

void Stepper::setSpeed(float freqHz)
{
    _freqHz = _clampFreq(freqHz);
    _actualFreqHz = _freqHz;

    ledcChangeFrequency(_ledcChannel, (uint32_t)_freqHz, MOTOR_LEDC_RESOLUTION);
}

void Stepper::setDecelEnabled(bool enabled)
{
    _decelEnabled = enabled;
}

void Stepper::stop()
{
    _stopPWM();
    _moving = false;
    _ramping = false;
    _dirSwitchPhase = DIR_SWITCH_NONE;
}

void Stepper::moveTo(long targetSteps)
{
    if (!_enabled) return;

    if (targetSteps > _currentPos)
    {
        if (_direction < 0)
        {
            // 需要换向且正在运动
            if (_moving)
            {
                if (_decelEnabled)
                {
                    // S-Curve 降速缓冲
                    _dirSwitchTarget = targetSteps;
                    _dirSwitchPhase = DIR_SWITCH_RAMP_DOWN;
                    _decelFromFreqHz = _actualFreqHz;
                    _rampStartUs = micros();
                    return;
                }
                // 降速关闭：直接停机，延时后换向
                _stopPWM();
                delayMicroseconds(MOTOR_DIR_SWITCH_DELAY_US);
            }
            else
            {
                // 电机已停转：直接换向并等待机械振荡衰减
                _stopPWM();
                delayMicroseconds(MOTOR_DIR_SWITCH_DELAY_US);
            }
        }
        setDirection(true);
    }
    else if (targetSteps < _currentPos)
    {
        if (_direction > 0)
        {
            if (_moving)
            {
                if (_decelEnabled)
                {
                    _dirSwitchTarget = targetSteps;
                    _dirSwitchPhase = DIR_SWITCH_RAMP_DOWN;
                    _decelFromFreqHz = _actualFreqHz;
                    _rampStartUs = micros();
                    return;
                }
                _stopPWM();
                delayMicroseconds(MOTOR_DIR_SWITCH_DELAY_US);
            }
            else
            {
                _stopPWM();
                delayMicroseconds(MOTOR_DIR_SWITCH_DELAY_US);
            }
        }
        setDirection(false);
    }
    else
        return;

    _targetPos = targetSteps;
    _moving = true;
    _ramping = true;
    _rampStartUs = micros();

    // 减速区不能超过总行程一半，保证短行程仍有加速空间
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

    // === 方向切换阶段一：S-Curve 降速至最低频率 ===
    if (_dirSwitchPhase == DIR_SWITCH_RAMP_DOWN)
    {
        unsigned long elapsedUs = nowUs - _rampStartUs;
        unsigned long rampUs = (unsigned long)MOTOR_DECEL_RAMP_MS * 1000;

        // 降速完成或已在最低频率 → 停止 PWM，进入等待阶段
        if (elapsedUs >= rampUs || _decelFromFreqHz <= MOTOR_ACCEL_START_HZ)
        {
            _actualFreqHz = MOTOR_ACCEL_START_HZ;
            ledcChangeFrequency(_ledcChannel, (uint32_t)MOTOR_ACCEL_START_HZ, MOTOR_LEDC_RESOLUTION);
            _stopPWM();
            _dirSwitchStartUs = nowUs;
            _dirSwitchPhase = DIR_SWITCH_WAIT;
        }
        else
        {
            // ratio: 0→1 随时间推进，smoothstep(1-ratio) 从 1 平滑降至 0
            float ratio = (float)elapsedUs / (float)rampUs;
            float s = _smoothstep(1.0f - ratio);
            _actualFreqHz = MOTOR_ACCEL_START_HZ + (_decelFromFreqHz - MOTOR_ACCEL_START_HZ) * s;
            ledcChangeFrequency(_ledcChannel, (uint32_t)_actualFreqHz, MOTOR_LEDC_RESOLUTION);
        }

        // 降速期间仍需追踪当前方向上的位移
        unsigned long stepElapsed = nowUs - _lastUpdateUs;
        _lastUpdateUs = nowUs;

        long stepsTaken = (long)(_actualFreqHz * stepElapsed / 1000000.0f);
        _currentPos += stepsTaken * _direction;

        return;
    }

    // === 方向切换阶段二：等待机械振荡衰减 ===
    if (_dirSwitchPhase == DIR_SWITCH_WAIT)
    {
        _lastUpdateUs = nowUs;

        if (nowUs - _dirSwitchStartUs >= MOTOR_DIR_SWITCH_DELAY_US)
        {
            bool forward = (_dirSwitchTarget > _currentPos);
            setDirection(forward);

            _targetPos = _dirSwitchTarget;
            _moving = true;
            _ramping = true;
            _rampStartUs = nowUs;

            long totalDist = abs(_targetPos - _currentPos);
            _decelZoneSteps = MOTOR_DECEL_ZONE_STEPS;
            if (_decelZoneSteps > totalDist / 2)
                _decelZoneSteps = totalDist / 2;

            _actualFreqHz = MOTOR_ACCEL_START_HZ;
            ledcChangeFrequency(_ledcChannel, MOTOR_ACCEL_START_HZ, MOTOR_LEDC_RESOLUTION);

            _startPWM();
            // 进入 RAMP_UP，后续复用正常的加速阶段逻辑
            _dirSwitchPhase = DIR_SWITCH_RAMP_UP;
        }
        return;
    }

    // === 加速阶段（含换向后的 RAMP_UP） ===
    // 使用 smoothstep 替代线性插值，消除加速度突变
    if (_ramping)
    {
        unsigned long rampElapsed = nowUs - _rampStartUs;
        unsigned long rampUs = (unsigned long)MOTOR_ACCEL_RAMP_MS * 1000;

        if (rampElapsed >= rampUs || _freqHz <= MOTOR_ACCEL_START_HZ)
        {
            _ramping = false;
            _dirSwitchPhase = DIR_SWITCH_NONE;
            _actualFreqHz = _freqHz;
            ledcChangeFrequency(_ledcChannel, (uint32_t)_freqHz, MOTOR_LEDC_RESOLUTION);
        }
        else
        {
            float ratio = (float)rampElapsed / (float)rampUs;
            float s = _smoothstep(ratio);
            _actualFreqHz = MOTOR_ACCEL_START_HZ + (_freqHz - MOTOR_ACCEL_START_HZ) * s;
            ledcChangeFrequency(_ledcChannel, (uint32_t)_actualFreqHz, MOTOR_LEDC_RESOLUTION);
        }
    }

    // === 巡航 / 减速阶段 ===
    if (!_ramping)
    {
        _dirSwitchPhase = DIR_SWITCH_NONE;

        long remaining = abs(_targetPos - _currentPos);
        if (remaining <= _decelZoneSteps && _decelZoneSteps > 0 && _decelEnabled)
        {
            // 降速启用：按剩余距离比例，用 S-Curve 平滑降频
            float ratio = (float)remaining / (float)_decelZoneSteps;
            float s = _smoothstep(ratio);
            _actualFreqHz = MOTOR_ACCEL_START_HZ + (_freqHz - MOTOR_ACCEL_START_HZ) * s;
            if (_actualFreqHz < MOTOR_ACCEL_START_HZ)
                _actualFreqHz = MOTOR_ACCEL_START_HZ;
            ledcChangeFrequency(_ledcChannel, (uint32_t)_actualFreqHz, MOTOR_LEDC_RESOLUTION);
        }
        // 降速关闭：维持巡航速度直到目标，到达即停
    }

    // === 步数追踪 ===
    // 通过时间积分估算已走步数，避免因中断延迟导致的计数误差
    unsigned long elapsedUs = nowUs - _lastUpdateUs;
    _lastUpdateUs = nowUs;

    long stepsTaken = (long)(_actualFreqHz * elapsedUs / 1000000.0f);

    long remaining = abs(_targetPos - _currentPos);
    if (stepsTaken > remaining)
        stepsTaken = remaining;

    _currentPos += stepsTaken * _direction;

    // 到达目标位置：停止 PWM，复位所有状态
    if (_direction > 0 && _currentPos >= _targetPos)
    {
        _currentPos = _targetPos;
        _stopPWM();
        _moving = false;
        _ramping = false;
        _dirSwitchPhase = DIR_SWITCH_NONE;
    }
    else if (_direction < 0 && _currentPos <= _targetPos)
    {
        _currentPos = _targetPos;
        _stopPWM();
        _moving = false;
        _ramping = false;
        _dirSwitchPhase = DIR_SWITCH_NONE;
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

// smoothstep: Hermite 三次插值 f(t) = 3t² - 2t³
// 在 t=0 和 t=1 处一阶导为零，确保加减速起止无加速度跳变
float Stepper::_smoothstep(float t)
{
    if (t <= 0.0f) return 0.0f;
    if (t >= 1.0f) return 1.0f;
    return t * t * (3.0f - 2.0f * t);
}

float Stepper::_clampFreq(float hz)
{
    if (hz < MOTOR_MIN_FREQ_HZ) return MOTOR_MIN_FREQ_HZ;
    if (hz > MOTOR_MAX_FREQ_HZ) return MOTOR_MAX_FREQ_HZ;
    return hz;
}
