#include "stepper.h"

Stepper::Stepper(uint8_t enPin, uint8_t stepPin, uint8_t dirPin, uint8_t ledcChannel)
    : _enPin(enPin)
    , _stepPin(stepPin)
    , _dirPin(dirPin)
    , _ledcChannel(ledcChannel)
    , _enabled(false)
    , _moving(false)
    , _ramping(false)
    , _decelerating(false)
    , _dirInverted(false)
    , _currentPos(0)
    , _targetPos(0)
    , _rawTargetPos(0)
    , _direction(1)
    , _freqHz(MOTOR_DEFAULT_FREQ_HZ)
    , _actualFreqHz(MOTOR_DEFAULT_FREQ_HZ)
    , _rampDurationMs(MOTOR_ACCEL_RAMP_MS)
    , _rampStartUs(0)
    , _lastLedcSetUs(0)
    , _lastUpdateUs(0)
    , _stepFraction(0.0f)
    , _compensationDrift(0)
    , _firstUpdate(true)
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

// 设置 LEDC 频率（20ms 节流：避免频繁 ledcChangeFrequency 产生脉冲毛刺）
// _actualFreqHz 仅在 LEDC 真正更新时同步变化，保证步数追踪与硬件输出一致
void Stepper::_ledcSetFreq(float hz)
{
    unsigned long nowUs = micros();
    if (nowUs - _lastLedcSetUs >= 20000)  // 20ms 最小间隔
    {
        _lastLedcSetUs = nowUs;
        _actualFreqHz = _ledcFreq(hz);
        ledcChangeFrequency(_ledcChannel, (uint32_t)_actualFreqHz, MOTOR_LEDC_RESOLUTION);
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
    _ramping = false;
    _decelerating = false;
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

void Stepper::stop()
{
    _stopPWM();
    _moving = false;
    _ramping = false;
    _decelerating = false;
    _compensationDrift = 0;
}

void Stepper::moveTo(long targetSteps)
{
    if (!_enabled) return;

    if (targetSteps > _currentPos)
    {
        if (_direction < 0)
        {
            _stopPWM();
            delayMicroseconds(MOTOR_DIR_SWITCH_DELAY_US);
        }
        setDirection(true);
    }
    else if (targetSteps < _currentPos)
    {
        if (_direction > 0)
        {
            _stopPWM();
            delayMicroseconds(MOTOR_DIR_SWITCH_DELAY_US);
        }
        setDirection(false);
    }
    else
        return;

    _targetPos = targetSteps;
    _rawTargetPos = targetSteps;
    _moving = true;
    _ramping = true;
    _decelerating = false;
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
            compFactor = MOTOR_COMPENSATION_1000_2500;    // 1001~2500Hz 补偿
        else
            compFactor = MOTOR_COMPENSATION_OVER_2500;    // >2500Hz 补偿
        long dist = (_targetPos > _currentPos) ? (_targetPos - _currentPos) : (_currentPos - _targetPos);
        long compSteps = (long)((float)dist * compFactor);
        if (compSteps > 0)
            _targetPos += _direction * compSteps;

        // 补偿不允许越过零点（平台坐标不允许为负），否则行间返回时物理位置会偏出零位
        // 注意：只钳位 _targetPos（物理驱动目标），_rawTargetPos 保留入参原值用于到站归位
        if (_targetPos < 0)
            _targetPos = 0;
    }

    _lastLedcSetUs = 0;  // 新运动重置节流，确保首次频率设置立即生效
    _firstUpdate = true; // 新运动重置首次标志，避免 micros() 回绕跳过首个积分周期
    _stepFraction = 0.0f;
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

    // ===== 第一步：计算本 interval 的频率并更新 LEDC =====
    // 先算频率再计步数，确保步数追踪使用当前周期的频率而非上一周期

    // === 加速阶段 ===
    if (_ramping)
    {
        unsigned long rampElapsed = nowUs - _rampStartUs;
        unsigned long rampUs = (unsigned long)_rampDurationMs * 1000;

        if (rampElapsed >= rampUs || _freqHz <= MOTOR_ACCEL_START_HZ)
        {
            _ramping = false;
            _ledcSetFreq(_freqHz);
        }
        else
        {
            float ratio = (float)rampElapsed / (float)rampUs;
            float s = _smoothstep(ratio);
            float hz = MOTOR_ACCEL_START_HZ + (_freqHz - MOTOR_ACCEL_START_HZ) * s;
            _ledcSetFreq(hz);
        }
    }
    // === 减速阶段 ===
    else if (_decelerating)
    {
        unsigned long decelElapsed = nowUs - _rampStartUs;
        unsigned long decelUs = (unsigned long)_rampDurationMs * 1000;

        if (decelElapsed >= decelUs || _freqHz <= MOTOR_ACCEL_START_HZ)
        {
            _ledcSetFreq(MOTOR_ACCEL_START_HZ);
        }
        else
        {
            float ratio = (float)decelElapsed / (float)decelUs;
            float s = _smoothstep(ratio);
            float hz = _freqHz - (_freqHz - MOTOR_ACCEL_START_HZ) * s;
            _ledcSetFreq(hz);
        }
    }
    // === 巡航阶段：检查是否需要开始减速 ===
    else
    {
        long remaining = (_targetPos > _currentPos) ? (_targetPos - _currentPos) : (_currentPos - _targetPos);
        float decelDist = ((float)_rampDurationMs / 1000.0f)
                        * (_actualFreqHz + MOTOR_ACCEL_START_HZ) / 2.0f;
        if (remaining <= (long)decelDist)
        {
            _decelerating = true;
            _rampStartUs = nowUs;
        }
        // 巡航中频率不变，不需要更新 LEDC
    }

    // ===== 第二步：用当前周期的频率计算步数 =====
    // 使用 _firstUpdate 标志替代 nowUs > _lastUpdateUs 比较，避免 micros() 每 71 分钟回绕时跳过积分周期
    long stepsTaken = 0;
    if (!_firstUpdate)
    {
        float dtSec = (float)(nowUs - _lastUpdateUs) / 1000000.0f;
        // 使用小数累加器避免高频 loop 下 freq×dt < 0.5 时截断为 0
        // 否则软件位置永不增长，PWM 持续运行导致电机冲过目标位后堵转失步
        _stepFraction += _actualFreqHz * dtSec;
        stepsTaken = (long)_stepFraction;
        _stepFraction -= (float)stepsTaken;
    }
    else
    {
        _firstUpdate = false;
    }
    _lastUpdateUs = nowUs;

    // 更新位置
    long remaining = (_targetPos > _currentPos) ? (_targetPos - _currentPos) : (_currentPos - _targetPos);
    if (stepsTaken > remaining)
        stepsTaken = remaining;
    _currentPos += stepsTaken * _direction;

    // 到达补偿目标（_targetPos）→ 停止 PWM，并将 _currentPos 归位到 _rawTargetPos
    // 补偿步数差异累积到 _compensationDrift 供外部查询（home = 0 复位）
    if (_direction > 0 && _currentPos >= _targetPos)
    {
        _compensationDrift += _targetPos - _rawTargetPos;
        _currentPos = _rawTargetPos;
        _stopPWM();
        _moving = false;
        _ramping = false;
        _decelerating = false;
        return;
    }
    else if (_direction < 0 && _currentPos <= _targetPos)
    {
        _compensationDrift -= _rawTargetPos - _targetPos;  // _targetPos < _rawTargetPos
        _currentPos = _rawTargetPos;
        _stopPWM();
        _moving = false;
        _ramping = false;
        _decelerating = false;
        return;
    }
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
