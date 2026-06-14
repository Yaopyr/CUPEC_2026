// 扫描控制器实现
// 核心状态机驱动三轴自动扫描平台，支持点扫描和线扫描两种模式
//
// 关键设计：
//   1. X 轴回零单向扫描 — 每行从零点正向扫描，行间快速返回不采样，消除蛇形锯齿
//   2. 线扫描位置追赶采样 — 用纯软件计数器 _nextLineSampleX 决定采样时机，
//      不依赖电机位置反馈或定时器，确保每个网格点都有数据且坐标精确
//   3. 环形输出缓冲 — 解耦采样线程和发送线程，避免串口阻塞导致丢步
//   4. Stepper 速度补偿 — 与 stepper.cpp moveTo() 保持一致，钳位时预留余量
//      补偿表：≤1000Hz=0%, 1001-2500Hz=+5.0%, >2500Hz=+4.3%

#include "scanner.h"
#include "wifi_server.h"

Scanner::Scanner()
    : _x(nullptr)
    , _y(nullptr)
    , _z(nullptr)
    , _phase(PHASE_IDLE)
    , _platformX(SCAN_PLATFORM_X_MM)
    , _platformY(SCAN_PLATFORM_Y_MM)
    , _platformZ(SCAN_PLATFORM_Z_MM)
    , _resolution(SCAN_DEFAULT_RESOLUTION_MM)
    , _speed(MOTOR_DEFAULT_FREQ_HZ)
    , _totalXSteps(0)
    , _totalYSteps(0)
    , _xStepSize(1)
    , _yStepSize(1)
    , _targetXStep(0)
    , _targetYStep(0)
    , _currentYLine(0)
    , _totalYLines(0)
    , _xDirection(1)
    , _pointScan(false)
    , _lineScanActive(false)
    , _dwellStartMs(0)
    , _settleStartMs(0)
    , _lastFieldValue(0)
    , _nextLineSampleX(0)
    , _outputHead(0)
    , _outputTail(0)
    , _outputCount(0)
    , _homeOffsetX(0)
    , _homeOffsetY(0)
    , _homeOffsetZ(0)
    , _stepsPerMmX(MOTOR_STEPS_PER_MM_X)
    , _stepsPerMmY(MOTOR_STEPS_PER_MM_Y)
    , _stepsPerMmZ(MOTOR_STEPS_PER_MM_Z)
    , _returnSpeed(MOTOR_RETURN_FREQ_HZ)
    , _scanDecelEnabled(true)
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
            _x->setDecelEnabled(_scanDecelEnabled);
            _y->setDecelEnabled(_scanDecelEnabled);
            if (_lineScanActive)
            {
                _phase = PHASE_LINE_X;
                _x->moveTo(_totalXSteps);
                _nextLineSampleX = 0;  // 从原点开始采样
            }
            else
            {
                _phase = PHASE_MOVE_X;
                _x->moveTo(0);
            }
        }
        break;

    case PHASE_MOVE_X:
        if (!_x->isMoving())
        {
            _dwellStartMs = millis();
            _phase = PHASE_DWELL;
        }
        break;

    case PHASE_DWELL:
        if (millis() - _dwellStartMs >= DWELL_MS)
        {
            _emitData();

            _targetXStep += _xDirection * _xStepSize;

            if (_xDirection > 0 && _targetXStep > _totalXSteps)
            {
                _phase = PHASE_STEP_Y;
                _currentYLine++;
                if (_currentYLine >= _totalYLines)
                {
                    _completeScan();
                }
                else
                {
                    _targetYStep += _yStepSize;
                    _y->moveTo(_targetYStep);
                    // X单向扫描：方向保持正向，待快速返回零点
                }
            }
            else if (_xDirection < 0 && _targetXStep < 0)
            {
                _phase = PHASE_STEP_Y;
                _currentYLine++;
                if (_currentYLine >= _totalYLines)
                {
                    _completeScan();
                }
                else
                {
                    _targetYStep += _yStepSize;
                    _y->moveTo(_targetYStep);
                    _xDirection = 1;
                    _targetXStep = 0;
                }
            }
            else
            {
                _phase = PHASE_MOVE_X;
                _x->moveTo(_targetXStep);
            }
        }
        break;

    case PHASE_STEP_Y:
        if (!_y->isMoving())
        {
            _settleStartMs = millis();
            _phase = PHASE_SETTLE;
        }
        break;

    case PHASE_SETTLE:
        // Y走完后等150ms让X电机机械振荡衰减再反转，避免三声连续冲击
        if (millis() - _settleStartMs >= SETTLE_MS)
        {
            // 线扫描与点扫描统一：X轴快速返回零点，下一行重新正向扫描
            // 单向扫描消除蛇形锯齿，且返回期间不采集数据
            _phase = PHASE_X_RETURN;
            _x->setDecelEnabled(_scanDecelEnabled);
            _x->setSpeed(_returnSpeed);
            _x->moveTo(0);
        }
        break;

    case PHASE_X_RETURN:
        // X轴快速返回零点，期间不采集数据
        if (!_x->isMoving())
        {
            // 强制归零软件位置，消除浮点累积漂移
            _x->setPosition(0);
            _x->setSpeed(_speed);
            _xDirection = 1;
            if (_lineScanActive)
            {
                // 线扫描：返回零点后开始下一行正向扫描
                _phase = PHASE_LINE_X;
                _x->moveTo(_totalXSteps);
                _nextLineSampleX = 0;
            }
            else
            {
                // 点扫描：返回零点后进入逐点移动
                _targetXStep = 0;
                _phase = PHASE_MOVE_X;
                _x->moveTo(0);
            }
        }
        break;

    case PHASE_LINE_X:
        {
            // X轴回零单向扫描：始终正向采集，行间由 PHASE_X_RETURN 快速返回
            // 基于位置的追赶采样：每帧 while(true) 追赶所有已被电机越过的网格位置，
            // 确保每个 _xStepSize 网格点都有数据，不依赖定时器也不遗漏
            long curX = _x->getPosition();
            while (true)
            {
                if (curX < _nextLineSampleX) break;

                _emitData(_nextLineSampleX);
                _nextLineSampleX += _xStepSize;

                if (_nextLineSampleX > _totalXSteps)
                {
                    _nextLineSampleX = _totalXSteps + 1;
                    break;
                }
            }

            if (!_x->isMoving())
            {
                _phase = PHASE_STEP_Y;
                _currentYLine++;
                if (_currentYLine >= _totalYLines)
                {
                    _completeScan();
                }
                else
                {
                    if (_currentYLine == _totalYLines - 1)
                        _targetYStep = _totalYSteps;
                    else
                        _targetYStep += _yStepSize;
                    _y->moveTo(_targetYStep);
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
    else if (cmdType == "decel")
    {
        _cmdDecel(cmd);
    }
    else if (cmdType == "wifi")
    {
        _cmdWifi(cmd);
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

    long totalPoints = _totalYLines * ((_totalXSteps / _xStepSize) + 1);
    long completedPoints = _currentYLine * ((_totalXSteps / _xStepSize) + 1)
                         + ((_targetXStep >= 0 ? _targetXStep : 0) / _xStepSize);
    if (completedPoints > totalPoints) completedPoints = totalPoints;
    return (float)completedPoints / (float)totalPoints;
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

void Scanner::setSpeed(float freqHz)
{
    if (freqHz < MOTOR_MIN_FREQ_HZ) freqHz = MOTOR_MIN_FREQ_HZ;
    if (freqHz > MOTOR_MAX_FREQ_HZ) freqHz = MOTOR_MAX_FREQ_HZ;
    _speed = freqHz;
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

void Scanner::setFieldValue(float field)
{
    _lastFieldValue = field;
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
    if (_outputCount >= _bufSize) return;  // 缓冲区满则丢弃
    _outputBuffer[_outputHead] = data;
    _outputHead = (_outputHead + 1) % _bufSize;
    _outputCount++;
}

void Scanner::_startPointScan(const String& cmd)
{
    // Parse start/end with backward compat (old "x"/"y" = end range from 0)
    float x0 = _parseFloat(cmd, "x0", 0);
    float x1 = _parseFloat(cmd, "x1", -1);
    float y0 = _parseFloat(cmd, "y0", 0);
    float y1 = _parseFloat(cmd, "y1", -1);
    float pz = _parseFloat(cmd, "z", 0);
    float resX = _parseFloat(cmd, "resx", _parseFloat(cmd, "res", _resolution));
    float resY = _parseFloat(cmd, "resy", _parseFloat(cmd, "res", _resolution));
    float spd = _parseFloat(cmd, "speed", _speed);
    float rspd = _parseFloat(cmd, "returnspeed", MOTOR_RETURN_FREQ_HZ);

    if (rspd < MOTOR_MIN_FREQ_HZ) rspd = MOTOR_MIN_FREQ_HZ;
    if (rspd > MOTOR_MAX_FREQ_HZ) rspd = MOTOR_MAX_FREQ_HZ;
    _returnSpeed = rspd;

    // Backward compat: if x1 not set, use old "x" field
    if (x1 < 0) x1 = _parseFloat(cmd, "x", _platformX);
    if (y1 < 0) y1 = _parseFloat(cmd, "y", _platformY);

    // Clamp
    if (x0 < 0) x0 = 0;
    if (y0 < 0) y0 = 0;
    if (x1 > _platformX) x1 = _platformX;
    if (y1 > _platformY) y1 = _platformY;
    if (x0 > x1) x0 = x1;
    if (y0 > y1) y0 = y1;
    if (pz > _platformZ) pz = _platformZ;

    setSpeed(spd);

    float scanX = x1 - x0;
    float scanY = y1 - y0;

    _totalXSteps = _mmToSteps(scanX, _stepsPerMmX);
    _totalYSteps = _mmToSteps(scanY, _stepsPerMmY);
    _xStepSize = _mmToSteps(resX, _stepsPerMmX);
    _yStepSize = _mmToSteps(resY, _stepsPerMmY);

    if (_xStepSize < 1) _xStepSize = 1;
    if (_yStepSize < 1) _yStepSize = 1;

    _totalYLines = (_totalYSteps / _yStepSize) + 1;

    _targetXStep = 0;
    _targetYStep = 0;
    _currentYLine = 0;
    _xDirection = 1;
    _pointScan = true;
    _lineScanActive = false;

    long zSteps = _mmToSteps(pz, _stepsPerMmZ);
    long xStartSteps = _mmToSteps(x0, _stepsPerMmX);
    long yStartSteps = _mmToSteps(y0, _stepsPerMmY);

    _homeOffsetX = _x->getPosition();
    _homeOffsetY = _y->getPosition();
    _homeOffsetZ = _z->getPosition();

    // Move all axes to scan origin (x0,y0,z) simultaneously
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

void Scanner::_startLineScan(const String& cmd)
{
    float x0 = _parseFloat(cmd, "x0", 0);
    float x1 = _parseFloat(cmd, "x1", -1);
    float y0 = _parseFloat(cmd, "y0", 0);
    float y1 = _parseFloat(cmd, "y1", -1);
    float pz = _parseFloat(cmd, "z", 0);
    float resX = _parseFloat(cmd, "resx", _parseFloat(cmd, "res", _resolution));
    float resY = _parseFloat(cmd, "resy", _parseFloat(cmd, "res", _resolution));
    float spd = _parseFloat(cmd, "speed", _speed);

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

    float scanX = x1 - x0;
    float scanY = y1 - y0;

    _totalXSteps = _mmToSteps(scanX, _stepsPerMmX);
    _totalYSteps = _mmToSteps(scanY, _stepsPerMmY);
    _xStepSize = _mmToSteps(resX, _stepsPerMmX);
    _yStepSize = _mmToSteps(resY, _stepsPerMmY);

    if (_xStepSize < 1) _xStepSize = 1;
    if (_yStepSize < 1) _yStepSize = 1;

    // X 总步数截断到步进网格，确保正反向扫描终点对齐
    // 消除奇数行与偶数行之间因不对齐导致的锯齿状错位
    _totalXSteps = (_totalXSteps / _xStepSize) * _xStepSize;
    if (_totalXSteps == 0) _totalXSteps = _xStepSize;

    _totalYLines = (_totalYSteps / _yStepSize) + 1;

    _targetXStep = 0;
    _targetYStep = 0;
    _currentYLine = 0;
    _xDirection = 1;
    _pointScan = false;
    _lineScanActive = true;

    long zSteps = _mmToSteps(pz, _stepsPerMmZ);
    long xStartSteps = _mmToSteps(x0, _stepsPerMmX);
    long yStartSteps = _mmToSteps(y0, _stepsPerMmY);

    _homeOffsetX = _x->getPosition();
    _homeOffsetY = _y->getPosition();
    _homeOffsetZ = _z->getPosition();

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

void Scanner::_cmdHome()
{
    _x->stop();
    _y->stop();
    _z->stop();

    _pointScan = false;
    _lineScanActive = false;
    _phase = PHASE_IDLE;

    _x->setPosition(_x->getPosition() + _homeOffsetX);
    _y->setPosition(_y->getPosition() + _homeOffsetY);

    _x->enable();
    _y->enable();
    _z->enable();
    _x->moveTo(0);
    _y->moveTo(0);
    _z->moveTo(0);

    _homeOffsetX = 0;
    _homeOffsetY = 0;
    _homeOffsetZ = 0;
}

void Scanner::_cmdMove(const String& cmd)
{
    _x->stop();
    _y->stop();
    _z->stop();

    float mx = _parseFloat(cmd, "x", -999);
    float my = _parseFloat(cmd, "y", -999);
    float mz = _parseFloat(cmd, "z", -999);
    float spd = _parseFloat(cmd, "speed", _speed);

    if (spd > 0) setSpeed(spd);

    long platformStepsX = _mmToSteps(_platformX, _stepsPerMmX);
    long platformStepsY = _mmToSteps(_platformY, _stepsPerMmY);
    long platformStepsZ = _mmToSteps(_platformZ, _stepsPerMmZ);

    if (mx > -999)
    {
        long targetX = _x->getPosition() + _mmToSteps(mx, _stepsPerMmX);
        if (targetX < 0) targetX = 0;
        if (targetX > platformStepsX) targetX = platformStepsX;
        _x->enable();
        _x->moveTo(targetX);
    }
    if (my > -999)
    {
        long targetY = _y->getPosition() + _mmToSteps(my, _stepsPerMmY);
        if (targetY < 0) targetY = 0;
        if (targetY > platformStepsY) targetY = platformStepsY;
        _y->enable();
        _y->moveTo(targetY);
    }
    if (mz > -999)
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
    if (_x) { _x->setDecelEnabled(false); _x->stop(); _x->disable(); }
    if (_y) { _y->stop(); _y->disable(); }
    if (_z) { _z->stop(); _z->disable(); }
    _phase = PHASE_IDLE;
    _pointScan = false;
    _lineScanActive = false;
}

void Scanner::_cmdConfig(const String& cmd)
{
    float px = _parseFloat(cmd, "x", -1);
    float py = _parseFloat(cmd, "y", -1);
    float pz = _parseFloat(cmd, "z", -1);
    if (px > 0) _platformX = px;
    if (py > 0) _platformY = py;
    if (pz > 0) _platformZ = pz;
}

void Scanner::_cmdDecel(const String& cmd)
{
    float val = _parseFloat(cmd, "on", 0);
    _scanDecelEnabled = (val > 0);
    // 立即应用到所有电机（扫描/手动模式均生效）
    if (_x) _x->setDecelEnabled(_scanDecelEnabled);
    if (_y) _y->setDecelEnabled(_scanDecelEnabled);
    if (_z) _z->setDecelEnabled(_scanDecelEnabled);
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
    wifiServer.reconfigure(ssid.c_str(), pass.c_str(), WIFI_TCP_PORT);
}

void Scanner::_emitData(long xStepsOverride)
{
    // 优先使用调用者传入的目标网格位置（PHASE_LINE_X 追赶采样），
    // 否则读取电机当前位置并对齐到分辨率网格
    long xSteps;
    if (xStepsOverride >= 0)
    {
        xSteps = xStepsOverride;  // 已经是网格对齐的位置
    }
    else
    {
        xSteps = _x->getPosition();
        // 将位置对齐到分辨率网格，确保采样点坐标落在预定网格上
        if (_xStepSize > 0)
        {
            long half = _xStepSize / 2;
            if (xSteps >= 0)
                xSteps = ((xSteps + half) / _xStepSize) * _xStepSize;
            else
                xSteps = -(((-xSteps + half) / _xStepSize) * _xStepSize);
        }
    }

    float x = _stepsToMm(xSteps, _stepsPerMmX);

    // 线扫描时 Y 电机静止，直接用目标位置避免 getPosition() 的 ±1 步抖动
    // 保证同行所有点 Y 坐标完全一致，热力图连续无隙
    float y;
    if (_lineScanActive)
        y = _stepsToMm(_targetYStep, _stepsPerMmY);
    else
        y = _stepsToMm(_y->getPosition(), _stepsPerMmY);

    float z = _stepsToMm(_z->getPosition(), _stepsPerMmZ);

    char buf[64];
    snprintf(buf, sizeof(buf), "SCAN,X=%.3f,Y=%.3f,Z=%.3f,B=%.3f",
             x, y, z, _lastFieldValue);
    _pushOutput(String(buf));
}

void Scanner::_completeScan()
{
    if (_x) { _x->setDecelEnabled(false); _x->disable(); }
    if (_y) _y->disable();
    if (_z) _z->disable();
    _phase = PHASE_COMPLETE;
    _pointScan = false;
    _lineScanActive = false;

    _pushOutput("SCAN,DONE");
}

long Scanner::_mmToSteps(float mm, float spm)
{
    return (long)(mm * spm);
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
