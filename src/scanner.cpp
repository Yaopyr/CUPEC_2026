// 扫描控制器实现
// 核心状态机驱动三轴自动扫描平台，支持点扫描和线扫描两种模式
//
// 关键设计：
//   1. 快速轴回零单向扫描 — 每行从零点正向扫描，行间快速返回不采样，消除蛇形锯齿；
//      快速轴由命令参数 "dir" 选择（"x"=X轴/"y"=Y轴），状态机按角色（快/慢轴）运转
//   2. 线扫描位置追赶采样 — 用纯软件计数器 _nextLineSample 决定采样时机，
//      不依赖电机位置反馈或定时器，确保每个网格点都有数据且坐标精确
//   3. 环形输出缓冲 — 解耦采样线程和发送线程，避免串口阻塞导致丢步
//   4. 闭环电机位置反馈 — Stepper 通过 UART 轮询驱动器当前位置(0x32,单位就是脉冲),
//      到位校验超差报警,无需开环速度补偿

#include "scanner.h"
#include "filter.h"

Scanner::Scanner()
    : _x(nullptr)
    , _y(nullptr)
    , _z(nullptr)
    , _phase(PHASE_IDLE)
    , _platformX(SCAN_PLATFORM_X_MM)
    , _platformY(SCAN_PLATFORM_Y_MM)
    , _platformZ(SCAN_PLATFORM_Z_MM)
    , _resolution(SCAN_DEFAULT_RESOLUTION_MM)
    , _speed(MOTOR_DEFAULT_SPEED_MMPS)
    , _scanAlongY(false)
    , _pointScan(false)
    , _lineScanActive(false)
    , _totalFastSteps(0)
    , _totalSlowSteps(0)
    , _fastStepSize(1)
    , _slowStepSize(1)
    , _targetFastStep(0)
    , _targetSlowStep(0)
    , _currentLine(0)
    , _totalLines(0)
    , _dwellStartMs(0)
    , _settleStartMs(0)
    , _lastFieldValue(NAN)
    , _lastFieldUpdateMs(0)
    , _nextLineSample(0)
    , _dwellFieldSum(0)
    , _dwellSampleCount(0)
    , _outputHead(0)
    , _outputTail(0)
    , _outputCount(0)
    , _overflowCount(0)
    , _totalPoints(0)
    , _homeOffsetX(0)
    , _homeOffsetY(0)
    , _homeOffsetZ(0)
    , _startStepsX(0)
    , _startStepsY(0)
    , _startStepsZ(0)
    , _stepsPerMmX(MOTOR_PULSES_PER_MM)
    , _stepsPerMmY(MOTOR_PULSES_PER_MM)
    , _stepsPerMmZ(MOTOR_PULSES_PER_MM)
{
}

void Scanner::begin(Stepper* xMotor, Stepper* yMotor, Stepper* zMotor)
{
    _x = xMotor;
    _y = yMotor;
    _z = zMotor;
}

void Scanner::update()
{
    if (_phase == PHASE_IDLE || _phase == PHASE_COMPLETE) return;

    _x->update();
    _y->update();
    _z->update();

    switch (_phase)
    {
    // PHASE_MOVE_Z: 三轴并行移动到扫描原点 (x0,y0,z)
    // 到位后 setPosition(0) 归零软件坐标，然后分发到线扫/点扫入口
    case PHASE_MOVE_Z:
        if (!_z->isMoving() && !_x->isMoving() && !_y->isMoving())
        {
            _x->setPosition(0);
            _y->setPosition(0);
            _z->setPosition(0);
            _x->setSpeed(_speed);
            _y->setSpeed(_speed);
            if (_lineScanActive)
            {
                _phase = PHASE_LINE_FAST;
                _fast()->moveTo(_totalFastSteps);
                _nextLineSample = 0;  // 从原点开始采样
            }
            else
            {
                _phase = PHASE_MOVE_FAST;
                _fast()->moveTo(0);
            }
        }
        break;

    case PHASE_MOVE_FAST:
        if (!_fast()->isMoving())
        {
            _dwellStartMs = millis();
            _dwellFieldSum = 0.0f;
            _dwellSampleCount = 0;
            _phase = PHASE_DWELL;
        }
        break;

    case PHASE_DWELL:
        {
            // 驻留期内累积每帧的滤波值，结束时取平均，充分利用 200ms 驻留时间
            // 跳过 NAN 值（传感器故障或饱和），防止污染统计均值和滤波器恢复
            if (!isnan(_lastFieldValue))
            {
                _dwellFieldSum += _lastFieldValue;
                _dwellSampleCount++;
            }
            if (millis() - _dwellStartMs >= DWELL_MS)
            {
                float avgField = (_dwellSampleCount > 0)
                    ? _dwellFieldSum / (float)_dwellSampleCount
                    : _lastFieldValue;
                _emitData(false, 0, avgField);

                _targetFastStep += _fastStepSize;

                // 快速轴回零单向扫描：始终正向移动
                if (_targetFastStep > _totalFastSteps)
                {
                    _phase = PHASE_STEP_SLOW;
                    _currentLine++;
                    if (_currentLine >= _totalLines)
                    {
                        _completeScan();
                    }
                    else
                    {
                        _targetSlowStep += _slowStepSize;
                        _slow()->moveTo(_targetSlowStep);
                    }
                }
                else
                {
                    _phase = PHASE_MOVE_FAST;
                    _fast()->moveTo(_targetFastStep);
                }
            }
        }
        break;

    case PHASE_STEP_SLOW:
        if (!_slow()->isMoving())
        {
            _settleStartMs = millis();
            _phase = PHASE_SETTLE;
        }
        break;

    case PHASE_SETTLE:
        // 慢速轴走完后等150ms让快速轴电机机械振荡衰减再反转，避免三声连续冲击
        if (millis() - _settleStartMs >= SETTLE_MS)
        {
            // 线扫描与点扫描统一：快速轴快速返回零点，下一行重新正向扫描
            // 单向扫描消除蛇形锯齿，且返回期间不采集数据
            _phase = PHASE_FAST_RETURN;
            _fast()->setSpeed(_speed);
            _fast()->moveTo(0);
        }
        break;

    case PHASE_FAST_RETURN:
        // 快速轴快速返回零点，期间不采集数据
        if (!_fast()->isMoving())
        {
            // 等待机械稳定后再反转方向，避免未完全归零就开始正转记录数据
            _settleStartMs = millis();
            _phase = PHASE_FAST_RETURN_SETTLE;
        }
        break;

    case PHASE_FAST_RETURN_SETTLE:
        // 快速轴归零后等待机械振荡衰减再正转，避免带着残余动量开始扫描
        if (millis() - _settleStartMs >= SETTLE_MS)
        {
            _fast()->setSpeed(_speed);
            if (_lineScanActive)
            {
                // 线扫描：返回零点后开始下一行正向扫描
                _phase = PHASE_LINE_FAST;
                _fast()->moveTo(_totalFastSteps);
                _nextLineSample = 0;
            }
            else
            {
                // 点扫描：返回零点后进入逐点移动
                _targetFastStep = 0;
                _phase = PHASE_MOVE_FAST;
                _fast()->moveTo(0);
            }
        }
        break;

    case PHASE_LINE_FAST:
        {
            // 快速轴回零单向扫描：始终正向采集，行间由 PHASE_FAST_RETURN 快速返回
            // 基于位置的追赶采样：每帧 while(true) 追赶所有已被电机越过的网格位置，
            // 确保每个 _fastStepSize 网格点都有数据，不依赖定时器也不遗漏
            //
            // 现场值过期保护：若传感器超过 FIELD_TIMEOUT_MS 未更新（如 NAN 跳过），
            // 暂停发射等待传感器恢复，避免过期值污染多个网格点
            if (millis() - _lastFieldUpdateMs > FIELD_TIMEOUT_MS)
                break;

            long curFast = _fast()->getPosition();
            while (true)
            {
                if (curFast < _nextLineSample) break;

                _emitData(true, _nextLineSample, _lastFieldValue);
                _nextLineSample += _fastStepSize;

                if (_nextLineSample > _totalFastSteps)
                {
                    _nextLineSample = _totalFastSteps + 1;
                    break;
                }
            }

            if (!_fast()->isMoving())
            {
                _phase = PHASE_STEP_SLOW;
                _currentLine++;
                if (_currentLine >= _totalLines)
                {
                    _completeScan();
                }
                else
                {
                    if (_currentLine == _totalLines - 1)
                        _targetSlowStep = _totalSlowSteps;
                    else
                        _targetSlowStep += _slowStepSize;
                    _slow()->moveTo(_targetSlowStep);
                }
            }
        }
        break;

    default:
        break;
    }
}

void Scanner::processCommand(const String& cmd)
{
    String cmdType = _parseStr(cmd, "cmd");

    if (cmdType == "scan_point")
    {
        _startPointScan(cmd);
    }
    else if (cmdType == "scan_line")
    {
        _startLineScan(cmd);
    }
    else if (cmdType == "home")
    {
        _cmdHome();
    }
    else if (cmdType == "move")
    {
        _cmdMove(cmd);
    }
    else if (cmdType == "stop")
    {
        _cmdStop();
    }
    else if (cmdType == "config")
    {
        _cmdConfig(cmd);
    }
    else if (cmdType == "wifi")
    {
        _cmdWifi(cmd);
    }
    else if (cmdType == "defect")
    {
        _cmdDefect(cmd);
    }
    else
    {
        Serial.println("ERROR: Unknown command: " + cmdType);
        Serial0.println("ERROR: Unknown command: " + cmdType);
    }
}

bool Scanner::isScanning() const
{
    return _phase != PHASE_IDLE && _phase != PHASE_COMPLETE;
}

float Scanner::getProgress() const
{
    if (_phase == PHASE_IDLE) return 0.0f;
    if (_phase == PHASE_COMPLETE) return 1.0f;
    if (_totalPoints <= 0) return 0.0f;
    if (_fastStepSize <= 0 || _slowStepSize <= 0) return 0.0f;

    // 点扫行内进度用目标网格位置;线扫用追赶采样计数器(_nextLineSample 递增即已采点数)
    long perLine = (_totalFastSteps / _fastStepSize) + 1;
    long inLine;
    if (_lineScanActive)
    {
        inLine = _nextLineSample / _fastStepSize;
        if (inLine > perLine) inLine = perLine;
    }
    else
    {
        inLine = (_targetFastStep >= 0 ? _targetFastStep : 0) / _fastStepSize;
    }

    long completedPoints = _currentLine * perLine + inLine;
    if (completedPoints > _totalPoints) completedPoints = _totalPoints;
    return (float)completedPoints / (float)_totalPoints;
}

void Scanner::setPlatformSize(float x, float y, float z)
{
    _platformX = x;
    _platformY = y;
    _platformZ = z;
}

void Scanner::setResolution(float mm)
{
    if (mm < 0.01f) mm = 0.01f;
    if (mm > SCAN_MAX_RESOLUTION_MM) mm = SCAN_MAX_RESOLUTION_MM;
    _resolution = mm;
}

void Scanner::setSpeed(float mmPerSec)
{
    if (mmPerSec < MOTOR_MIN_SPEED_MMPS) mmPerSec = MOTOR_MIN_SPEED_MMPS;
    if (mmPerSec > MOTOR_MAX_SPEED_MMPS) mmPerSec = MOTOR_MAX_SPEED_MMPS;
    _speed = mmPerSec;
    if (_x) _x->setSpeed(_speed);
    if (_y) _y->setSpeed(_speed);
    if (_z) _z->setSpeed(_speed);
}

float Scanner::getCurrentX() const
{
    return _x ? _stepsToMm(_x->getPosition(), _stepsPerMmX) : 0;
}

float Scanner::getCurrentY() const
{
    return _y ? _stepsToMm(_y->getPosition(), _stepsPerMmY) : 0;
}

float Scanner::getCurrentZ() const
{
    return _z ? _stepsToMm(_z->getPosition(), _stepsPerMmZ) : 0;
}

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
    if (_overflowCount == 1)
    {
        // 首次溢出：即时警告（通过环形缓冲区发送，但缓冲区已满时直接写串口）
        Serial.println("WARNING: Ring buffer overflow — data loss");
        Serial0.println("WARNING: Ring buffer overflow — data loss");
    }
    _outputBuffer[_outputHead] = data;
    _outputHead = (_outputHead + 1) % _bufSize;
    _outputCount++;
}

void Scanner::_startScanCommon(const String& cmd, bool isLineScan)
{
    if (!_x || !_y || !_z) return;  // begin() 未调用则忽略

    // Parse scan range with backward compat (old "x"/"y" = end range from 0)
    float x0 = _parseFloat(cmd, "x0", 0);
    float x1 = _parseFloat(cmd, "x1", -1);
    float y0 = _parseFloat(cmd, "y0", 0);
    float y1 = _parseFloat(cmd, "y1", -1);
    float pz = _parseFloat(cmd, "z", 0);
    float resX = _parseFloat(cmd, "resx", _parseFloat(cmd, "res", _resolution));
    float resY = _parseFloat(cmd, "resy", _parseFloat(cmd, "res", _resolution));
    float spd = _parseFloat(cmd, "speed", _speed);
    String dirStr = _parseStr(cmd, "dir");

    if (x1 < 0) x1 = _parseFloat(cmd, "x", _platformX);
    if (y1 < 0) y1 = _parseFloat(cmd, "y", _platformY);

    if (x0 < 0) x0 = 0;
    if (y0 < 0) y0 = 0;
    if (x1 > _platformX) x1 = _platformX;
    if (y1 > _platformY) y1 = _platformY;
    if (x0 > x1) x0 = x1;
    if (y0 > y1) y0 = y1;
    if (pz > _platformZ) pz = _platformZ;

    setSpeed(spd);

    _scanAlongY = (dirStr == "y");

    long xSteps = _mmToSteps(x1 - x0, _stepsPerMmX);
    long ySteps = _mmToSteps(y1 - y0, _stepsPerMmY);
    long xStep = _mmToSteps(resX, _stepsPerMmX);
    long yStep = _mmToSteps(resY, _stepsPerMmY);

    if (xStep < 1) xStep = 1;
    if (yStep < 1) yStep = 1;

    _totalFastSteps = _scanAlongY ? ySteps : xSteps;
    _totalSlowSteps = _scanAlongY ? xSteps : ySteps;
    _fastStepSize = _scanAlongY ? yStep : xStep;
    _slowStepSize = _scanAlongY ? xStep : yStep;

    // 快速轴总步数截断到步进网格，消除锯齿状错位（慢速轴不截断，末行钳位）
    _totalFastSteps = (_totalFastSteps / _fastStepSize) * _fastStepSize;
    if (_totalFastSteps == 0) _totalFastSteps = _fastStepSize;

    _totalLines = (_totalSlowSteps / _slowStepSize) + 1;
    _totalPoints = _totalLines * ((_totalFastSteps / _fastStepSize) + 1);

    _targetFastStep = 0;
    _targetSlowStep = 0;
    _currentLine = 0;
    _pointScan = !isLineScan;
    _lineScanActive = isLineScan;

    long zSteps = _mmToSteps(pz, _stepsPerMmZ);
    long xStartSteps = _mmToSteps(x0, _stepsPerMmX);
    long yStartSteps = _mmToSteps(y0, _stepsPerMmY);

    _homeOffsetX = _x->getPosition();
    _homeOffsetY = _y->getPosition();
    _homeOffsetZ = _z->getPosition();

    _startStepsX = xStartSteps;
    _startStepsY = yStartSteps;
    _startStepsZ = zSteps;

    // 三轴同时移动到扫描原点
    _x->setSpeed(spd);
    _y->setSpeed(spd);
    _z->setSpeed(spd);
    _x->enable();
    _y->enable();
    _z->enable();
    _x->moveTo(_homeOffsetX + xStartSteps);
    _y->moveTo(_homeOffsetY + yStartSteps);
    _z->moveTo(_homeOffsetZ + zSteps);
    _phase = PHASE_MOVE_Z;
}

void Scanner::_startPointScan(const String& cmd)
{
    _startScanCommon(cmd, false);
}

void Scanner::_startLineScan(const String& cmd)
{
    _startScanCommon(cmd, true);
}

void Scanner::_cmdHome()
{
    _x->stop();
    _y->stop();
    _z->stop();

    _pointScan = false;
    _lineScanActive = false;
    _phase = PHASE_IDLE;

    // 使用安全速度归零
    _x->setSpeed(MOTOR_DEFAULT_SPEED_MMPS);
    _y->setSpeed(MOTOR_DEFAULT_SPEED_MMPS);
    _z->setSpeed(MOTOR_DEFAULT_SPEED_MMPS);

    _x->enable();
    _y->enable();
    _z->enable();
    // 坐标系平移:令归零目标(扫描前物理位置)对应新软件坐标 0
    // 到位后坐标即归零,后续 move 的 [0,平台] 钳位不会因残留的负坐标误触发
    _x->setPosition(_x->getPosition() + _startStepsX);
    _y->setPosition(_y->getPosition() + _startStepsY);
    _z->setPosition(_z->getPosition() + _startStepsZ);
    _x->moveTo(0);
    _y->moveTo(0);
    _z->moveTo(0);

    _homeOffsetX = 0;
    _homeOffsetY = 0;
    _homeOffsetZ = 0;
    _startStepsX = 0;
    _startStepsY = 0;
    _startStepsZ = 0;
}

void Scanner::_cmdMove(const String& cmd)
{
    static const float AXIS_NOT_SET = -999.0f;

    _x->stop();
    _y->stop();
    _z->stop();

    float mx = _parseFloat(cmd, "x", AXIS_NOT_SET);
    float my = _parseFloat(cmd, "y", AXIS_NOT_SET);
    float mz = _parseFloat(cmd, "z", AXIS_NOT_SET);
    float spd = _parseFloat(cmd, "speed", _speed);

    if (spd > 0) setSpeed(spd);

    long platformStepsX = _mmToSteps(_platformX, _stepsPerMmX);
    long platformStepsY = _mmToSteps(_platformY, _stepsPerMmY);
    long platformStepsZ = _mmToSteps(_platformZ, _stepsPerMmZ);

    if (mx > AXIS_NOT_SET)
    {
        long targetX = _x->getPosition() + _mmToSteps(mx, _stepsPerMmX);
        if (targetX < 0) targetX = 0;
        if (targetX > platformStepsX) targetX = platformStepsX;
        _x->enable();
        _x->moveTo(targetX);
    }
    if (my > AXIS_NOT_SET)
    {
        long targetY = _y->getPosition() + _mmToSteps(my, _stepsPerMmY);
        if (targetY < 0) targetY = 0;
        if (targetY > platformStepsY) targetY = platformStepsY;
        _y->enable();
        _y->moveTo(targetY);
    }
    if (mz > AXIS_NOT_SET)
    {
        long targetZ = _z->getPosition() + _mmToSteps(mz, _stepsPerMmZ);
        if (targetZ < 0) targetZ = 0;
        if (targetZ > platformStepsZ) targetZ = platformStepsZ;
        _z->enable();
        _z->moveTo(targetZ);
    }
}

void Scanner::_cmdStop()
{
    if (_x) { _x->stop(); _x->disable(); }
    if (_y) { _y->stop(); _y->disable(); }
    if (_z) { _z->stop(); }  // Z 轴锁定，不释放使能
    _phase = PHASE_IDLE;
    _pointScan = false;
    _lineScanActive = false;
}

void Scanner::_cmdConfig(const String& cmd)
{
    static const float MAX_PLATFORM_MM = 9999.0f;
    float px = _parseFloat(cmd, "x", -1);
    float py = _parseFloat(cmd, "y", -1);
    float pz = _parseFloat(cmd, "z", -1);
    if (px > 0) _platformX = (px > MAX_PLATFORM_MM) ? MAX_PLATFORM_MM : px;
    if (py > 0) _platformY = (py > MAX_PLATFORM_MM) ? MAX_PLATFORM_MM : py;
    if (pz > 0) _platformZ = (pz > MAX_PLATFORM_MM) ? MAX_PLATFORM_MM : pz;
}

void Scanner::_cmdDefect(const String& cmd)
{
    int mode = (int)_parseFloat(cmd, "enable", -1);
    if (mode < 0) return;

    if (mode)
    {
        filter.setWindowSize(FILTER_WINDOW_SIZE_DEFECT);
        Serial.println(F("DEFECT_MODE=ON (window=3)"));
        Serial0.println(F("DEFECT_MODE=ON (window=3)"));
    }
    else
    {
        filter.setWindowSize(FILTER_WINDOW_SIZE);
        Serial.println(F("DEFECT_MODE=OFF (window=8)"));
        Serial0.println(F("DEFECT_MODE=OFF (window=8)"));
    }
}

void Scanner::_cmdWifi(const String& cmd)
{
    String ssid = _parseStr(cmd, "ssid");
    String pass = _parseStr(cmd, "password");
    if (ssid.length() == 0)
    {
        Serial.println("ERROR: WiFi SSID required");
        Serial0.println("ERROR: WiFi SSID required");
        return;
    }
    if (_wifiReconfigureCb)
        _wifiReconfigureCb(ssid.c_str(), pass.c_str(), WIFI_TCP_PORT);
    else
    {
        Serial.println("ERROR: WiFi reconfigure unavailable (no callback)");
        Serial0.println("ERROR: WiFi reconfigure unavailable (no callback)");
    }
}

void Scanner::_emitData(bool useGridPosition, long fastStepsOverride, float fieldValue)
{
    // 优先使用调用者传入的目标网格位置（PHASE_LINE_FAST 追赶采样），
    // 否则读取快速轴电机当前位置并对齐到分辨率网格
    long fastSteps;
    if (useGridPosition)
    {
        fastSteps = fastStepsOverride;  // 已经是网格对齐的位置
    }
    else
    {
        fastSteps = _fast()->getPosition();
        // 将位置对齐到分辨率网格，确保采样点坐标落在预定网格上
        if (_fastStepSize > 0)
        {
            long half = _fastStepSize / 2;
            if (fastSteps >= 0)
                fastSteps = ((fastSteps + half) / _fastStepSize) * _fastStepSize;
            else
                fastSteps = -(((-fastSteps + half) / _fastStepSize) * _fastStepSize);
        }
    }

    float fastSpm = _scanAlongY ? _stepsPerMmY : _stepsPerMmX;
    float slowSpm = _scanAlongY ? _stepsPerMmX : _stepsPerMmY;

    float fastMm = _stepsToMm(fastSteps, fastSpm);

    // 线扫描时慢速轴电机静止，直接用目标位置避免 getPosition() 的 ±1 步抖动
    // 保证同行所有点慢速轴坐标完全一致，热力图连续无隙
    float slowMm;
    if (_lineScanActive)
        slowMm = _stepsToMm(_targetSlowStep, slowSpm);
    else
        slowMm = _stepsToMm(_slow()->getPosition(), slowSpm);

    float x = _scanAlongY ? slowMm : fastMm;
    float y = _scanAlongY ? fastMm : slowMm;

    float z = _stepsToMm(_z->getPosition(), _stepsPerMmZ);

    char buf[64];
    snprintf(buf, sizeof(buf), "SCAN,X=%.3f,Y=%.3f,Z=%.3f,B=%.3f",
             x, y, z, fieldValue);
    _pushOutput(String(buf));
}

void Scanner::_completeScan()
{
    if (_x) { _x->disable(); }
    if (_y) _y->disable();
    // Z 轴全局锁定，扫描完成后保持使能
    _phase = PHASE_COMPLETE;
    _pointScan = false;
    _lineScanActive = false;

    // 报告缓冲区溢出（如果有）
    if (_overflowCount > 0)
    {
        char warn[32];
        snprintf(warn, sizeof(warn), "SCAN,OVERFLOW=%d", _overflowCount);
        _pushOutput(warn);
        _overflowCount = 0;
    }

    _pushOutput("SCAN,DONE");
}

long Scanner::_mmToSteps(float mm, float spm)
{
    return (long)(mm * spm + 0.5f);
}

float Scanner::_stepsToMm(long steps, float spm)
{
    return (float)steps / spm;
}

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
    return valStr.toFloat();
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
