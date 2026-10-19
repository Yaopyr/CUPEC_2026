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
    , _platformYMin(SCAN_PLATFORM_Y_MIN_MM)
    , _platformYMax(SCAN_PLATFORM_Y_MAX_MM)
    , _platformZ(SCAN_PLATFORM_Z_MM)
    , _resolution(SCAN_DEFAULT_RESOLUTION_MM)
    , _speed(MOTOR_DEFAULT_SPEED_MMPS)
    , _liftMm(0)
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
    , _returnCorrected(false)
    , _returnHitLogged(false)
    , _lastFieldValue(NAN)
    , _lastFieldValueBx(NAN)
    , _lastFieldUpdateMs(0)
    , _nextLineSample(0)
    , _dwellFieldSum(0)
    , _dwellSampleCount(0)
    , _dwellFieldSumBx(0)
    , _dwellSampleCountBx(0)
    , _outputHead(0)
    , _outputTail(0)
    , _outputCount(0)
    , _overflowCount(0)
    , _totalPoints(0)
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
    // PHASE_MOVE_XY: X/Y 并行移动到扫描原点 (x0,y0);到位后归零软件坐标,
    // 然后 Z 以对刀速度负向下降找样品(相电流判堵转)
    case PHASE_MOVE_XY:
        if (!_x->isMoving() && !_y->isMoving())
        {
            _x->setPosition(0);
            _y->setPosition(0);
            _x->setSpeed(_speed);
            _y->setSpeed(_speed);
            _z->setSpeed(MOTOR_PROBE_SPEED_MMPS);
            _z->searchTo(_z->getPosition() - _mmToSteps(_platformZ + MOTOR_HOME_MARGIN_MM, _stepsPerMmZ),
                         true, MOTOR_PROBE_STALL_CURRENT_MA);
            _phase = PHASE_Z_APPROACH;
        }
        break;

    // PHASE_Z_APPROACH: Z 负向下降对刀,直至相电流判堵转(探针接触样品)
    case PHASE_Z_APPROACH:
        if (!_z->isMoving())
        {
            if (_z->searchHit())
            {
                _z->moveTo(_z->getPosition() + _mmToSteps(_liftMm, _stepsPerMmZ));
                _phase = PHASE_Z_LIFT;
            }
            else
            {
                Serial.println("ERROR: Z 轴对刀失败:搜索行程内未检测到样品接触,扫描中止(可点归零把 Z 抬回顶部)");
                Serial0.println("ERROR: Z 轴对刀失败:搜索行程内未检测到样品接触,扫描中止(可点归零把 Z 抬回顶部)");
                _x->stop(); _x->disable();
                _y->stop(); _y->disable();
                _pointScan = false;
                _lineScanActive = false;
                _phase = PHASE_IDLE;
            }
        }
        break;

    // PHASE_Z_LIFT: 提离到位,扫描面定义为 Z=0,开始栅格扫描
    case PHASE_Z_LIFT:
        if (!_z->isMoving())
        {
            _z->setPosition(0);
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
            _dwellFieldSumBx = 0.0f;
            _dwellSampleCountBx = 0;
            _phase = PHASE_DWELL;
        }
        break;

    case PHASE_DWELL:
        {
            // 驻留期内累积每帧的原始值，结束时取平均，充分利用 200ms 驻留时间
            // 跳过 NAN 值（传感器故障或饱和），防止污染统计均值和滤波器恢复
            if (!isnan(_lastFieldValue))
            {
                _dwellFieldSum += _lastFieldValue;
                _dwellSampleCount++;
            }
            if (!isnan(_lastFieldValueBx))
            {
                _dwellFieldSumBx += _lastFieldValueBx;
                _dwellSampleCountBx++;
            }
            if (millis() - _dwellStartMs >= DWELL_MS)
            {
                float avgField = (_dwellSampleCount > 0)
                    ? _dwellFieldSum / (float)_dwellSampleCount
                    : _lastFieldValue;
                float avgFieldBx = (_dwellSampleCountBx > 0)
                    ? _dwellFieldSumBx / (float)_dwellSampleCountBx
                    : _lastFieldValueBx;
                _emitData(false, 0, avgField, avgFieldBx);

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
            // 线扫描与点扫描统一：快速轴以扫描速度单程跑回零点，下一行重新正向扫描
            // (单向扫描消除蛇形锯齿,返回期间不采集数据)。
            // 判到位用堵转搜索(与归零同一判据):零点就是归零时"顶住止点"的位置(见 PHASE_HOME_ALL),
            // 纯 moveTo 要驱动器精确到达该压入点并回报到位标志,而顶住时误差永不清零、到位标志不来
            // —— 只能等 2×预估时长+2s 超时(实测卡 20 余秒)。
            // ⚠ 目标必须越过零点 MOTOR_RETURN_MARGIN_MM:驱动器够不到目标才会持续顶住,相电流才涨得起来
            //   (归零靠 MOTOR_HOME_MARGIN_MM 同理,实测顶住时 1393~1779mA≫800mA);只顶到零点时顶到位就停,
            //   电流涨不到阈值,判不出堵转。
            // announce=首行播报:命中/未命中明细是阈值标定与现场排查的唯一正反馈,首行打一次,之后静默不刷屏
            _fast()->setSpeed(_speed);
            _fast()->searchTo(-_mmToSteps(MOTOR_RETURN_MARGIN_MM, _fastSpm()), !_returnHitLogged);
            _returnHitLogged = true;
            _returnCorrected = false;
            _phase = PHASE_FAST_RETURN;
        }
        break;

    // PHASE_FAST_RETURN: 等待快速轴跑回零点(期间不采集数据)。三种结局:
    //   未命中(零点不在止点上,如扫描起点停在行程中间)= 搜索顶过了 2mm → 退回零点再收尾
    //   命中(顶住止点)→ 该处就是零点,重锚(逐行消除累积漂移)
    //   其余(途中卡阻 / 相电流读失败中止 / 超时兜底)→ 位置对不上就只告警,绝不静默改零点
    // 到位后先等机械稳定再反转方向,避免未停稳就开始正转记录数据
    case PHASE_FAST_RETURN:
        if (!_fast()->isMoving())
        {
            if (!_fast()->searchHit() && !_returnCorrected && _fast()->getPosition() <= 0)
            {
                // 未命中 + 位置已越过零点 = 零点在自由空间(搜索真的走到了越过零点的目标):
                // 退回零点。自由空间里纯 moveTo 必到位,不会卡。
                // (位置没越过零点的未命中是中止/超时兜底,不在这里修正 —— 落到下面告警,别白跑一趟顶压)
                _fast()->setSpeed(_speed);
                _fast()->moveTo(0);
                _returnCorrected = true;
            }
            else
            {
                long off = _fast()->getPosition();
                if (off < 0) off = -off;
                if (off <= _mmToSteps(MOTOR_RETURN_ANCHOR_TOL_MM, _fastSpm()))
                {
                    // 只有"顶住止点命中"才重锚:自由空间到点没有绝对物理基准,重锚会把驱动器
                    // 每次到位的残余误差逐行累加(零点静默走位)
                    if (_fast()->searchHit()) _fast()->setPosition(0);
                }
                else
                {
                    // 命中点离零点过远=返回途中卡阻;未命中却停在远处=相电流读失败中止/超时兜底。
                    // 两种情况都不能静默改零点(后果链见 PHASE_HOME_ALL 注释),只告警
                    Serial.printf("WARNING: 快速轴返回未到零点(距%.2fmm,命中=%d),未重锚 — 本行起点可疑,建议停止后重新归零\n",
                                  _stepsToMm(off, _fastSpm()), _fast()->searchHit() ? 1 : 0);
                    Serial0.printf("WARNING: 快速轴返回未到零点(距%.2fmm,命中=%d),未重锚\n",
                                   _stepsToMm(off, _fastSpm()), _fast()->searchHit() ? 1 : 0);
                }
                _settleStartMs = millis();
                _phase = PHASE_FAST_RETURN_SETTLE;
            }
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
            // 快速轴回零单向扫描：始终正向采集，行间由 PHASE_FAST_RETURN 跑回零点(不采样)
            // 基于位置的追赶采样：每帧 while(true) 追赶所有已被电机越过的网格位置，
            // 确保每个 _fastStepSize 网格点都有数据，不依赖定时器也不遗漏
            //
            // 现场值过期保护：若传感器超过 FIELD_TIMEOUT_MS 未更新（如 NAN 跳过），
            // 暂停发射等待传感器恢复，避免过期值污染多个网格点。
            // ⚠ 只包住发射:原先在此处直接 break 会把下面的行末判定一并跳过 —— 两路全 NAN 时
            // 快速轴跑完一行就卡在行末,状态机不再推进(慢速轴不步进、下一行也不开始)
            if (millis() - _lastFieldUpdateMs <= FIELD_TIMEOUT_MS)
            {
                long curFast = _fast()->getPosition();
                while (true)
                {
                    if (curFast < _nextLineSample) break;

                    // 成对快照:追赶跳点时同一拍的两个通道值一起复用,禁止跨拍拼配
                    _emitData(true, _nextLineSample, _lastFieldValue, _lastFieldValueBx);
                    _nextLineSample += _fastStepSize;

                    if (_nextLineSample > _totalFastSteps)
                    {
                        _nextLineSample = _totalFastSteps + 1;
                        break;
                    }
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

    // ==================== 物理归零(home 命令) ====================
    // 三轴同时做堵转搜索(总时长=最慢一轴,不再逐轴等待);全部停稳后统一判定与设坐标,
    // 任一段未命中由 _homeFail 收尾。⚠ 水平移动不再等 Z 先抬顶——归零前须确认探针不会与样品干涉
    case PHASE_HOME_ALL:
        if (!_x->isMoving() && !_y->isMoving() && !_z->isMoving())
        {
            if (!_x->searchHit()) { _homeFail('X'); break; }
            if (!_y->searchHit()) { _homeFail('Y'); break; }
            if (!_z->searchHit()) { _homeFail('Z'); break; }
            _x->setPosition(0);
            _z->setPosition(0);   // Z 顶止点 = 0
            // 堵转点定义为 +Y_HOME_OFFSET_MM,再退回该距离到零点
            _y->setPosition(_mmToSteps(Y_HOME_OFFSET_MM, _stepsPerMmY));
            _y->moveTo(0);
            _phase = PHASE_HOME_Y_BACKOFF;
        }
        break;

    case PHASE_HOME_Y_BACKOFF:
        if (!_y->isMoving())
        {
            _phase = PHASE_IDLE;
            Serial.println("HOME,DONE X=0 Y=0 Z=0");
            Serial0.println("HOME,DONE X=0 Y=0 Z=0");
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
        // 归零速度可选,缺省 MOTOR_HOME_SPEED_MMPS(兼容旧上位机)
        _cmdHome(_parseFloat(cmd, "speed", MOTOR_HOME_SPEED_MMPS));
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

bool Scanner::_isHoming() const
{
    return _phase >= PHASE_HOME_ALL && _phase <= PHASE_HOME_Y_BACKOFF;
}

float Scanner::getProgress() const
{
    if (_phase == PHASE_IDLE) return 0.0f;
    if (_phase == PHASE_COMPLETE) return 1.0f;
    if (_isHoming()) return 0.0f;  // 归零期间无扫描进度(避免 OLED 显示上次残留)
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

void Scanner::setPlatformSize(float x, float yMin, float yMax, float z)
{
    _platformX = x;
    _platformYMin = yMin;
    _platformYMax = yMax;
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
        // 溢出:计数 + 仅在本轮扫描第一次溢出时打印一次。
        // 原实现把打印放在成功入队路径上用 `_overflowCount == 1` 判首次:
        // 首次溢出后每一次成功入队(扫描期间 ≈100 条/s)都会重打两行,
        // 把 Serial0(115200) 的带宽吃光——正是要修的刷屏类问题
        _overflowCount++;
        if (_overflowCount == 1)
        {
            // 首次溢出：缓冲区已满,直接写串口报警(不经环形缓冲区)
            Serial.println("WARNING: Ring buffer overflow — data loss");
            Serial0.println("WARNING: Ring buffer overflow — data loss");
        }
        return;
    }
    _outputBuffer[_outputHead] = data;
    _outputHead = (_outputHead + 1) % _bufSize;
    _outputCount++;
}

void Scanner::_startScanCommon(const String& cmd, bool isLineScan)
{
    if (!_x || !_y || !_z) return;  // begin() 未调用则忽略

    // 归零进行中拒绝扫描:两套状态机会互相踩踏并发出假坐标
    if (_isHoming())
    {
        Serial.println("ERROR: 归零进行中,扫描命令已忽略(可先发 stop)");
        Serial0.println("ERROR: 归零进行中,扫描命令已忽略(可先发 stop)");
        return;
    }

    // Parse scan range with backward compat (old "x"/"y" = end range from 0)
    // Y 合法范围为 [Y下限,Y上限](含负值),缺省哨兵用 -9999 避免与负坐标冲突
    float x0 = _parseFloat(cmd, "x0", 0);
    float x1 = _parseFloat(cmd, "x1", -1);
    float y0 = _parseFloat(cmd, "y0", 0);
    float y1 = _parseFloat(cmd, "y1", -9999);
    float pz = _parseFloat(cmd, "z", 0);
    float resX = _parseFloat(cmd, "resx", _parseFloat(cmd, "res", _resolution));
    float resY = _parseFloat(cmd, "resy", _parseFloat(cmd, "res", _resolution));
    float spd = _parseFloat(cmd, "speed", _speed);
    String dirStr = _parseStr(cmd, "dir");

    if (x1 < 0) x1 = _parseFloat(cmd, "x", _platformX);
    if (y1 < -9998) y1 = _parseFloat(cmd, "y", _platformYMax);

    if (x0 < 0) x0 = 0;
    if (y0 < _platformYMin) y0 = _platformYMin;
    if (x1 > _platformX) x1 = _platformX;
    if (y1 > _platformYMax) y1 = _platformYMax;
    if (y1 < _platformYMin) y1 = _platformYMin;
    if (x0 > x1) x0 = x1;
    if (y0 > y1) y0 = y1;
    if (pz > _platformZ) pz = _platformZ;  // 提离距离上限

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
    // 溢出计数属于本轮扫描:上一轮若被 stop 打断(_cmdStop 不走 _completeScan)会残留 ≥1,
    // 不清零则本轮"首次溢出"判不成立、告警被静默吞掉
    _overflowCount = 0;
    // 同理:"首行返回播报"也属于本轮扫描,不清零则第二轮扫描的返回明细一行都不打
    _returnHitLogged = false;

    _liftMm = pz;  // 提离距离:Z 对刀接触样品后正向退回该距离

    long xStartSteps = _mmToSteps(x0, _stepsPerMmX);
    long yStartSteps = _mmToSteps(y0, _stepsPerMmY);

    // X/Y 先到扫描原点(Z 保持原位,到位后由 PHASE_Z_APPROACH 对刀下降)
    _x->setSpeed(spd);
    _y->setSpeed(spd);
    _x->enable();
    _y->enable();
    _z->enable();
    _x->moveTo(_x->getPosition() + xStartSteps);
    _y->moveTo(_y->getPosition() + yStartSteps);
    _phase = PHASE_MOVE_XY;
}

void Scanner::_startPointScan(const String& cmd)
{
    _startScanCommon(cmd, false);
}

void Scanner::_startLineScan(const String& cmd)
{
    _startScanCommon(cmd, true);
}

void Scanner::_cmdHome(float speedMmps)
{
    // 前置在线检查:离线轴的运动命令会被静默跳过(软件坐标还会被写成搜索目标值),
    // 并行归零下更要等其余轴搜完(12~21s)才报"未检测到堵转"——先查后动,失败原因一目了然
    if (!_x->isOnline() || !_y->isOnline() || !_z->isOnline())
    {
        Serial.printf("ERROR: 归零中止:%s%s%s轴电机离线 — 等待自动重探测(每5s)或检查接线后再试\n",
                      _x->isOnline() ? "" : "X ", _y->isOnline() ? "" : "Y ", _z->isOnline() ? "" : "Z ");
        Serial0.printf("ERROR: 归零中止:%s%s%s轴电机离线 — 等待自动重探测(每5s)或检查接线后再试\n",
                       _x->isOnline() ? "" : "X ", _y->isOnline() ? "" : "Y ", _z->isOnline() ? "" : "Z ");
        return;
    }

    _x->stop();
    _y->stop();
    _z->stop();

    _pointScan = false;
    _lineScanActive = false;

    // 使用安全速度做堵转搜索(缺省 MOTOR_HOME_SPEED_MMPS,可经 home 命令 "speed" 定制;
    // Stepper::setSpeed 内部钳位到 [MOTOR_MIN_SPEED_MMPS, MOTOR_MAX_SPEED_MMPS])
    _x->setSpeed(speedMmps);
    _y->setSpeed(speedMmps);
    _z->setSpeed(speedMmps);

    _x->enable();
    _y->enable();
    _z->enable();

    // 物理归零:三轴同时开始堵转搜索(总时长=最慢一轴);坐标设定与 Y 退让由状态机在
    // PHASE_HOME_ALL 全部停稳后统一执行
    _phase = PHASE_HOME_ALL;
    _x->searchTo(_x->getPosition() - _mmToSteps(_platformX + MOTOR_HOME_MARGIN_MM, _stepsPerMmX));
    // Y 行程不对称:取全程(Y_MAX-Y_MIN)+余量,保证从负端(-20)也能一次搜到正止点(+130)
    _y->searchTo(_y->getPosition() + _mmToSteps((_platformYMax - _platformYMin) + MOTOR_HOME_MARGIN_MM, _stepsPerMmY));
    _z->searchTo(_z->getPosition() + _mmToSteps(_platformZ + MOTOR_HOME_MARGIN_MM, _stepsPerMmZ));
}

// 归零失败收尾:停三轴(X/Y 释放使能,Z 保持锁定) + ERROR(串口监控可见) + 回空闲
void Scanner::_homeFail(char axis)
{
    _x->stop(); _x->disable();
    _y->stop(); _y->disable();
    _z->stop();
    _phase = PHASE_IDLE;
    _pointScan = false;
    _lineScanActive = false;
    Serial.printf("ERROR: %c 轴归零失败:搜索行程内未检测到堵转,检查机械/相电流阈值(MOTOR_STALL_CURRENT_MA)/电机在线\n", axis);
    Serial0.printf("ERROR: %c 轴归零失败:搜索行程内未检测到堵转,检查机械/相电流阈值(MOTOR_STALL_CURRENT_MA)/电机在线\n", axis);
}

void Scanner::_cmdMove(const String& cmd)
{
    static const float AXIS_NOT_SET = -999.0f;

    // 手动移动放弃进行中的归零(下面的 stop 会让归零状态机误判搜索失败)
    if (_isHoming())
    {
        _phase = PHASE_IDLE;
        Serial.println("归零被手动移动打断");
        Serial0.println("归零被手动移动打断");
    }

    _x->stop();
    _y->stop();
    _z->stop();

    float mx = _parseFloat(cmd, "x", AXIS_NOT_SET);
    float my = _parseFloat(cmd, "y", AXIS_NOT_SET);
    float mz = _parseFloat(cmd, "z", AXIS_NOT_SET);
    float spd = _parseFloat(cmd, "speed", _speed);

    if (spd > 0) setSpeed(spd);

    long platformStepsX = _mmToSteps(_platformX, _stepsPerMmX);
    long minStepsY = _mmToSteps(_platformYMin, _stepsPerMmY);
    long maxStepsY = _mmToSteps(_platformYMax, _stepsPerMmY);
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
        // Y 零点偏正止点一侧:软限位 [Y下限,Y上限]
        long targetY = _y->getPosition() + _mmToSteps(my, _stepsPerMmY);
        if (targetY < minStepsY) targetY = minStepsY;
        if (targetY > maxStepsY) targetY = maxStepsY;
        _y->enable();
        _y->moveTo(targetY);
    }
    if (mz > AXIS_NOT_SET)
    {
        // Z 顶部止点为零点:向下为负,软限位 [-平台Z, 0]
        long targetZ = _z->getPosition() + _mmToSteps(mz, _stepsPerMmZ);
        if (targetZ < -platformStepsZ) targetZ = -platformStepsZ;
        if (targetZ > 0) targetZ = 0;
        _z->enable();
        _z->moveTo(targetZ);
    }
}

// 立即停止(含归零/对刀中止:_phase 回 IDLE,Stepper::stop() 同时清搜索态)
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
    static const float NOT_SET = -1e9f;
    float px = _parseFloat(cmd, "x", -1);
    float py = _parseFloat(cmd, "y", NOT_SET);       // 旧字段:对称 ±py,兼容旧上位机
    float pyMin = _parseFloat(cmd, "ymin", NOT_SET); // 新字段:可只发其中一个
    float pyMax = _parseFloat(cmd, "ymax", NOT_SET);
    float pz = _parseFloat(cmd, "z", -1);

    if (px > 0) _platformX = (px > MAX_PLATFORM_MM) ? MAX_PLATFORM_MM : px;

    // 先应用旧字段,再让 ymin/ymax 覆盖:两者同时出现时以新字段为准
    if (py != NOT_SET && py > 0)
    {
        float half = (py > MAX_PLATFORM_MM) ? MAX_PLATFORM_MM : py;
        _platformYMin = -half;
        _platformYMax = half;
    }

    float newMin = (pyMin != NOT_SET) ? pyMin : _platformYMin;
    float newMax = (pyMax != NOT_SET) ? pyMax : _platformYMax;
    if (newMin < -MAX_PLATFORM_MM) newMin = -MAX_PLATFORM_MM;
    if (newMin >  MAX_PLATFORM_MM) newMin =  MAX_PLATFORM_MM;
    if (newMax < -MAX_PLATFORM_MM) newMax = -MAX_PLATFORM_MM;
    if (newMax >  MAX_PLATFORM_MM) newMax =  MAX_PLATFORM_MM;
    // 顺序不合理时不改(保留原值),避免把 Y 限位改成反的
    if ((pyMin != NOT_SET || pyMax != NOT_SET) && newMin < newMax)
    {
        _platformYMin = newMin;
        _platformYMax = newMax;
    }

    if (pz > 0) _platformZ = (pz > MAX_PLATFORM_MM) ? MAX_PLATFORM_MM : pz;
}

void Scanner::_cmdDefect(const String& cmd)
{
    int mode = (int)_parseFloat(cmd, "enable", -1);
    if (mode < 0) return;

    if (mode)
    {
        filter.setWindowSize(FILTER_WINDOW_SIZE_DEFECT);
        filterBx.setWindowSize(FILTER_WINDOW_SIZE_DEFECT);
        Serial.println(F("DEFECT_MODE=ON (window=3)"));
        Serial0.println(F("DEFECT_MODE=ON (window=3)"));
    }
    else
    {
        filter.setWindowSize(FILTER_WINDOW_SIZE);
        filterBx.setWindowSize(FILTER_WINDOW_SIZE);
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

void Scanner::_emitData(bool useGridPosition, long fastStepsOverride, float fieldB, float fieldBx)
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

    // buf[96]:平台可配到 9999mm,双值行最坏约 67 字节,原 64 会静默截断
    char buf[96];
    snprintf(buf, sizeof(buf), "SCAN,X=%.3f,Y=%.3f,Z=%.3f,B=%.3f,BX=%.3f",
             x, y, z, fieldB, fieldBx);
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
