#include "scanner.h"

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
            if (_lineScanActive)
            {
                _phase = PHASE_LINE_X;
                _targetXStep = (_xDirection > 0) ? _totalXSteps : 0;
                _x->moveTo(_targetXStep);
                // 从当前 X 端点的最近网格位置开始采样
                _nextLineSampleX = (_xDirection > 0) ? 0 : _totalXSteps;
            }
            else
            {
                // 点扫描：X轴快速返回零点（不采集数据）
                _phase = PHASE_X_RETURN;
                _x->setDecelEnabled(_scanDecelEnabled);
                _x->setSpeed(_returnSpeed);
                _x->moveTo(0);
            }
        }
        break;

    case PHASE_X_RETURN:
        // X轴快速返回零点，期间不采集数据
        if (!_x->isMoving())
        {
            // 返回完成，恢复扫描速度，开始下一行正向扫描
            _x->setSpeed(_speed);
            _xDirection = 1;
            _targetXStep = 0;
            _phase = PHASE_MOVE_X;
            _x->moveTo(0);
        }
        break;

    case PHASE_LINE_X:
        {
            // 基于位置的追赶采样：
            // 用网格目标位置（_nextLineSampleX）而非电机当前位置作为采样坐标，
            // 确保每个分辨率网格位置都有数据点，热力图完整连续
            long curX = _x->getPosition();
            while (true)
            {
                bool pastSample = (_xDirection > 0) ? (curX >= _nextLineSampleX)
                                                    : (curX <= _nextLineSampleX);
                if (!pastSample) break;

                _emitData(_nextLineSampleX);
                _nextLineSampleX += _xDirection * _xStepSize;

                // 超出扫描范围：设一个电机永远到达不了的值以跳出循环
                // 电机停在边界时 _emitData() (line end) 会采集最后一个数据点
                if (_xDirection > 0 && _nextLineSampleX > _totalXSteps)
                {
                    _nextLineSampleX = _totalXSteps + 1;
                    break;
                }
                else if (_xDirection < 0 && _nextLineSampleX < 0)
                {
                    _nextLineSampleX = -1;
                    break;
                }
            }

            if (!_x->isMoving())
            {
                // while 循环已覆盖全部网格点，不再额外发射 raw motor position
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
                    _xDirection = -_xDirection;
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
    float y = _stepsToMm(_y->getPosition(), _stepsPerMmY);
    float z = _stepsToMm(_z->getPosition(), _stepsPerMmZ);

    char buf[64];
    snprintf(buf, sizeof(buf), "SCAN,X=%.1f,Y=%.1f,Z=%.1f,B=%.3f",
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
