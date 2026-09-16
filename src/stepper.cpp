#include "stepper.h"
#include <HardwareSerial.h>

// ==================== 协议常量 ====================
// Emm 固件位置读数单位:65536/圈;16 细分 3200 脉冲/圈 → 20.48 单位/脉冲
static const float    UNITS_PER_PULSE = 65536.0f / (float)MOTOR_PULSES_PER_REV;
static const uint8_t  DIR_POS = 0x00;  // CW(实测 = 驱动器坐标正方向)
static const uint8_t  DIR_NEG = 0x01;  // CCW
static const uint32_t ACK_WINDOW_MS = 100;  // 命令应答观察窗口(test1 验证值 150ms 的收紧版)

// ==================== 共享总线助手(Serial1,所有实例共用) ====================

static void busSend(const uint8_t* buf, size_t len)
{
    Serial1.write(buf, len);
    Serial1.flush();
}

// 读一帧应答:字节间隔 > gapMs 判定帧结束,总超时 totalMs。返回字节数,0 = 无应答
static size_t busReadReply(uint8_t* buf, size_t cap, uint32_t gapMs, uint32_t totalMs)
{
    size_t n = 0;
    uint32_t tStart = millis(), tLast = millis();
    while (millis() - tStart < totalMs)
    {
        while (Serial1.available() && n < cap)
        {
            buf[n++] = (uint8_t)Serial1.read();
            tLast = millis();
        }
        if (n > 0 && millis() - tLast >= gapMs) break;
    }
    return n;
}

// 清空接收缓冲(残留 9F 到位通知等),最多读 5 帧,避免电机开定时上报时永远清不干净
static void busDrain()
{
    uint8_t tmp[64];
    for (int i = 0; i < 5 && busReadReply(tmp, sizeof(tmp), 10, 25); i++) {}
}

// ==================== 构造与总线初始化 ====================

Stepper::Stepper(uint8_t addr, char axisName)
    : _addr(addr)
    , _axis(axisName)
    , _enabled(false)
    , _moving(false)
    , _online(false)
    , _dirSign(1)
    , _currentPos(0)
    , _targetPos(0)
    , _coordOffset(0)
    , _speedMmps(MOTOR_DEFAULT_SPEED_MMPS)
    , _moveStartMs(0)
    , _estMoveMs(0)
    , _lastStatusPollMs(0)
    , _lastPosPollMs(0)
    , _lastWarnMs(0)
    , _sawClear(false)
    , _retryLeft(0)
{
}

void Stepper::beginBus()
{
    Serial1.begin(MOTOR_UART_BAUD, SERIAL_8N1, MOTOR_UART_RX, MOTOR_UART_TX);
}

// ==================== 坐标换算 ====================

int32_t Stepper::_softToDriver(long s) const
{
    return _coordOffset + (int32_t)_dirSign * s;
}

long Stepper::_driverToSoft(int32_t q) const
{
    return (long)((q - _coordOffset) * _dirSign);
}

// ==================== 协议收发 ====================

// 发送命令并观察应答(先清残留,逐帧解析,跳过 9F 到位通知)。
// 返回:0x02 = 确认执行;0xFF = 窗口内无帧(由到位轮询兜底);
//       E2/EE/12/22 = 明确失败(12/22 由调用方按"已在目标"处理)
uint8_t Stepper::_sendExpectAck(const uint8_t* cmd, size_t len, uint8_t func)
{
    busDrain();
    busSend(cmd, len);
    uint32_t tStart = millis();
    while (millis() - tStart < ACK_WINDOW_MS)
    {
        uint8_t rx[64];
        size_t n = busReadReply(rx, sizeof(rx), 10, ACK_WINDOW_MS);
        // rx 里可能粘多帧,逐帧解析:帧 = [地址][功能码][状态/数据...][6B]
        for (size_t i = 0; i + 3 < n;)
        {
            size_t f = i + 1;
            while (f < n && rx[f] != 0x6B) f++;
            if (f >= n) break;
            if (rx[i] == _addr && rx[i + 1] == func)
            {
                if (rx[i + 2] == 0x9F) { i = f + 1; continue; }  // 上一动作的到位通知,跳过
                return rx[i + 2];
            }
            i = f + 1;
        }
    }
    return 0xFF;
}

// 读 0x3A 状态标志:bit1 已到达目标 / bit2 堵转 / bit3 堵转保护触发
// 共用总线上可能粘有其他轴的应答/9F 通知,逐帧扫描匹配 [addr][3A][flags][6B]
bool Stepper::_readStatusFlags(uint8_t& flags)
{
    uint8_t c[3] = {_addr, 0x3A, 0x6B};
    busSend(c, 3);
    uint8_t rx[24];
    size_t n = busReadReply(rx, sizeof(rx), 10, MOTOR_UART_RX_TIMEOUT_MS);
    for (size_t i = 0; i + 3 < n; i++)
    {
        if (rx[i] == _addr && rx[i + 1] == 0x3A && rx[i + 3] == 0x6B)
        {
            flags = rx[i + 2];
            return true;
        }
    }
    return false;
}

bool Stepper::_readArrived()
{
    uint8_t f;
    return _readStatusFlags(f) && (f & 0x02);
}

// 读位置寄存器(0x33 目标 / 0x36 实时):应答 [Addr][func][符号][值BE4][6B] 共 8 字节
// 逐帧扫描匹配,容忍总线上粘附的其他轴帧
int32_t Stepper::_readPosReg(uint8_t func)
{
    uint8_t c[3] = {_addr, func, 0x6B};
    busSend(c, 3);
    uint8_t rx[24];
    size_t n = busReadReply(rx, sizeof(rx), 10, MOTOR_UART_RX_TIMEOUT_MS);
    for (size_t i = 0; i + 7 < n; i++)
    {
        if (rx[i] == _addr && rx[i + 1] == func && rx[i + 7] == 0x6B)
        {
            int32_t v = ((int32_t)rx[i + 3] << 24) | ((int32_t)rx[i + 4] << 16) |
                        ((int32_t)rx[i + 5] << 8) | rx[i + 6];
            return rx[i + 2] ? -v : v;
        }
    }
    return INT32_MIN;
}

bool Stepper::_readRealPosPulses(int32_t& pulses)
{
    int32_t raw = _readPosReg(0x36);
    if (raw == INT32_MIN) return false;
    pulses = (int32_t)(raw / UNITS_PER_PULSE + (raw >= 0 ? 0.5f : -0.5f));
    return true;
}

// 模式 0 参考目标同步:停车后无论固件是否改写目标寄存器,读回的 0x33 都是正确参考
bool Stepper::_syncTargetFromDriver(int32_t& targetPulses)
{
    int32_t raw = _readPosReg(0x33);
    if (raw == INT32_MIN) return false;
    targetPulses = (int32_t)(raw / UNITS_PER_PULSE + (raw >= 0 ? 0.5f : -0.5f));
    return true;
}

// ==================== 命令封装 ====================

// 位置模式 0xFD,运动模式 0(相对上一输入目标),同步标志 0(立即执行)
uint8_t Stepper::_cmdMovePosition(uint8_t dir, uint16_t rpm, uint32_t pulses)
{
    uint8_t c[13] = {_addr, 0xFD, dir,
                     (uint8_t)(rpm >> 8), (uint8_t)rpm, MOTOR_ACCEL_LEVEL,
                     (uint8_t)(pulses >> 24), (uint8_t)(pulses >> 16),
                     (uint8_t)(pulses >> 8), (uint8_t)pulses,
                     0x00, 0x00, 0x6B};
    return _sendExpectAck(c, 13, 0xFD);
}

uint8_t Stepper::_cmdStopMotor()
{
    uint8_t c[5] = {_addr, 0xFE, 0x98, 0x00, 0x6B};
    return _sendExpectAck(c, 5, 0xFE);
}

uint8_t Stepper::_cmdClearPosition()
{
    uint8_t c[4] = {_addr, 0x0A, 0x6D, 0x6B};
    return _sendExpectAck(c, 4, 0x0A);
}

uint8_t Stepper::_cmdClearProtect()
{
    uint8_t c[4] = {_addr, 0x0E, 0x52, 0x6B};
    return _sendExpectAck(c, 4, 0x0E);
}

uint8_t Stepper::_cmdEnable(bool en)
{
    // F3 使能帧 = [地址][F3][AB][使能][同步][6B] 共 6 字节(同步 0x00 = 立即执行)
    uint8_t c[6] = {_addr, 0xF3, 0xAB, (uint8_t)(en ? 0x01 : 0x00), 0x00, 0x6B};
    return _sendExpectAck(c, 6, 0xF3);
}

// 0x1F 读版本:任意应答即视为在线(只关心"有没有回",不关心内容)
bool Stepper::_queryOnline()
{
    busDrain();
    uint8_t c[3] = {_addr, 0x1F, 0x6B};
    busSend(c, 3);
    uint8_t rx[32];
    size_t n = busReadReply(rx, sizeof(rx), 15, MOTOR_UART_RX_TIMEOUT_MS);
    return n > 0 && rx[0] == _addr;
}

// ==================== 上电自检 ====================

void Stepper::begin()
{
    _online = _queryOnline();
    if (!_online)
    {
        Serial.printf("ERROR: %c 轴电机(地址 %d)无应答!检查 UART 接线/地址/共地\n", _axis, _addr);
        Serial0.printf("ERROR: %c 轴电机(地址 %d)无应答!检查 UART 接线/地址/共地\n", _axis, _addr);
        return;
    }

    // 校准检查:0x3B bit1(Cal_Rdy)= 编码器已校准;未校准的电机位置闭环无效
    // 应答 [Addr] 3B [状态] 6B
    {
        uint8_t c[3] = {_addr, 0x3B, 0x6B};
        busSend(c, 3);
        uint8_t rx[16];
        size_t n = busReadReply(rx, sizeof(rx), 10, MOTOR_UART_RX_TIMEOUT_MS);
        if (n == 4 && rx[0] == _addr && rx[1] == 0x3B && !(rx[2] & 0x02))
        {
            Serial.printf("WARNING: %c 轴电机未校准(Cal_Rdy=0),请用屏幕菜单触发校准\n", _axis);
            Serial0.printf("WARNING: %c 轴电机未校准(Cal_Rdy=0),请用屏幕菜单触发校准\n", _axis);
        }
    }

    // 上电位置定义为软件零点(与开环版语义一致:位置计数从 0 开始)
    _cmdClearPosition();
    _coordOffset = 0;
    _currentPos = 0;
    _targetPos = 0;
    Serial.printf("%c 轴电机在线(地址 %d)\n", _axis, _addr);
}

// ==================== 电机控制接口 ====================

void Stepper::enable()
{
    if (_online)
    {
        _cmdEnable(true);
        // 松轴期间可能被手动挪动,使能时以编码器实时位置重同步
        int32_t p;
        if (_readRealPosPulses(p))
        {
            _currentPos = _driverToSoft(p);
            _targetPos = _currentPos;
        }
    }
    _enabled = true;
}

void Stepper::disable()
{
    _moving = false;
    if (_online) _cmdEnable(false);  // 松轴
    _enabled = false;
}

bool Stepper::isEnabled() const
{
    return _enabled;
}

void Stepper::invertDirection(bool inverted)
{
    _dirSign = inverted ? -1 : 1;
}

void Stepper::setSpeed(float mmPerSec)
{
    if (mmPerSec < MOTOR_MIN_SPEED_MMPS) mmPerSec = MOTOR_MIN_SPEED_MMPS;
    if (mmPerSec > MOTOR_MAX_SPEED_MMPS) mmPerSec = MOTOR_MAX_SPEED_MMPS;
    _speedMmps = mmPerSec;
}

// mm/s → RPM:RPM = mm/s × 800脉冲/mm × 60 ÷ 3200脉冲/圈 = mm/s × 15
uint16_t Stepper::_speedToRpm() const
{
    float rpm = _speedMmps * ((float)MOTOR_PULSES_PER_MM * 60.0f / (float)MOTOR_PULSES_PER_REV);
    if (rpm < 1.0f) rpm = 1.0f;
    if (rpm > 3000.0f) rpm = 3000.0f;
    return (uint16_t)(rpm + 0.5f);
}

void Stepper::stop()
{
    _moving = false;
    if (!_online) return;
    _cmdStopMotor();
    // 立即重同步位置:位置轮询有 MOTOR_POS_POLL_MS 滞后,高速下急停位置会偏
    int32_t p;
    if (_readRealPosPulses(p))
    {
        _currentPos = _driverToSoft(p);
        _targetPos = _currentPos;
    }
}

// ==================== 运动 ====================

// 预估运动时长 ms:巡航段 + 加减速段(每 RPM 变化 (256-acc)×50µs)
uint32_t Stepper::_estMoveDurationMs(uint32_t pulses, uint16_t rpm) const
{
    uint32_t cruise = (uint32_t)((uint64_t)pulses * 60000ULL / ((uint32_t)rpm * MOTOR_PULSES_PER_REV));
    uint32_t ramp = (uint32_t)rpm * (256 - MOTOR_ACCEL_LEVEL) / 20;
    return cruise + ramp + 300;
}

void Stepper::moveTo(long targetPulses)
{
    if (!_enabled) return;

    // 离线电机:直接视为到达(避免扫描状态机死等),节流告警提醒排查
    if (!_online)
    {
        _currentPos = targetPulses;
        _targetPos = targetPulses;
        _moving = false;
        unsigned long now = millis();
        if (now - _lastWarnMs >= 2000)
        {
            _lastWarnMs = now;
            Serial.printf("WARNING: %c 轴电机离线,运动命令被跳过\n", _axis);
            Serial0.printf("WARNING: %c 轴电机离线,运动命令被跳过\n", _axis);
        }
        return;
    }

    _startMove(targetPulses);
}

void Stepper::_startMove(long targetPulses)
{
    int32_t driverTarget = _softToDriver(targetPulses);

    // 先用 0x33 对齐模式 0 参考;读不到则按软件位置推算(总线偶发错误时仍能走)
    int32_t refTarget;
    if (!_syncTargetFromDriver(refTarget))
        refTarget = _softToDriver(_currentPos);

    int32_t delta = driverTarget - refTarget;
    if (delta == 0)
    {
        _currentPos = targetPulses;
        _targetPos = targetPulses;
        _moving = false;
        return;
    }

    uint8_t dir = (delta > 0) ? DIR_POS : DIR_NEG;
    uint32_t pulses = (uint32_t)(delta > 0 ? delta : -delta);
    uint16_t rpm = _speedToRpm();

    uint8_t st = _cmdMovePosition(dir, rpm, pulses);

    // 12/22 = 条件不满足(已在零点/限位):按已到达处理
    if (st == 0x12 || st == 0x22)
    {
        _finishArrive();
        return;
    }

    // E2 = 保护错误:查堵转保护标志,触发则解除后重发一次
    if (st == 0xE2)
    {
        uint8_t flags = 0;
        if (_readStatusFlags(flags) && (flags & 0x08))
        {
            _cmdClearProtect();
            st = _cmdMovePosition(dir, rpm, pulses);
        }
    }

    if (st != 0x02 && st != 0x9F && st != 0xFF)
    {
        // 明确失败(EE 格式错误 / 持续 E2):不动,按已到目标处理避免状态机死等
        Serial.printf("ERROR: %c 轴运动命令失败(状态 0x%02X),请检查电源/堵转/过热\n", _axis, st);
        Serial0.printf("ERROR: %c 轴运动命令失败(状态 0x%02X),请检查电源/堵转/过热\n", _axis, st);
        _currentPos = targetPulses;
        _targetPos = targetPulses;
        _moving = false;
        return;
    }

    _targetPos = targetPulses;
    _moving = true;
    _sawClear = false;
    _retryLeft = MOTOR_MAX_RETRY;
    _moveStartMs = millis();
    _estMoveMs = _estMoveDurationMs(pulses, rpm);
    _lastStatusPollMs = 0;
    _lastPosPollMs = 0;
}

void Stepper::moveRelative(long pulses)
{
    moveTo(_currentPos + pulses);
}

bool Stepper::isMoving() const
{
    return _moving;
}

// ==================== 到位/异常处理 ====================

// 到位:读编码器实时位置校验误差,超差报警;位置以实测为准
void Stepper::_finishArrive()
{
    int32_t p;
    if (_readRealPosPulses(p))
    {
        long actual = _driverToSoft(p);
        long err = actual - _targetPos;
        if (err < 0) err = -err;
        if (err > MOTOR_POS_TOL_PULSES)
        {
            Serial.printf("WARNING: %c 轴到位误差 %ld 脉冲(%.2fmm)超差,检查负载/速度\n",
                          _axis, (actual - _targetPos), (float)(actual - _targetPos) / MOTOR_PULSES_PER_MM);
            Serial0.printf("WARNING: %c 轴到位误差 %ld 脉冲超差\n", _axis, (actual - _targetPos));
        }
        _currentPos = actual;
    }
    else
    {
        _currentPos = _targetPos;  // 读不到则信任软件目标
    }
    _moving = false;
}

// 堵转/保护:解除后重发一次;无重试次数则停止并报警(视为到达以免状态机死等)
void Stepper::_handleProtect()
{
    if (_retryLeft > 0)
    {
        _retryLeft--;
        Serial.printf("WARNING: %c 轴堵转保护,解除后重发运动命令\n", _axis);
        Serial0.printf("WARNING: %c 轴堵转保护,解除后重发运动命令\n", _axis);
        _cmdClearProtect();
        _startMove(_targetPos);
        return;
    }
    _cmdStopMotor();
    _moving = false;
    Serial.printf("ERROR: %c 轴反复堵转,已停止。排除卡阻后重新命令\n", _axis);
    Serial0.printf("ERROR: %c 轴反复堵转,已停止。排除卡阻后重新命令\n", _axis);
}

// ==================== 主循环(非阻塞) ====================
// 每次调用最多一次 UART 事务:状态轮询优先(到位检测),其次位置轮询(线扫追赶采样)

void Stepper::update()
{
    if (!_moving || !_online) return;

    unsigned long now = millis();

    // 超时兜底:预估时长 ×2 + 2s 仍未到位 → 急停 + 重同步 + 报警
    if (now - _moveStartMs > _estMoveMs * 2 + 2000)
    {
        _cmdStopMotor();
        int32_t p;
        if (_readRealPosPulses(p)) _currentPos = _driverToSoft(p);
        _moving = false;
        Serial.printf("ERROR: %c 轴运动超时,已急停。检查是否堵转/电源异常\n", _axis);
        Serial0.printf("ERROR: %c 轴运动超时,已急停。检查是否堵转/电源异常\n", _axis);
        return;
    }

    if (now - _lastStatusPollMs >= MOTOR_STATUS_POLL_MS)
    {
        _lastStatusPollMs = now;
        uint8_t flags;
        if (_readStatusFlags(flags))
        {
            if (flags & 0x0C)  // bit2 堵转 / bit3 堵转保护
            {
                _handleProtect();
                return;
            }
            if (flags & 0x02)  // bit1 已到达
            {
                // 两阶段判定:观察到清零(新目标生效)或已超预估时长才认可,
                // 杜绝上一次运动的残留到位标志造成"瞬间误判到达"
                if (_sawClear || now - _moveStartMs >= _estMoveMs)
                    _finishArrive();
            }
            else
            {
                _sawClear = true;
            }
        }
    }
    else if (now - _lastPosPollMs >= MOTOR_POS_POLL_MS)
    {
        _lastPosPollMs = now;
        int32_t p;
        if (_readRealPosPulses(p))
            _currentPos = _driverToSoft(p);
    }
}

// ==================== 位置 ====================

long Stepper::getPosition() const
{
    return _currentPos;
}

// 把当前物理位置定义为 pos:以编码器实时位置重算坐标偏移
void Stepper::setPosition(long pos)
{
    int32_t q;
    if (_online && _readRealPosPulses(q))
    {
        _coordOffset = q - (int32_t)_dirSign * pos;
    }
    else
    {
        // 读不到时按旧映射推算当前驱动器坐标,保持偏移连续
        _coordOffset = _softToDriver(_currentPos) - (int32_t)_dirSign * pos;
    }
    _currentPos = pos;
    _targetPos = pos;
}
