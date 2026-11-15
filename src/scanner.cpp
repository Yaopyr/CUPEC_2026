#include "scanner.h"
#include <math.h>

Scanner::Scanner()
    : _screw(nullptr)
    , _rotary(nullptr)
    , _phase(PHASE_IDLE)
    , _stepMm(SCAN_DEFAULT_STEP_MM)
    , _rotarySpeedHz(SCAN_DEFAULT_ROTARY_HZ)
    , _maxTravelMm(SCAN_PLATFORM_MAX_MM)
    , _sampleIntervalDeg(SCAN_SAMPLE_INTERVAL_DEG)
    , _totalSteps(0)
    , _currentStep(0)
    , _stepsPerSample(0)
    , _nextSampleStep(0)
    , _rotaryStartPos(0)
    , _totalPoints(0)
    , _emittedPoints(0)
    , _sampleIndexPerRev(0)
    , _samplesPerRev(360)
    , _b1(0), _b2(0), _b3(0)
    , _s1Spike(false), _s2Spike(false), _s3Spike(false)
    , _outputHead(0), _outputTail(0), _outputCount(0)
    , _overflowCount(0)
    , _rotationCW(true)
    , _firstRevolution(true)
    , _lastManualCW(true)
{
}

void Scanner::begin(Stepper* screw, Stepper* rotary)
{
    _screw = screw;
    _rotary = rotary;
}

// ==================== 主状态机 ====================

void Scanner::update()
{
    // 非扫描归零（home 命令）：等待双电机到位后设软件零点
    if (_homePending && _phase == PHASE_IDLE)
    {
        if (!_screw->isMoving() && !_rotary->isMoving())
        {
            _screw->setPosition(0);
            _rotary->setPosition(0);
            _homePending = false;
        }
        return;
    }

    if (_phase == PHASE_IDLE || _phase == PHASE_COMPLETE) return;

    // 归零中：等待双电机到达物理零点
    if (_phase == PHASE_HOMING)
    {
        if (!_screw->isMoving() && !_rotary->isMoving())
        {
            // 双电机均到位，设定软件零点，开始扫描
            _screw->setPosition(0);
            _rotary->setPosition(0);
            _currentStep = -1;
            _phase = PHASE_SCREW_MOVING;
        }
        return;
    }

    // 丝杆移动中 → 等待到位
    if (_phase == PHASE_SCREW_MOVING)
    {
        if (!_screw->isMoving())
        {
            // 丝杆到位，启动旋转（根据 _rotationCW 方向）
            _rotary->enable();
            _rotary->setSpeed(_rotarySpeedHz);
            _rotaryStartPos = _rotary->getPosition();

            // 反向间隙补偿: 非首圈换向时, 电机多走 BACKLASH_STEPS 消除齿隙死区
            // 首圈从归零位出发, 归零已预紧齿轮, 无需补偿
            long backlashComp = (_firstRevolution || BACKLASH_STEPS == 0) ? 0 : BACKLASH_STEPS;

            if (_rotationCW)
            {
                _rotary->moveTo(_rotaryStartPos + MOTOR_STEPS_PER_REV + backlashComp);
                _nextSampleStep = _rotaryStartPos + backlashComp + _stepsPerSample;
            }
            else
            {
                _rotary->moveTo(_rotaryStartPos - MOTOR_STEPS_PER_REV - backlashComp);
                _nextSampleStep = _rotaryStartPos - backlashComp - _stepsPerSample;
            }

            _sampleIndexPerRev = 0;
            _phase = PHASE_ROTATING;
        }
        return;
    }

    // 旋转采样中
    if (_phase == PHASE_ROTATING)
    {
        long rpos = _rotary->getPosition();

        // 根据方向采样：CW 等待位置递增，CCW 等待位置递减
        if (_rotationCW)
        {
            while (rpos >= (long)(_nextSampleStep + 0.5f) && _sampleIndexPerRev < _samplesPerRev)
            {
                _emitData();
                _nextSampleStep += _stepsPerSample;
            }
        }
        else
        {
            while (rpos <= (long)(_nextSampleStep - 0.5f) && _sampleIndexPerRev < _samplesPerRev)
            {
                _emitData();
                _nextSampleStep -= _stepsPerSample;
            }
        }

        // 旋转完成 → 下一步
        if (!_rotary->isMoving())
        {
            _currentStep++;
            _rotationCW = !_rotationCW;  // 下一圈方向取反
            _firstRevolution = false;    // 首圈已完成, 后续圈需间隙补偿
            if (_currentStep < _totalSteps)
            {
                // 丝杆前进到下一个位置
                _screw->enable();
                _screw->setSpeed(_rotarySpeedHz);  // 丝杆用旋转速度
                long screwTarget = _mmToSteps((_currentStep + 1) * _stepMm);
                if (screwTarget > _mmToSteps(_maxTravelMm))
                    screwTarget = _mmToSteps(_maxTravelMm);
                _screw->moveTo(screwTarget);
                _phase = PHASE_SCREW_MOVING;
            }
            else
            {
                _completeScan();
            }
        }
    }
}

// ==================== 命令路由 ====================

void Scanner::processCommand(const String& cmd)
{
    String cmdType = _parseStr(cmd, "cmd");

    if (cmdType == "scan")
        _cmdScan(cmd, false);
    else if (cmdType == "scan_home")
        _cmdScan(cmd, true);
    else if (cmdType == "home")
        _cmdHome();
    else if (cmdType == "move")
        _cmdMove(cmd);
    else if (cmdType == "move_to")
        _cmdMoveTo(cmd);
    else if (cmdType == "rotate")
        _cmdRotate(cmd);
    else if (cmdType == "rotate_to")
        _cmdRotateTo(cmd);
    else if (cmdType == "stop" || cmdType == "cancel")
        _cmdStop();
    else if (cmdType == "config")
        _cmdConfig(cmd);
    else if (cmdType == "speed")
        _cmdSpeed(cmd);
    else if (cmdType == "filter")
        _cmdFilter(cmd);
    else if (cmdType == "release")
        _cmdRelease();
    else if (cmdType == "lock")
        _cmdLock();
    else if (cmdType == "zero")
        _cmdZero();
    else if (cmdType == "origin")
        _cmdOrigin();
    else if (cmdType.length() > 0)
    {
        Serial.println("ERROR: Unknown command: " + cmdType);
    }
}

// ==================== 状态查询 ====================

bool Scanner::isScanning() const
{
    return _homePending || (_phase != PHASE_IDLE && _phase != PHASE_COMPLETE);
}

float Scanner::getProgress() const
{
    if (_totalPoints <= 0) return 0.0f;
    if (_phase == PHASE_COMPLETE) return 1.0f;
    return (float)_emittedPoints / (float)_totalPoints;
}

float Scanner::getCurrentScrewMm() const
{
    return _screw ? _stepsToMm(_screw->getPosition()) : 0.0f;
}

float Scanner::getCurrentRotaryDeg() const
{
    return _rotary ? _stepsToDeg(_rotary->getPosition()) : 0.0f;
}

void Scanner::setFieldValues(float b1, float b2, float b3)
{
    _b1 = b1;
    _b2 = b2;
    _b3 = b3;
}

// ==================== 命令实现 ====================

void Scanner::_cmdScan(const String& cmd, bool homeFirst)
{
    if (!_screw || !_rotary) return;

    float step = _parseFloat(cmd, "step", SCAN_DEFAULT_STEP_MM);
    float speed = _parseFloat(cmd, "speed", SCAN_DEFAULT_ROTARY_HZ);

    if (step < 0.1f) step = SCAN_DEFAULT_STEP_MM;
    if (speed < MOTOR_MIN_FREQ_HZ) speed = SCAN_DEFAULT_ROTARY_HZ;
    if (speed > MOTOR_MAX_FREQ_HZ) speed = MOTOR_MAX_FREQ_HZ;

    _stepMm = step;
    _rotarySpeedHz = speed;
    _sampleIntervalDeg = SCAN_SAMPLE_INTERVAL_DEG;

    // 计算总步数
    long maxSteps = _mmToSteps(_maxTravelMm);
    long stepSteps = _mmToSteps(_stepMm);
    _totalSteps = maxSteps / stepSteps;
    if (_totalSteps < 1) _totalSteps = 1;

    // 预计采样点数
    _samplesPerRev = (long)(360.0f / _sampleIntervalDeg) + 1;
    long samplesPerRev = _samplesPerRev;
    _emittedPoints = 0;

    _stepsPerSample = _sampleIntervalDeg * MOTOR_STEPS_PER_DEGREE;
    if (_stepsPerSample < 1.0f) _stepsPerSample = 1.0f;

    _sampleIndexPerRev = 0;

    // 清除缓冲
    _outputHead = _outputTail = _outputCount = 0;
    _overflowCount = 0;

    _rotationCW = true;  // 首圈顺时针
    _firstRevolution = true;  // 首圈标记, 无需间隙补偿

    if (homeFirst)
    {
        // 先物理归零 → 进入 PHASE_HOMING 状态等待双电机到位
        _screw->stop(); _screw->disable();
        _rotary->stop(); _rotary->disable();

        // 丝杆：移到物理零点 0mm（当前位置→0）
        _screw->enable();
        _screw->setSpeed(speed);
        _screw->moveTo(0);

        // 旋转台：移到最近 0°（≤1 圈，避免多圈倒转）
        _rotary->enable();
        _rotary->setSpeed(speed);
        long rotaryPos = _rotary->getPosition();
        long stepsPastZero = rotaryPos % MOTOR_STEPS_PER_REV;
        if (stepsPastZero < 0) stepsPastZero += MOTOR_STEPS_PER_REV;
        _rotary->moveTo(rotaryPos - stepsPastZero);

        // 归零完成后从第0位置开始扫描
        _totalPoints = (int)((_totalSteps + 1) * samplesPerRev);
        _phase = PHASE_HOMING;
    }
    else
    {
        // 从当前位置开始扫描（不归零）
        // 计算当前位置对应的步数，跳过已完成的位置
        float currentMm = _stepsToMm(_screw->getPosition());
        _currentStep = (int)floorf(currentMm / _stepMm);  // M: floor 防止负坐标向零截断
        _totalPoints = (int)((_totalSteps - _currentStep) * samplesPerRev);
        if (_totalPoints < samplesPerRev) _totalPoints = samplesPerRev;

        _screw->enable();
        _screw->setSpeed(speed);
        long screwTarget = _mmToSteps((_currentStep + 1) * _stepMm);
        if (screwTarget > _mmToSteps(_maxTravelMm))
            screwTarget = _mmToSteps(_maxTravelMm);
        _screw->moveTo(screwTarget);
        _phase = PHASE_SCREW_MOVING;
    }

    Serial.print("SCAN START: step="); Serial.print(_stepMm);
    Serial.print("mm speed="); Serial.print(_rotarySpeedHz);
    Serial.print("Hz total="); Serial.print(_totalSteps);
    Serial.println(" steps");
}

void Scanner::_cmdHome()
{
    _cmdStop();  // 先停止

    // 丝杆：移到 0mm（当前位置→0）
    _screw->enable();
    _screw->setSpeed(MOTOR_DEFAULT_FREQ_HZ);
    _screw->moveTo(0);

    // 旋转台：移到最近 0°（≤1 圈）
    _rotary->enable();
    _rotary->setSpeed(MOTOR_DEFAULT_FREQ_HZ);
    long rotaryPos = _rotary->getPosition();
    long stepsPastZero = rotaryPos % MOTOR_STEPS_PER_REV;
    if (stepsPastZero < 0) stepsPastZero += MOTOR_STEPS_PER_REV;
    _rotary->moveTo(rotaryPos - stepsPastZero);

    _homePending = true;  // 通知 update() 到位后设零点
}

void Scanner::_cmdMove(const String& cmd)
{
    if (!_screw) return;
    float dist = _parseFloat(cmd, "x", 0);
    float speed = _parseFloat(cmd, "speed", MOTOR_DEFAULT_FREQ_HZ);
    if (dist == 0) return;

    if (speed < MOTOR_MIN_FREQ_HZ) speed = MOTOR_DEFAULT_FREQ_HZ;
    if (speed > MOTOR_MAX_FREQ_HZ) speed = MOTOR_MAX_FREQ_HZ;

    long target = _screw->getPosition() + _mmToSteps(dist);

    // 限位钳位：仅在手动归零校准后生效，上电未归零时允许任意移动
    if (_homed)
    {
        long maxPos = _mmToSteps(_maxTravelMm);
        // 速度补偿余量：>1000Hz 时 Stepper::moveTo() 会追加 ~5% 步数，预留安全余量
        if (speed > 1000.0f && target >= maxPos)
            target = maxPos - (long)((float)maxPos * 0.052f);
        if (target < 0) target = 0;
        if (target > maxPos) target = maxPos;
    }

    _screw->enable();
    _screw->setSpeed(speed);
    _screw->moveTo(target);
}

void Scanner::_cmdMoveTo(const String& cmd)
{
    if (!_screw) return;
    float pos = _parseFloat(cmd, "x", -1);
    float speed = _parseFloat(cmd, "speed", MOTOR_DEFAULT_FREQ_HZ);
    if (pos < 0 && _homed) return;  // 已归零时不允许负坐标

    if (speed < MOTOR_MIN_FREQ_HZ) speed = MOTOR_DEFAULT_FREQ_HZ;
    if (speed > MOTOR_MAX_FREQ_HZ) speed = MOTOR_MAX_FREQ_HZ;

    long target = _mmToSteps(pos);

    // 限位钳位：仅在手动归零校准后生效
    if (_homed)
    {
        long maxPos = _mmToSteps(_maxTravelMm);
        // 速度补偿余量：>1000Hz 时 Stepper::moveTo() 会追加 ~5% 步数
        if (speed > 1000.0f && target >= maxPos)
            target = maxPos - (long)((float)maxPos * 0.052f);
        if (target > maxPos) target = maxPos;
    }

    _screw->enable();
    _screw->setSpeed(speed);
    _screw->moveTo(target);
}

void Scanner::_cmdRotate(const String& cmd)
{
    if (!_rotary) return;
    float angle = _parseFloat(cmd, "angle", 0);
    float speed = _parseFloat(cmd, "speed", MOTOR_DEFAULT_FREQ_HZ);
    if (angle == 0) return;

    // 单次相对旋转最多 36000°（100 圈），防止异常值
    if (angle > 36000.0f) angle = 36000.0f;
    if (angle < -36000.0f) angle = -36000.0f;

    if (speed < MOTOR_MIN_FREQ_HZ) speed = MOTOR_DEFAULT_FREQ_HZ;
    if (speed > MOTOR_MAX_FREQ_HZ) speed = MOTOR_MAX_FREQ_HZ;

    // 反向间隙补偿: 检测换向, 多走 BACKLASH_STEPS 消除齿隙死区
    // steps != 0 守卫: 极小角度(换算为0步)不应触发补偿移动
    long steps = _degToSteps(angle);
    long comp = 0;
    bool nowCW = (angle > 0);
    if (BACKLASH_STEPS > 0 && steps != 0)
    {
        if (nowCW != _lastManualCW)
            comp = BACKLASH_STEPS;  // 换向, 电机多走补偿步数
        _lastManualCW = nowCW;
    }
    // 补偿方向与运动方向一致: CW 加正补偿, CCW 加负补偿
    long target = _rotary->getPosition() + steps + (nowCW ? comp : -comp);

    _rotary->enable();
    _rotary->setSpeed(speed);
    _rotary->moveTo(target);
}

void Scanner::_cmdRotateTo(const String& cmd)
{
    if (!_rotary) return;
    float angle = _parseFloat(cmd, "angle", 0);
    float speed = _parseFloat(cmd, "speed", MOTOR_DEFAULT_FREQ_HZ);

    // 绝对角度钳位到 [0°, 360°]
    if (angle < 0.0f) angle = 0.0f;
    if (angle > 360.0f) angle = 360.0f;

    if (speed < MOTOR_MIN_FREQ_HZ) speed = MOTOR_DEFAULT_FREQ_HZ;
    if (speed > MOTOR_MAX_FREQ_HZ) speed = MOTOR_MAX_FREQ_HZ;

    long target = _degToSteps(angle);

    // 反向间隙补偿: 绝对定位时检测运动方向换向
    if (BACKLASH_STEPS > 0)
    {
        long current = _rotary->getPosition();
        long delta = target - current;
        if (delta != 0)
        {
            bool nowCW = (delta > 0);
            if (nowCW != _lastManualCW)
            {
                // 换向: 电机目标延伸补偿步数
                target += (nowCW ? BACKLASH_STEPS : -BACKLASH_STEPS);
            }
            _lastManualCW = nowCW;
        }
    }

    // 归一化到 [0, MOTOR_STEPS_PER_REV) 范围, 避免补偿导致角度越界
    // 处理 C/C++ 负数取模: ((x % M) + M) % M
    target = ((target % MOTOR_STEPS_PER_REV) + MOTOR_STEPS_PER_REV) % MOTOR_STEPS_PER_REV;

    _rotary->enable();
    _rotary->setSpeed(speed);
    _rotary->moveTo(target);
}

void Scanner::_cmdStop()
{
    _phase = PHASE_IDLE;
    if (_screw) { _screw->stop(); }
    if (_rotary) { _rotary->stop(); }
}

void Scanner::_cmdConfig(const String& cmd)
{
    float x = _parseFloat(cmd, "x", -1);
    if (x >= 1.0f && x <= 9999.0f)
        _maxTravelMm = x;
}

void Scanner::_cmdSpeed(const String& cmd)
{
    float linear = _parseFloat(cmd, "linear", -1);
    float rotary = _parseFloat(cmd, "rotary", -1);
    if (linear > 0)
    {
        if (linear < MOTOR_MIN_FREQ_HZ) linear = MOTOR_MIN_FREQ_HZ;
        if (linear > MOTOR_MAX_FREQ_HZ) linear = MOTOR_MAX_FREQ_HZ;
        if (_screw) _screw->setSpeed(linear);
    }
    if (rotary > 0)
    {
        if (rotary < MOTOR_MIN_FREQ_HZ) rotary = MOTOR_MIN_FREQ_HZ;
        if (rotary > MOTOR_MAX_FREQ_HZ) rotary = MOTOR_MAX_FREQ_HZ;
        _rotarySpeedHz = rotary;
        if (_rotary && !isScanning()) _rotary->setSpeed(rotary);
    }
}

void Scanner::_cmdFilter(const String& cmd)
{
    // 向后兼容：开关控制 val / enabled
    String val = _parseStr(cmd, "val");
    String en = _parseStr(cmd, "enabled");
    if (val.length() > 0 || en.length() > 0)
    {
        bool enable;
        if (val.length() > 0)
            enable = (val == "1" || val.equalsIgnoreCase("true"));
        else
            enable = (en == "1" || en.equalsIgnoreCase("true"));
        if (_filterToggleCb) _filterToggleCb(enable);
    }

    // 参数设置
    float deadzone = _parseFloat(cmd, "deadzone", -1);
    float spike = _parseFloat(cmd, "spike", -1);
    float alpha = _parseFloat(cmd, "alpha", -1);
    if (_filterParamCb && (deadzone >= 0 || spike >= 0 || alpha >= 0))
        _filterParamCb(deadzone, spike, alpha);
}

// ==================== 锁轴/松轴 ====================

void Scanner::_cmdRelease()
{
    _phase = PHASE_IDLE;  // 松轴同时取消所有运动
    if (_screw) _screw->releaseShaft();
    if (_rotary) _rotary->releaseShaft();
}

void Scanner::_cmdLock()
{
    _phase = PHASE_IDLE;
    if (_screw) _screw->lockShaft();
    if (_rotary) _rotary->lockShaft();
}

// ==================== 手动归零 / 原点 ====================

// 手动归零：用户将丝杆推到物理零位后调用，将当前位置设为软件零点并启用限位
void Scanner::_cmdZero()
{
    _cmdStop();
    if (_screw) _screw->setPosition(0);
    if (_rotary) _rotary->setPosition(0);
    _homed = true;  // 启用 [0, SCAN_PLATFORM_MAX_MM] 限位
}

// 原点移动：从零位自动前进到 100mm（10cm）基准位
void Scanner::_cmdOrigin()
{
    if (!_screw) return;
    if (!_homed) return;  // 未归零不能去原点（坐标基准未知）

    long target = _mmToSteps(100.0f);  // 10cm = 100mm
    long maxPos = _mmToSteps(_maxTravelMm);
    if (target > maxPos) target = maxPos;

    _screw->enable();
    _screw->setSpeed(MOTOR_DEFAULT_FREQ_HZ);
    _screw->moveTo(target);
}

// ==================== 数据发射 ====================

void Scanner::_emitData()
{
    // CW: 0→360 递增, CCW: 360→0 递减
    float angle;
    if (_rotationCW)
        angle = _sampleIndexPerRev * _sampleIntervalDeg;
    else
        angle = 360.0f - (_sampleIndexPerRev * _sampleIntervalDeg);
    if (angle > 360.0f) angle = 360.0f;
    if (angle < 0.0f) angle = 0.0f;
    _sampleIndexPerRev++;
    float screwMm = _stepsToMm(_screw->getPosition());

    // H10: NaN/Inf 防护，防止 snprintf %f 溢出缓冲区
    if (!isfinite(_b1)) _b1 = 0.0f;
    if (!isfinite(_b2)) _b2 = 0.0f;
    if (!isfinite(_b3)) _b3 = 0.0f;
    if (!isfinite(screwMm)) screwMm = 0.0f;

    char buf[96];
    snprintf(buf, sizeof(buf), "%.1f,%.3f,%.3f,%.3f,%.1f,%d,%d,%d",
             angle, _b1, _b2, _b3, screwMm,
             _s1Spike ? 1 : 0, _s2Spike ? 1 : 0, _s3Spike ? 1 : 0);
    _pushOutput(String(buf));
    // 尖峰标志不在此处清零，由 setSpikeFlags() 下一个 10ms 周期刷新
    _emittedPoints++;
}

void Scanner::_completeScan()
{
    _screw->stop();
    _rotary->stop();
    _phase = PHASE_COMPLETE;

    if (_overflowCount > 0)
    {
        char warn[32];
        snprintf(warn, sizeof(warn), "SCAN,OVERFLOW=%d", _overflowCount);
        _pushOutput(warn);
        _overflowCount = 0;
    }

    _pushOutput("SCAN,DONE");
}

// ==================== 环形缓冲 ====================

bool Scanner::hasOutputData() const
{
    return _outputCount > 0;
}

String Scanner::popOutputData()
{
    if (_outputCount == 0) return "";
    String data = _outputBuffer[_outputTail];
    _outputTail = (_outputTail + 1) % _bufSize;
    _outputCount--;
    return data;
}

void Scanner::_pushOutput(const String& data)
{
    if (_outputCount >= _bufSize)
    {
        _overflowCount++;
        return;
    }
    _outputBuffer[_outputHead] = data;
    _outputHead = (_outputHead + 1) % _bufSize;
    _outputCount++;
}

// ==================== 坐标转换 ====================

long Scanner::_mmToSteps(float mm) const
{
    return (long)(mm * MOTOR_STEPS_PER_MM);
}

float Scanner::_stepsToMm(long steps) const
{
    return (float)steps / MOTOR_STEPS_PER_MM;
}

long Scanner::_degToSteps(float deg) const
{
    return (long)(deg * MOTOR_STEPS_PER_DEGREE);
}

float Scanner::_stepsToDeg(long steps) const
{
    return (float)steps / MOTOR_STEPS_PER_DEGREE;
}

// ==================== JSON 轻量解析 ====================

float Scanner::_parseFloat(const String& json, const char* key, float defVal)
{
    String searchKey = String("\"") + key + "\"";
    int keyPos = json.indexOf(searchKey);
    if (keyPos < 0) return defVal;

    int colonPos = json.indexOf(':', keyPos);
    if (colonPos < 0) return defVal;

    int valStart = colonPos + 1;
    while (valStart < (int)json.length()
           && (json.charAt(valStart) == ' ' || json.charAt(valStart) == '\t'))
        valStart++;

    if (valStart >= (int)json.length()) return defVal;

    String valStr;
    for (int i = valStart; i < (int)json.length(); i++)
    {
        char c = json.charAt(i);
        if (c == ',' || c == '}' || c == ' ' || c == '\t' || c == '\r' || c == '\n')
            break;
        valStr += c;
    }

    if (valStr.length() == 0) return defVal;
    float val = valStr.toFloat();
    // H11: 拒绝 NaN/Inf，防止超大数值导致电机失控
    if (!isfinite(val)) return defVal;
    return val;
}

String Scanner::_parseStr(const String& json, const char* key)
{
    String searchKey = String("\"") + key + "\"";
    int keyPos = json.indexOf(searchKey);
    if (keyPos < 0) return "";

    int colonPos = json.indexOf(':', keyPos);
    if (colonPos < 0) return "";

    int quoteStart = json.indexOf('"', colonPos);
    if (quoteStart < 0) return "";

    int quoteEnd = json.indexOf('"', quoteStart + 1);
    if (quoteEnd < 0) return "";

    return json.substring(quoteStart + 1, quoteEnd);
}
