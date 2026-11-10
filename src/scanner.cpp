// 扫描控制器实现
// 核心状态机驱动三轴自动扫描平台，支持点扫描和线扫描两种模式
//
// 关键设计：
//   1. 单向采样 — 每行快速轴只在前向 0→终点 时采样/发射 SCAN 数据；行末
//      慢轴进给，快速轴返回 0 的整段不采样、不计数（回程不产生数据点）。
//      这样每个网格行都来自同一方向，避免回程反向间隙/齿隙污染同一行。
//      返回 0 时若落在快轴负止点(X 扫 x0≈0 / Y 扫 y0≈0)，用一次越过零点的短堵转搜索收尾并
//      重锚 0(普通 moveTo(0) 会顶住止点卡死)；批次结束后的物理归零由上位机
//      统一执行。快速轴由命令参数 "dir" 选择（"x"=X轴/"y"=Y轴），状态机按
//      角色（快/慢轴）运转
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
    , _fastReversed(false)
    , _fastZeroAtStop(false)
    , _terminalZeroPoint(false)
    , _terminalZeroFallback(false)
    , _returnResolved(false)
    , _returnHitLogged(false)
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
    , _absOffsetStepsX(0)
    , _absOffsetStepsY(0)
    , _homed(false)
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

    // 扫描中任一轴离线/故障:Stepper 为了不让状态机死等,会把离线/超时/命令被拒
    // 当成"已到位"继续推进。这里消费故障并中止,ERROR 经环形缓冲走 Serial/Serial0/WiFi,
    // 否则扫描会带着假坐标跑完并发 SCAN,DONE。
    if (isScanning())
    {
        Stepper* axes[3] = {_x, _y, _z};
        const char axisNames[3] = {'X', 'Y', 'Z'};
        char msg[96];
        for (int i = 0; i < 3; i++)
        {
            if (!axes[i]->isOnline())
            {
                snprintf(msg, sizeof(msg), "%c 轴电机离线", axisNames[i]);
                _abortScan(String(msg));
                return;
            }
            const MotorFault fault = axes[i]->takeFault();
            if (fault != MotorFault::NONE)
            {
                snprintf(msg, sizeof(msg), "%c 轴故障:%s", axisNames[i], motorFaultName(fault));
                _abortScan(String(msg));
                return;
            }
        }
    }

    switch (_phase)
    {
    // PHASE_MOVE_XY: X/Y 并行移动到扫描原点 (x0,y0);到位后归零软件坐标,
    // 然后 Z 以对刀速度负向下降找样品(相电流判堵转)
    case PHASE_MOVE_XY:
        if (!_x->isMoving() && !_y->isMoving())
        {
            // 扫描原点先换算成平台绝对坐标,再把软件坐标清零。
            // 内部行计数器仍以该点为 0;SCAN 输出/手动移动限位用 _absOffsetSteps* 换回绝对坐标。
            _absOffsetStepsX += _x->getPosition();
            _absOffsetStepsY += _y->getPosition();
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
                // 经输出缓冲上报:WiFi 客户端也要能收到扫描中止原因(上位机多次扫描据此中止)
                _pushOutput("ERROR: Z 轴对刀失败:搜索行程内未检测到样品接触,扫描中止(可点归零把 Z 抬回顶部)");
                _x->stop(); _x->disable();
                _y->stop(); _y->disable();
                _homed = false;  // Z 停在底面附近,下次扫描前必须重新归零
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
                // 单向采样：每个驻留点都按网格位置发射（点扫 _emitData 会对齐到网格）
                _emitData(false, 0, avgField, avgFieldBx);

                // 固定正向推进：0 → total；越界即本行结束
                const long nextTarget = _targetFastStep + _fastStepSize;
                if (nextTarget > _totalFastSteps)
                {
                    _currentLine++;
                    if (_currentLine >= _totalLines)
                    {
                        _completeScan();
                    }
                    else
                    {
                        // 行末：慢轴进给 + 快轴返回 0（返回段不采样）；下一行从 0 开始
                        _targetFastStep = 0;
                        if (_currentLine == _totalLines - 1)
                            _targetSlowStep = _totalSlowSteps;
                        else
                            _targetSlowStep += _slowStepSize;
                        _slow()->moveTo(_targetSlowStep);
                        _startRowReturn();
                    }
                }
                else
                {
                    _targetFastStep = nextTarget;
                    _phase = PHASE_MOVE_FAST;
                    _fast()->moveTo(_targetFastStep);
                }
            }
        }
        break;

    case PHASE_STEP_SLOW:
        // 行末慢轴进给与快轴返回并行；这里等两者都停稳（返回搜索未命中时还会
        // 额外发一个退回 0 的 moveTo），避免没停稳就进入下一行采样
        if (!_slow()->isMoving() && !_fast()->isMoving())
        {
            _settleStartMs = millis();
            _phase = PHASE_SETTLE;
        }
        break;

    case PHASE_FAST_RETURN:
        // 快轴从 total 回 0（不采样）。0 点压在负止点(沿 X 扫 x0≈0 / 沿 Y 扫 y0≈0)时，searchTo 收尾，
        // 命中且离零点足够近则重锚 0；未命中且越过零点则退回 0；命中过远判卡阻。
        if (!_fast()->isMoving())
        {
            if (_fastZeroAtStop && !_returnResolved)
            {
                _returnResolved = true;
                _resolveTerminalZero(true);
                if (_phase == PHASE_IDLE) break;   // 途中卡阻，扫描已中止
                if (_fast()->isMoving()) break;    // 退回 0 的修正移动进行中
            }
            _phase = PHASE_STEP_SLOW;
        }
        break;

    case PHASE_SETTLE:
        // 慢速轴/返回走完后等 150ms 让机械振荡衰减，下一行固定从 0 正向扫描。
        // 返回段不采样，这里不再做“行末翻转方向”。
        if (millis() - _settleStartMs >= SETTLE_MS)
        {
            _fast()->setSpeed(_speed);
            if (_lineScanActive)
            {
                // 线扫：快轴已在 0，下一行重新 0→total，计数器从 0 开始
                _phase = PHASE_LINE_FAST;
                _nextLineSample = 0;
                _fast()->moveTo(_totalFastSteps);
            }
            else
            {
                // 点扫：快轴已在 0；moveTo(0) 的 delta==0 分支直接置 _moving=false，
                // 随后 PHASE_MOVE_FAST → PHASE_DWELL，保证每行首点恰好采样一次
                _phase = PHASE_MOVE_FAST;
                _targetFastStep = 0;
                _fast()->moveTo(0);
            }
        }
        break;

    case PHASE_LINE_FAST:
        {
            // 单向采样：快轴固定 0→total，curFast 递增；行末返回 0 由
            // PHASE_FAST_RETURN 完成，返回段不进入本分支，也不会发射数据。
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
                while (curFast >= _nextLineSample)
                {
                    // 成对快照:追赶跳点时同一拍的两个通道值一起复用,禁止跨拍拼配
                    _emitData(true, _nextLineSample, _lastFieldValue, _lastFieldValueBx);
                    _nextLineSample += _fastStepSize;
                    if (_nextLineSample > _totalFastSteps) break;
                }
            }

            // 行末补最后一个网格点:位置轮询可能停在端点前,导致端点未发射。
            // 只在计数器正好停在端点时补一次,不会和追赶循环重复发射。
            const unsigned long endpointFreshMs = FIELD_TIMEOUT_MS + MOTOR_SETTLE_MS + 100;
            if (!_fast()->isMoving() && millis() - _lastFieldUpdateMs <= endpointFreshMs)
            {
                if (_nextLineSample == _totalFastSteps)
                {
                    _emitData(true, _totalFastSteps, _lastFieldValue, _lastFieldValueBx);
                    _nextLineSample = _totalFastSteps + _fastStepSize;
                }
            }

            if (!_fast()->isMoving())
            {
                _currentLine++;
                if (_currentLine >= _totalLines)
                {
                    _completeScan();
                    break;
                }
                // 行末：下一行固定从 0 开始采样；慢轴进给与快轴返回 0 并行，
                // 返回段不采样（由 _startRowReturn 进入 PHASE_FAST_RETURN）。
                _nextLineSample = 0;
                if (_currentLine == _totalLines - 1)
                    _targetSlowStep = _totalSlowSteps;
                else
                    _targetSlowStep += _slowStepSize;
                _slow()->moveTo(_targetSlowStep);
                _startRowReturn();
            }
        }
        break;

    // ==================== 物理归零(home 命令) ====================
    // 三轴同时做堵转搜索(总时长=最慢一轴,不再逐轴等待);X/Y 负向、Z 正向,
    // 全部停稳后统一判定与设坐标,任一段未命中由 _homeFail 收尾。
    // ⚠ 水平移动不再等 Z 先抬顶——归零前须确认探针不会与样品干涉
    case PHASE_HOME_ALL:
        if (!_x->isMoving() && !_y->isMoving() && !_z->isMoving())
        {
            if (!_x->searchHit()) { _homeFail('X'); break; }
            if (!_y->searchHit()) { _homeFail('Y'); break; }
            if (!_z->searchHit()) { _homeFail('Z'); break; }
            // 三轴堵转命中点都定义为 0:Y 负止点即软件零点,无需退回
            _x->setPosition(0);
            _y->setPosition(0);
            _z->setPosition(0);   // Z 顶止点 = 0
            _absOffsetStepsX = 0;
            _absOffsetStepsY = 0;
            _homed = true;
            _phase = PHASE_IDLE;
            // 经输出缓冲上报:Serial + Serial0 + WiFi 三通道都能收到。
            // 上位机多次扫描靠该行判断"归零结束、可以开始下一轮扫描"。
            _pushOutput("HOME,DONE X=0 Y=0 Z=0");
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
    return _phase == PHASE_HOME_ALL;
}

float Scanner::getProgress() const
{
    if (_phase == PHASE_IDLE) return 0.0f;
    if (_phase == PHASE_COMPLETE) return 1.0f;
    if (_isHoming()) return 0.0f;  // 归零期间无扫描进度(避免 OLED 显示上次残留)
    if (_totalPoints <= 0) return 0.0f;
    if (_fastStepSize <= 0 || _slowStepSize <= 0) return 0.0f;

    // 点扫行内进度用目标网格位置;线扫用追赶采样计数器。
    // 单向采样下没有反向行(_fastReversed 恒 false),counter 始终从 0 递增到 total。
    long perLine = (_totalFastSteps / _fastStepSize) + 1;
    const long counter = _lineScanActive ? _nextLineSample : _targetFastStep;
    long inLine = _fastReversed
        ? (_totalFastSteps - counter) / _fastStepSize
        : (counter / _fastStepSize);
    if (inLine < 0) inLine = 0;
    if (inLine > perLine) inLine = perLine;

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
    return _x ? _stepsToMm(_x->getPosition() + _absOffsetStepsX, _stepsPerMmX) : 0;
}

float Scanner::getCurrentY() const
{
    return _y ? _stepsToMm(_y->getPosition() + _absOffsetStepsY, _stepsPerMmY) : 0;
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
        _pushOutput("ERROR: 归零进行中,扫描命令已忽略(可先发 stop)");
        return;
    }
    // 扫描进行中拒绝重入:重复/被截断的命令不能把正在跑的状态机重新初始化
    if (isScanning())
    {
        _pushOutput("ERROR: 扫描进行中,忽略新的扫描命令");
        return;
    }
    // 先查在线,离线是更根本的失败原因;再查归零状态。
    if (!_motorsOnline("扫描")) return;
    // 未归零时软件坐标不对应平台绝对坐标:按"当前位置+起点"开扫会整体偏移,
    // 甚至把快轴顶进正止点。归零成功与否由 _homed 记录。
    if (!_homed)
    {
        _pushOutput("ERROR: 请先执行归零再开始扫描");
        return;
    }
    // 清掉上一次手动移动等遗留的故障,避免刚开扫就误中止
    _x->takeFault();
    _y->takeFault();
    _z->takeFault();

    // Parse scan range with backward compat (old "x"/"y" = end range from 0)
    // Y 合法范围为 [Y下限,Y上限](下限钳到 0,负止点即零点),缺省哨兵用 -9999 避免与合法坐标冲突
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
    if (pz < 0) pz = 0;                    // 负提离会让对刀接触后继续下压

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
    _fastReversed = false;  // 单向采样：每行固定 0→终点，返回 0 不采样
    // 快轴 0 点是否落在归零压入止点上:x0/y0 现在是平台绝对坐标,
    // 起点≈0 即归零压入点,返回 0 时必然顶住硬止点。
    // 不再检查"当前位置 ±8 脉冲"——那个判断假设软件 0 永远是硬止点,
    // 而每次扫描都会把软件 0 重新定义到扫描原点。
    if (_scanAlongY)
        _fastZeroAtStop = (y0 <= 0.01f);
    else
        _fastZeroAtStop = (x0 <= 0.01f);
    _terminalZeroPoint = false;
    _terminalZeroFallback = false;
    _returnResolved = false;
    _returnHitLogged = false;
    _pointScan = !isLineScan;
    _lineScanActive = isLineScan;
    // 溢出计数属于本轮扫描:上一轮若被 stop 打断(_cmdStop 不走 _completeScan)会残留 ≥1,
    // 不清零则本轮"首次溢出"判不成立、告警被静默吞掉
    _overflowCount = 0;

    _liftMm = pz;  // 提离距离:Z 对刀接触样品后正向退回该距离

    long xStartSteps = _mmToSteps(x0, _stepsPerMmX);
    long yStartSteps = _mmToSteps(y0, _stepsPerMmY);

    // X/Y 先到扫描原点(Z 保持原位,到位后由 PHASE_Z_APPROACH 对刀下降)。
    // x0/y0 是平台绝对坐标;内部相对坐标 = 绝对坐标 - _absOffsetSteps*。
    _x->setSpeed(spd);
    _y->setSpeed(spd);
    _x->enable();
    _y->enable();
    _z->enable();
    _x->moveTo(xStartSteps - _absOffsetStepsX);
    _y->moveTo(yStartSteps - _absOffsetStepsY);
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

// 三轴在线检查:离线轴的运动命令会被 Stepper 静默当成"已到位",
// 扫描/归零都会因此跑出假坐标或等满搜索行程才报错。失败经输出缓冲报 ERROR。
bool Scanner::_motorsOnline(const char* action)
{
    if (_x->isOnline() && _y->isOnline() && _z->isOnline()) return true;

    char errBuf[192];
    snprintf(errBuf, sizeof(errBuf),
             "ERROR: %s中止:%s%s%s轴电机离线 — 等待自动重探测(每5s)或检查接线后再试",
             action,
             _x->isOnline() ? "" : "X ", _y->isOnline() ? "" : "Y ", _z->isOnline() ? "" : "Z ");
    _pushOutput(String(errBuf));
    return false;
}

void Scanner::_cmdHome(float speedMmps)
{
    // 前置在线检查:离线轴的运动命令会被静默跳过(软件坐标还会被写成搜索目标值),
    // 并行归零下更要等其余轴搜完(20mm/s 下最长 X 轴 170mm ≈8.5s)才报"未检测到堵转"——先查后动,失败原因一目了然。
    // 归零一开始就作废当前的绝对坐标映射,直到三轴都命中为止。
    _homed = false;
    if (!_motorsOnline("归零")) return;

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

    // 物理归零:三轴同时开始堵转搜索(总时长=最慢一轴);坐标设定由状态机在
    // PHASE_HOME_ALL 全部停稳后统一执行
    _phase = PHASE_HOME_ALL;
    // 归零三轴都启用编码器无位移兜底:某些止点相电流升不到阈值时,
    // 仅靠 0x27 会让电机触底后继续走(见 config.h MOTOR_SEARCH_ENCODER_*)
    _x->searchTo(_x->getPosition() - _mmToSteps(_platformX + MOTOR_HOME_MARGIN_MM, _stepsPerMmX),
                 true, MOTOR_STALL_CURRENT_MA, false, true);
    // Y 与 X 同向:直接负向搜索至负止点。取全程(Y_MAX-Y_MIN)+余量,保证从正止点(+130)
    // 一次就能搜到负止点(0),且不会因目标未越过止点而停在中途
    _y->searchTo(_y->getPosition() - _mmToSteps((_platformYMax - _platformYMin) + MOTOR_HOME_MARGIN_MM, _stepsPerMmY),
                 true, MOTOR_STALL_CURRENT_MA, false, true);
    _z->searchTo(_z->getPosition() + _mmToSteps(_platformZ + MOTOR_HOME_MARGIN_MM, _stepsPerMmZ),
                 true, MOTOR_STALL_CURRENT_MA, false, true);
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
    char errBuf[192];
    snprintf(errBuf, sizeof(errBuf),
             "ERROR: %c 轴归零失败:搜索行程内未检测到堵转,检查机械/相电流阈值(MOTOR_STALL_CURRENT_MA)/电机在线",
             axis);
    _pushOutput(String(errBuf));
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
    // 正常扫描中拒绝手动移动:这里 stop 电机但扫描状态机仍在推进,行计数/坐标会错乱
    if (isScanning())
    {
        _pushOutput("ERROR: 扫描进行中,手动移动已忽略(请先终止扫描)");
        return;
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
        // 软限位按平台绝对坐标判断,再换算回相对 moveTo
        long targetAbsX = _x->getPosition() + _absOffsetStepsX + _mmToSteps(mx, _stepsPerMmX);
        if (targetAbsX < 0) targetAbsX = 0;
        if (targetAbsX > platformStepsX) targetAbsX = platformStepsX;
        _x->enable();
        _x->moveTo(targetAbsX - _absOffsetStepsX);
    }
    if (my > AXIS_NOT_SET)
    {
        // Y 零点在负止点:软限位 [Y下限,Y上限](下限 ≥ 0)
        long targetAbsY = _y->getPosition() + _absOffsetStepsY + _mmToSteps(my, _stepsPerMmY);
        if (targetAbsY < minStepsY) targetAbsY = minStepsY;
        if (targetAbsY > maxStepsY) targetAbsY = maxStepsY;
        _y->enable();
        _y->moveTo(targetAbsY - _absOffsetStepsY);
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
    float py = _parseFloat(cmd, "y", NOT_SET);       // 旧字段:按 [0, y] 解释,兼容旧上位机
    float pyMin = _parseFloat(cmd, "ymin", NOT_SET); // 新字段:可只发其中一个
    float pyMax = _parseFloat(cmd, "ymax", NOT_SET);
    float pz = _parseFloat(cmd, "z", -1);

    if (px > 0) _platformX = (px > MAX_PLATFORM_MM) ? MAX_PLATFORM_MM : px;

    // 先应用旧字段,再让 ymin/ymax 覆盖:两者同时出现时以新字段为准
    if (py != NOT_SET && py > 0)
    {
        _platformYMax = (py > MAX_PLATFORM_MM) ? MAX_PLATFORM_MM : py;
        _platformYMin = 0.0f;
    }

    float newMin = (pyMin != NOT_SET) ? pyMin : _platformYMin;
    float newMax = (pyMax != NOT_SET) ? pyMax : _platformYMax;
    // Y 负止点就是归零零点,负下限没有行程可走,一律钳到 0
    if (newMin < 0) newMin = 0;
    if (newMin >  MAX_PLATFORM_MM) newMin =  MAX_PLATFORM_MM;
    if (newMax < 0) newMax = 0;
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
    // 内部快/慢轴坐标以扫描原点为 0;输出前换算成平台绝对坐标
    const long fastOffset = _scanAlongY ? _absOffsetStepsY : _absOffsetStepsX;
    const long slowOffset = _scanAlongY ? _absOffsetStepsX : _absOffsetStepsY;

    float fastMm = _stepsToMm(fastSteps + fastOffset, fastSpm);

    // 线扫描时慢速轴电机静止，直接用目标位置避免 getPosition() 的 ±1 步抖动
    // 保证同行所有点慢速轴坐标完全一致，热力图连续无隙
    float slowMm;
    if (_lineScanActive)
        slowMm = _stepsToMm(_targetSlowStep + slowOffset, slowSpm);
    else
        slowMm = _stepsToMm(_slow()->getPosition() + slowOffset, slowSpm);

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
    // Z 轴全局锁定，扫描完成后保持使能。
    // 扫描结束后的物理归零由上位机在整批最后一次 SCAN,DONE 后发送 home 执行,
    // 固件这里不自动归零(直接串口发 scan_* 的用法不应被强制移动)。
    _phase = PHASE_COMPLETE;
    _pointScan = false;
    _lineScanActive = false;

    // 缓冲区满时先腾位:控制行(DONE/OVERFLOW)必须发出去。
    // 否则上位机收不到 SCAN,DONE,会永久停在"扫描中"(与 _abortScan 同款处理)。
    if (_outputCount >= _bufSize)
    {
        _outputHead = _outputTail = 0;
        _outputCount = 0;
    }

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

// 行末返回：调用方已把慢轴 moveTo 到下一行；这里把快轴从 total 送回 0。
// 返回段全程不采样、不计数（不产生 SCAN 数据点）。快轴(X/Y)的 0 点压在负止点时
// 用越过零点的短堵转搜索收尾，避免 moveTo(0) 顶住止点后到位标志不来。
void Scanner::_startRowReturn()
{
    _fastReversed = false;
    _terminalZeroPoint = false;
    _terminalZeroFallback = false;
    _returnResolved = false;
    _fast()->setSpeed(_speed);
    if (_fastZeroAtStop)
    {
        _fast()->searchTo(-_mmToSteps(MOTOR_RETURN_MARGIN_MM, _fastSpm()),
                          !_returnHitLogged, MOTOR_STALL_CURRENT_MA, false, true);
        _returnHitLogged = true;
    }
    else
    {
        _fast()->moveTo(0);
    }
    _phase = PHASE_FAST_RETURN;
}

// 返回段终端收尾（快轴 0 点）。
// 命中止点且离零点在容差内 → 把该处重锚为 0(逐行消除零点漂移);
// 未命中且越过零点 → 零点在自由空间,(可选)退回 0,由 PHASE_STEP_SLOW 等它停稳;
// 命中点离零点过远 → 判为途中卡阻,中止扫描(绝不静默改零点)。
void Scanner::_resolveTerminalZero(bool allowFallbackMove)
{
    if (!_fastZeroAtStop) return;

    const long pos = _fast()->getPosition();
    const long off = (pos < 0) ? -pos : pos;

    if (_fast()->searchHit())
    {
        if (off <= _mmToSteps(MOTOR_RETURN_ANCHOR_TOL_MM, _fastSpm()))
        {
            _fast()->setPosition(0);
            // 重新锚定到硬止点(平台绝对 0),同步清掉该轴的绝对偏移
            if (_scanAlongY) _absOffsetStepsY = 0;
            else _absOffsetStepsX = 0;
            _terminalZeroFallback = false;
        }
        else
        {
            // 命中点离零点过远 = 途中卡阻。继续扫描会把错误位置当 0 点,
            // 后续所有行坐标整体错位;直接中止,让上位机保留已完成数据并提示重新归零。
            char err[160];
            snprintf(err, sizeof(err),
                     "快速轴返回 0 时搜索命中点距零点 %.2fmm,疑似途中卡阻",
                     _stepsToMm(off, _fastSpm()));
            _abortScan(String(err));
        }
    }
    else if (allowFallbackMove && !_terminalZeroFallback)
    {
        if (pos < 0)
        {
            // 未命中 + 已越过零点 = 零点在自由空间:退回 0。自由空间里 moveTo 必到位。
            _terminalZeroFallback = true;
            _fast()->setSpeed(_speed);
            _fast()->moveTo(0);
        }
        else
        {
            // 未命中却没越过零点:返回段没有完成（超时/相电流读失败/卡阻）。
            // 从错误位置开始下一行会让整行坐标偏移，直接中止并保留已采数据。
            char err[160];
            snprintf(err, sizeof(err),
                     "快速轴返回 0 未完成:搜索未命中且停在距零点 %.2fmm,疑似超时/卡阻",
                     _stepsToMm(pos, _fastSpm()));
            _abortScan(String(err));
        }
    }
}

// 扫描中止(异常收尾):X/Y 停车并释放,Z 保持使能锁定;ERROR 经环形缓冲
// 下发到 Serial/Serial0/WiFi,上位机会据此中止批量流程并保留已归档数据。
void Scanner::_abortScan(const String& reason)
{
    // 中止时环形缓冲可能已被扫描数据填满。若照常 _pushOutput,ERROR 会被静默丢弃,
    // 上位机没有单次扫描的 DONE 超时,界面会永久停在"扫描中"。
    // 这里丢弃未发送的扫描数据,确保 ERROR 一定能入队(中止场景下数据完整性让位于可恢复性)。
    if (_outputCount >= _bufSize)
    {
        _outputHead = _outputTail = 0;
        _outputCount = 0;
    }
    _pushOutput("ERROR: " + reason + " — 扫描中止,建议停止后重新归零");
    _x->stop(); _x->disable();
    _y->stop(); _y->disable();
    _z->stop();  // Z 可能正在对刀搜索;保持使能但停止运动
    // 中止通常意味着坐标/机械状态不可信;下一次扫描前强制重新归零(固件侧兜底)
    _homed = false;
    _pointScan = false;
    _lineScanActive = false;
    _terminalZeroPoint = false;
    _terminalZeroFallback = false;
    _returnResolved = false;
    _phase = PHASE_IDLE;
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
