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
    , _rampDurationMs(MOTOR_ACCEL_RAMP_MS)
    , _rampStartUs(0)
    , _dirSwitchStartUs(0)
    , _lastLedcSetUs(0)
    , _lastUpdateUs(0)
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

// ==================== 频率计算（LEDC 8-bit 校准） ====================

// LEDC 实际输出频率，补偿 8-bit 分辨率取整误差
// f_actual = 80MHz / (divisor × 2^bits), divisor = round(80M / (f × 2^bits))
float Stepper::_ledcFreq(float requestedHz)
{
    const float maxDuty = (float)(1 << MOTOR_LEDC_RESOLUTION);  // 8-bit → 256.0
    float divRaw = 80000000.0f / (requestedHz * maxDuty);
    uint32_t divInt = (uint32_t)(divRaw + 0.5f);
    if (divInt < 1) divInt = 1;
    return 80000000.0f / ((float)divInt * maxDuty);
}

// 设置 LEDC 频率（10ms 节流：避免频繁 ledcChangeFrequency 产生脉冲毛刺）
// _actualFreqHz 仅在 LEDC 真正更新时同步变化，保证步数追踪与硬件输出一致
void Stepper::_ledcSetFreq(float hz)
{
    unsigned long nowUs = micros();
    if (nowUs - _lastLedcSetUs >= 20000)  // 20ms 最小间隔
    {
        _lastLedcSetUs = nowUs;
        _actualFreqHz = _ledcFreq(hz);
        ledcChangeFrequency(_ledcChannel, (uint32_t)hz, MOTOR_LEDC_RESOLUTION);
    }
    // 节流跳过时：_actualFreqHz 保持不变，步数追踪仍对应 LEDC 实际输出
}

// ==================== 电机控制接口 ====================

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
    _ledcSetFreq(_freqHz);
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

    // 动态斜坡：高速自动延长，保持 ~5000 Hz/s 加速斜率
    {
        float deltaHz = fabs(_freqHz - MOTOR_ACCEL_START_HZ);
        _rampDurationMs = (long)(deltaHz / 5.0f);  // 5 Hz/ms → 5000 Hz/s
        if (_rampDurationMs < MOTOR_ACCEL_RAMP_MS)
            _rampDurationMs = MOTOR_ACCEL_RAMP_MS;
    }

    // 速度补偿：高频下 LEDC 频率切换毛刺导致少走步数
    // 1000Hz 以下不补偿（低速下频率切换毛刺可忽略，Z轴实测会过冲）
    {
        float compFactor = 0.0f;
        if (_freqHz <= 1000.0f)
            compFactor = 0.0f;      // 1000Hz 不补偿
        else if (_freqHz <= 2500.0f)
            compFactor = 0.050f;    // 2000Hz 补偿 5.0%
        else
            compFactor = 0.043f;    // 5000Hz 补偿 4.3%
        long compSteps = (long)((float)abs(_targetPos - _currentPos) * compFactor);
        if (compSteps > 0)
            _targetPos += _direction * compSteps;
    }

    _lastLedcSetUs = 0;  // 新运动重置节流，确保首次频率设置立即生效
    _ledcSetFreq(MOTOR_ACCEL_START_HZ);

    long totalDist = abs(_targetPos - _currentPos);
    _decelZoneSteps = MOTOR_DECEL_ZONE_STEPS;
    if (_decelZoneSteps > totalDist / 2)
        _decelZoneSteps = totalDist / 2;

    _ledcSetFreq(MOTOR_ACCEL_START_HZ);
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

// ==================== 主循环 ====================

void Stepper::update()
{
    if (!_moving) return;

    unsigned long nowUs = micros();

    // ===== 第一步：用上一 interval 的频率计算本 interval 的步数 =====
    long stepsTaken = 0;
    if (_lastUpdateUs > 0 && nowUs > _lastUpdateUs)
    {
        float dtSec = (float)(nowUs - _lastUpdateUs) / 1000000.0f;
        stepsTaken = (long)(_actualFreqHz * dtSec + 0.5f);
    }
    _lastUpdateUs = nowUs;

    // 更新位置
    long remaining = abs(_targetPos - _currentPos);
    if (stepsTaken > remaining)
        stepsTaken = remaining;
    _currentPos += stepsTaken * _direction;

    // 到达目标 → 停止
    if (_direction > 0 && _currentPos >= _targetPos)
    {
        _currentPos = _targetPos;
        _stopPWM();
        _moving = false;
        _ramping = false;
        _dirSwitchPhase = DIR_SWITCH_NONE;
        return;
    }
    else if (_direction < 0 && _currentPos <= _targetPos)
    {
        _currentPos = _targetPos;
        _stopPWM();
        _moving = false;
        _ramping = false;
        _dirSwitchPhase = DIR_SWITCH_NONE;
        return;
    }

    // ===== 第二步：计算下一 interval 的频率 =====

    // === 方向切换阶段一：S-Curve 降速至最低频率 ===
    if (_dirSwitchPhase == DIR_SWITCH_RAMP_DOWN)
    {
        unsigned long elapsedUs = nowUs - _rampStartUs;
        unsigned long rampUs = (unsigned long)MOTOR_DECEL_RAMP_MS * 1000;

        if (elapsedUs >= rampUs || _decelFromFreqHz <= MOTOR_ACCEL_START_HZ)
        {
            _ledcSetFreq(MOTOR_ACCEL_START_HZ);
            _stopPWM();
            _dirSwitchStartUs = nowUs;
            _dirSwitchPhase = DIR_SWITCH_WAIT;
        }
        else
        {
            float ratio = (float)elapsedUs / (float)rampUs;
            float s = _smoothstep(1.0f - ratio);
            float hz = MOTOR_ACCEL_START_HZ + (_decelFromFreqHz - MOTOR_ACCEL_START_HZ) * s;
            _ledcSetFreq(hz);
        }
        return;
    }

    // === 方向切换阶段二：等待机械振荡衰减 ===
    if (_dirSwitchPhase == DIR_SWITCH_WAIT)
    {

        if (nowUs - _dirSwitchStartUs >= MOTOR_DIR_SWITCH_DELAY_US)
        {
            bool forward = (_dirSwitchTarget > _currentPos);
            setDirection(forward);

            _targetPos = _dirSwitchTarget;
            _moving = true;
            _ramping = true;
            _rampStartUs = nowUs;

            // 动态斜坡：确保换向后也用正确斜坡
            {
                float deltaHz = fabs(_freqHz - MOTOR_ACCEL_START_HZ);
                _rampDurationMs = (long)(deltaHz / 5.0f);
                if (_rampDurationMs < MOTOR_ACCEL_RAMP_MS)
                    _rampDurationMs = MOTOR_ACCEL_RAMP_MS;
            }

            long totalDist = abs(_targetPos - _currentPos);
            _decelZoneSteps = MOTOR_DECEL_ZONE_STEPS;
            if (_decelZoneSteps > totalDist / 2)
                _decelZoneSteps = totalDist / 2;

            _ledcSetFreq(MOTOR_ACCEL_START_HZ);
            _lastLedcSetUs = 0;  // 换向后首次频率设置不节流
            _startPWM();
            _dirSwitchPhase = DIR_SWITCH_RAMP_UP;
        }
        return;
    }

    // === 加速阶段（含换向后的 RAMP_UP） ===
    if (_ramping)
    {
        unsigned long rampElapsed = nowUs - _rampStartUs;
        unsigned long rampUs = (unsigned long)_rampDurationMs * 1000;

        if (rampElapsed >= rampUs || _freqHz <= MOTOR_ACCEL_START_HZ)
        {
            _ramping = false;
            _dirSwitchPhase = DIR_SWITCH_NONE;
            _ledcSetFreq(_freqHz);
        }
        else
        {
            float ratio = (float)rampElapsed / (float)rampUs;
            float s = _smoothstep(ratio);
            float hz = MOTOR_ACCEL_START_HZ + (_freqHz - MOTOR_ACCEL_START_HZ) * s;
            _ledcSetFreq(hz);
        }
        return;
    }

    // === 巡航 / 减速阶段 ===
    _dirSwitchPhase = DIR_SWITCH_NONE;

    long remainingNow = abs(_targetPos - _currentPos);
    if (remainingNow <= _decelZoneSteps && _decelZoneSteps > 0 && _decelEnabled)
    {
        float ratio = (float)remainingNow / (float)_decelZoneSteps;
        float s = _smoothstep(ratio);
        float hz = MOTOR_ACCEL_START_HZ + (_freqHz - MOTOR_ACCEL_START_HZ) * s;
        if (hz < MOTOR_ACCEL_START_HZ) hz = MOTOR_ACCEL_START_HZ;
        _ledcSetFreq(hz);
    }
    // 巡航中频率不变，不需要更新
}

// ==================== 位置 ====================

long Stepper::getPosition() const
{
    return _currentPos;
}

void Stepper::setPosition(long pos)
{
    _currentPos = pos;
}

// ==================== PWM ====================

void Stepper::_startPWM()
{
    _lastUpdateUs = micros();
    ledcWrite(_ledcChannel, MOTOR_LEDC_DUTY_50);
}

void Stepper::_stopPWM()
{
    ledcWrite(_ledcChannel, 0);
}

// ==================== 辅助 ====================

// smoothstep: Hermite 三次插值 f(t) = 3t² - 2t³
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
