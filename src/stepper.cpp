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
    , _direction(1)
    , _freqHz(MOTOR_DEFAULT_FREQ_HZ)
    , _actualFreqHz(MOTOR_DEFAULT_FREQ_HZ)
    , _rampDurationMs(MOTOR_ACCEL_RAMP_MS)
    , _rampStartUs(0)
    , _lastLedcSetUs(0)
    , _lastUpdateUs(0)
{
}

void Stepper::begin()
{
    pinMode(_enPin, OUTPUT);
    pinMode(_dirPin, OUTPUT);
    pinMode(_stepPin, OUTPUT);

    digitalWrite(_enPin, HIGH);  // 上电即锁轴（EN高=锁，低=松），防止自由滑落
    digitalWrite(_dirPin, LOW);
    digitalWrite(_stepPin, LOW);

    if (_ledcChannel < 8)
    {
        // Arduino-ESP32 3.x：LEDC 以引脚为句柄（通道自动分配），无 ledcSetup/ledcAttachPin
        ledcAttach(_stepPin, MOTOR_DEFAULT_FREQ_HZ, MOTOR_LEDC_RESOLUTION);
        ledcWrite(_stepPin, 0);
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
        ledcChangeFrequency(_stepPin, (uint32_t)_actualFreqHz, MOTOR_LEDC_RESOLUTION);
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
    // 不释放 EN——保持锁轴扭矩，防止丝杆/旋转台自由滑落
    _enabled = false;
}

void Stepper::releaseShaft()
{
    _stopPWM();
    _moving = false;
    _ramping = false;
    _decelerating = false;
    _enabled = false;
    digitalWrite(_enPin, LOW);  // EN低=松轴，释放保持扭矩
}

void Stepper::lockShaft()
{
    _stopPWM();                 // 确保 PWM 停止，单独用 EN 提供保持扭矩
    _moving = false;
    _ramping = false;
    _decelerating = false;
    _enabled = true;            // 标记为"使能"，moveTo 可用
    digitalWrite(_enPin, HIGH); // EN高=锁轴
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
}

void Stepper::moveTo(long targetSteps)
{
    if (!_enabled) return;

    if (targetSteps == _currentPos) return;

    // 统一时序：先停 PWM，再设 DIR，延时等 DIR 稳定，最后启动 PWM
    // dirChanged 仅用于日志/调试，功能上不依赖此变量
    bool dirChanged = false;
    if (targetSteps > _currentPos)
    {
        if (_direction <= 0) dirChanged = true;
    }
    else
    {
        if (_direction >= 0) dirChanged = true;
    }

    _stopPWM();
    if (targetSteps > _currentPos)
        setDirection(true);
    else
        setDirection(false);

    // DIR 稳定延时放在 setDirection 之后，确保 LEDC 操作前 DIR 电平已建立
    // 驱动芯片 DIR→STEP 建立时间通常 ≥200ns，2000μs 留有充足余量
    delayMicroseconds(MOTOR_DIR_SWITCH_DELAY_US);

    _targetPos = targetSteps;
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
            compFactor = 0.050f;    // 1001~2500Hz 补偿 5.0%
        else
            compFactor = 0.043f;    // >2500Hz 补偿 4.3%
        long compSteps = (long)((float)abs(_targetPos - _currentPos) * compFactor);
        if (compSteps > 0)
            _targetPos += _direction * compSteps;

        // 补偿不允许越过零点（平台坐标不允许为负），否则行间返回时物理位置会偏出零位
        if (targetSteps >= 0 && _targetPos < 0)
            _targetPos = 0;
    }

    _lastLedcSetUs = 0;  // 新运动重置节流，确保首次频率设置立即生效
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
    if (_lastUpdateUs > 0)
    {
        // 无符号减法在 micros() 溢出时天然正确，删除 nowUs > _lastUpdateUs 条件
        float dtSec = (float)(nowUs - _lastUpdateUs) / 1000000.0f;
        // 浮点累积器：消除低速下 (long)(freq*dt+0.5)=0 的零步数陷阱
        _stepAccumulator += _actualFreqHz * dtSec;
        stepsTaken = (long)_stepAccumulator;
        _stepAccumulator -= (float)stepsTaken;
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
        _decelerating = false;
        return;
    }
    else if (_direction < 0 && _currentPos <= _targetPos)
    {
        _currentPos = _targetPos;
        _stopPWM();
        _moving = false;
        _ramping = false;
        _decelerating = false;
        return;
    }

    // ===== 第二步：计算下一 interval 的频率 =====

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
        return;
    }

    // === 减速阶段 ===
    if (_decelerating)
    {
        unsigned long decelElapsed = nowUs - _rampStartUs;
        unsigned long decelUs = (unsigned long)_rampDurationMs * 1000;

        if (decelElapsed >= decelUs || _freqHz <= MOTOR_ACCEL_START_HZ)
        {
            if (_freqHz <= MOTOR_ACCEL_START_HZ)
            {
                // 巡航速度 ≤ 最小安全速度：无需减速，退出减速度，保持巡航速度
                _decelerating = false;
                _ledcSetFreq(_freqHz);
            }
            else
            {
                // 减速完成：保持低速直到到达目标，不退出 _decelerating
                // 否则巡航检查可能因 remaining ≤ decelDist 重新触发，频率跳回高速
                _ledcSetFreq(MOTOR_ACCEL_START_HZ);
            }
        }
        else
        {
            float ratio = (float)decelElapsed / (float)decelUs;
            float s = _smoothstep(ratio);
            // 反向 S-Curve：从巡航速度降到 ACCEL_START_HZ
            float hz = _freqHz - (_freqHz - MOTOR_ACCEL_START_HZ) * s;
            _ledcSetFreq(hz);
        }
        return;
    }

    // === 巡航阶段：检查是否需要开始减速 ===
    {
        long remaining = abs(_targetPos - _currentPos);
        // 减速距离 = 斜坡时间 × 平均速度 = T × (f_high + f_low) / 2
        float decelDist = ((float)_rampDurationMs / 1000.0f)
                        * (_actualFreqHz + MOTOR_ACCEL_START_HZ) / 2.0f;
        if (_freqHz > MOTOR_ACCEL_START_HZ && remaining <= (long)decelDist)
        {
            _decelerating = true;
            _rampStartUs = nowUs;  // 复用 _rampStartUs 作为减速计时起点
        }
    }
    // 频率不变，不需要更新 LEDC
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
    ledcWrite(_stepPin, MOTOR_LEDC_DUTY_50);
}

void Stepper::_stopPWM()
{
    ledcWrite(_stepPin, 0);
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
