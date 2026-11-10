// ZDT_XS 闭环步进驱动实现：UART1 共享总线上的协议收发、0x32 位置基准、到位/堵转/搜索状态机。
// update() 常规轮询路径每次最多一次总线事务（例外分支按单次调用的事务数：到位校验 2 次、
// 堵转解除重发 4 次、超时兜底 3 次、搜索收尾 3~4 次）；运动命令失败以 MotorFault 上报，
// 由 Scanner 消费并中止扫描。
#include "stepper.h"
#include <HardwareSerial.h>
#if MOTOR_BUS_LOOPBACK_TEST
#include "driver/uart.h"  // 仅回环自检需要(uart_set_loop_back / uart_set_pin)
#endif

// ==================== 协议常量 ====================
static const uint8_t  DIR_POS = 0x00;  // CW(实测 = 驱动器坐标正方向)
static const uint8_t  DIR_NEG = 0x01;  // CCW

// 运动模式字节见 config.h 的 MOTOR_MOVE_MODE。

const char* motorFaultName(MotorFault f)
{
    switch (f)
    {
    case MotorFault::NOT_ENABLED:  return "NOT_ENABLED(未使能)";
    case MotorFault::OFFLINE:      return "OFFLINE(总线无应答)";
    case MotorFault::CMD_REJECTED: return "CMD_REJECTED(驱动器拒绝)";
    case MotorFault::TIMEOUT:      return "TIMEOUT";
    case MotorFault::STALL:        return "STALL";
    default:                       return "NONE";
    }
}

// ==================== 共享总线助手(Serial1,所有实例共用) ====================

static void busSend(const uint8_t* buf, size_t len)
{
    Serial1.write(buf, len);
    Serial1.flush();
}

// 读一帧应答。两种收尾方式(都以 totalMs 总超时兜底):
//   frameLen > 0:该寄存器应答长度固定且调用方给了帧头(addr/func)—— 缓冲里出现**完整匹配帧**
//     (帧尾 6B 已到)就返回,不再等满帧间隔。0x32 一次读取因此从 ~20.9ms 降到 ~1ms ——
//     线扫位置轮询(MOTOR_POS_POLL_MS)靠这个才跑得动,否则坐标新鲜度退化成 70~90ms、
//     7~9 个 0.1mm 网格点被打上同一个值。
//     用"匹配帧"而不是"收够 N 字节":共用总线上可能粘着残留帧,按字节数收会在残留帧上提前截断。
//   frameLen == 0:字节间隔 > gapMs 判定帧结束(命令应答等长度不定、可能粘多帧的场景,维持原行为)。
// ⚠ 仍建议调用方先 busDrain():匹配帧之前的"同地址同功能码旧帧"同样会抢先匹配(协议无序号)。
// 返回字节数,0 = 无应答
static size_t busReadReply(uint8_t* buf, size_t cap, uint32_t gapMs, uint32_t totalMs,
                           uint8_t addr = 0, uint8_t func = 0, size_t frameLen = 0)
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
        if (frameLen > 1)
        {
            for (size_t i = 0; i + frameLen <= n; i++)
            {
                if (buf[i] == addr && buf[i + 1] == func && buf[i + frameLen - 1] == 0x6B)
                    return n;
            }
        }
        if (n > 0 && millis() - tLast >= gapMs) break;
    }
    return n;
}

// 清空接收缓冲(残留 9F 到位通知等),最多读 5 帧,避免电机开定时上报时永远清不干净。
// 线上没有待读字节时**立即返回**:绝大多数命令都是这种情况,而 busReadReply 在
// 一个字节都没有时不会提前退出、必然跑满 totalMs。原实现因此让每条命令前都固定
// 空等 125ms(5×25ms),扫描启动的 3 轴 × stop/enable/move 光这一项就白等 1 秒以上,
// 期间主循环不服务 USB CDC —— 主机的阻塞写正好卡在这个窗口里。
static void busDrain()
{
    if (!Serial1.available()) return;
    // 清残留只丢不要的字节,不必等满 MOTOR_FRAME_GAP_MS 判帧:窗口收到 3ms/5ms,
    // 最坏 5×5=25ms(原 5×25=125ms)。丢弃的帧被截断无所谓 —— 我们要的应答在发送命令之后才到
    // (真漏掉一帧也只是下一次读取匹配不上、优雅失败,轮询下一拍自会补上)
    static const uint32_t DRAIN_GAP_MS = 3;
    static const uint32_t DRAIN_WINDOW_MS = 5;
    uint8_t tmp[64];
    for (int i = 0; i < 5 && busReadReply(tmp, sizeof(tmp), DRAIN_GAP_MS, DRAIN_WINDOW_MS); i++) {}
}

// 打印一帧原始应答(hex),无应答返回 false。用于区分"总线不通"与"收到但解析不了"
static bool printRawFrame(Print& out, const uint8_t* rx, size_t n)
{
    if (n == 0) return false;
    for (size_t i = 0; i < n; i++) out.printf("%02X ", rx[i]);
    return true;
}

// UART1 内部回环自检:TX 在片内接回 RX(GPIO 矩阵之外),用来证明
// "MCU 侧 UART 外设 + Arduino 驱动 + 波特率配置"是好的。
// 回环通过但总线无应答 → 故障一定在片外(接线/二极管方向/电平/电机版本)。
//
// 默认关闭(见 config.h MOTOR_BUS_LOOPBACK_TEST):它把总线当作测试对象之外的东西,
// 却要改 UART 内部状态并把 probe 字节发到总线上,是个自找的失效面。需要时再开。
#if MOTOR_BUS_LOOPBACK_TEST
static bool uartLoopbackTest()
{
    const uint8_t probe[3] = {0xA5, 0x5A, 0x3C};
    while (Serial1.available()) Serial1.read();

    uart_set_loop_back(UART_NUM_1, true);
    Serial1.write(probe, sizeof(probe));
    Serial1.flush();

    uint8_t rx[8];
    size_t n = 0;
    uint32_t t0 = millis();
    while (millis() - t0 < 50 && n < sizeof(rx))
    {
        if (Serial1.available()) rx[n++] = (uint8_t)Serial1.read();
    }
    uart_set_loop_back(UART_NUM_1, false);

    bool ok = (n == sizeof(probe) && memcmp(rx, probe, sizeof(probe)) == 0);
    while (Serial1.available()) Serial1.read();
    return ok;
}
#endif  // MOTOR_BUS_LOOPBACK_TEST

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
    , _fault(MotorFault::NONE)
    , _moveStartMs(0)
    , _estMoveMs(0)
    , _lastStatusPollMs(0)
    , _lastPosPollMs(0)
    , _lastWarnMs(0)
    , _sawClear(false)
    , _retryLeft(0)
    , _moveStartPos(0)
    , _lastProgressMs(0)
    , _moveKickLeft(0)
    , _searching(false)
    , _searchHit(false)
    , _overCurrentCount(0)
    , _currentErrCount(0)
    , _lastSearchMa(-1)
    , _maxSearchMa(-1)
    , _lastCurrentPollMs(0)
    , _searchAnnounce(true)
    , _searchPollPos(false)
    , _searchFreezeDetect(false)
    , _searchHitByEncoder(false)
    , _encRefValid(false)
    , _encRefRaw(0)
    , _encRefMs(0)
    , _lastEncPollMs(0)
    , _encErrCount(0)
{
}

void Stepper::beginBus()
{
    // 1) UART 接管引脚之前,先把 RX 当普通 IO 读一次空闲电平。
    //    三电机 TX 经二极管线与并到 RX 的结构下,只要有一个支路把线拉死低
    //    (该电机没上电/接错/损坏),整条总线就永远收不到字节。
    //    注意:该读数只在驱动器上电时才有意义 —— 驱动器不上电时,空闲电平由
    //    总线的 4.7k 上拉决定,必然读 HIGH,不能据此认为总线正常。
    pinMode(MOTOR_UART_RX, INPUT_PULLUP);
    delay(2);
    int idleHigh = digitalRead(MOTOR_UART_RX);

    // 2) 交给 UART1(RX=GPIO12, TX=GPIO11) —— 与 test1 现场验证过的启动路径一致
    Serial1.begin(MOTOR_UART_BAUD, SERIAL_8N1, MOTOR_UART_RX, MOTOR_UART_TX);

    // 3) 片内回环自检(默认关闭)。开启时必须显式重挂一次引脚,因为回环自检靠
    //    loopback 位把 RX 输入切到片内 TX,若某个 IDF 版本在关闭回环后没有把 RX
    //    重新挂回引脚,之后总线上就一个字节都收不到,而空闲电平与回环自检看起来
    //    都正常 —— 与接线、二极管、电机全部无关的"完美伪装成片外故障"。
#if MOTOR_BUS_LOOPBACK_TEST
    bool loopbackOk = uartLoopbackTest();
    uart_set_pin(UART_NUM_1, (int)MOTOR_UART_TX, (int)MOTOR_UART_RX,
                 UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE);
#endif

#if MOTOR_BUS_DIAG
    for (int ch = 0; ch < 2; ch++)
    {
        // ch 0 → USB CDC(Serial),ch 1 → UART0 COM 口(Serial0)
        Print& out = (ch == 0) ? (Print&)Serial : (Print&)Serial0;
        out.printf("[电机总线] 引脚: ESP32 TX=GPIO%d → 电机 R/A/H;ESP32 RX=GPIO%d ← 电机 T/B/L @%d\n",
                   (int)MOTOR_UART_TX, (int)MOTOR_UART_RX, MOTOR_UART_BAUD);
        out.printf("[电机总线] RX 空闲电平: %s\n",
                   idleHigh ? "HIGH(~3.3V;若驱动器未上电此读数无意义)"
                            : "LOW(异常:有支路把总线拉死低)");
#if MOTOR_BUS_LOOPBACK_TEST
        out.printf("[电机总线] UART 内部回环自检: %s\n",
                   loopbackOk ? "通过(片内 UART/驱动正常)" : "失败!(片内异常,与接线无关)");
#endif
    }
#endif

    if (!idleHigh)
    {
        const char* hint = "WARNING: 电机总线 RX 被拉死低 — 逐个断开三个电机的 T/B/L(电机 TX)线,断开哪根后电平恢复,就是那个支路的问题(电机未上电/损坏/接反)";
        Serial.println(hint);
        Serial0.println(hint);
    }
#if MOTOR_BUS_LOOPBACK_TEST
    if (!loopbackOk)
    {
        const char* hint = "ERROR: UART1 内部回环自检失败 — MCU 侧串口异常,先排除固件/开发板问题再查接线";
        Serial.println(hint);
        Serial0.println(hint);
    }
#endif
}

// 广播读 ID(00 15 6B):总线上所有电机应答 [Addr] 15 [ID] 6B,与地址设置无关。
// 现场排查用:有应答但地址不是 1/2/3 → 地址设错;完全无应答 → 接线/共地/电平问题
bool Stepper::probeBus()
{
    busDrain();
    uint8_t c[3] = {0x00, 0x15, 0x6B};
    busSend(c, 3);

    uint8_t rx[128];
    // 多电机先后应答,帧间隔与总时长都放宽
    size_t n = busReadReply(rx, sizeof(rx), 60, 600);

    if (n == 0)
    {
        const char* msg =
            "WARNING: 电机总线广播探测无任何应答(连一个字节都没收到) - 片外故障,按序排查:"
            "1) 二极管方向(阴极接电机 TX,阳极接公共节点;反接会一直读高,永远收不到起始位);"
            "2) GPIO12 空闲电平应为 ~3.3V,恒 0V 说明有支路拉死低;"
            "3) ESP32 TX(11)必须接电机 R/A/H,ESP32 RX(12)接电机 T/B/L,交叉了就是零字节;"
            "4) 电机必须是 TTL 版本(RS485/CAN 版本接 TTL 串口完全不通);"
            "5) 拿在 test1 上验证过能通的单个电机直连 GPIO11/12 做对照实验";
        Serial.println(msg);
        Serial0.println(msg);
        return false;
    }

    // 逐帧解析 [Addr] 15 [ID] 6B
    bool found = false;
    for (size_t i = 0; i + 3 < n;)
    {
        size_t f = i + 1;
        while (f < n && rx[f] != 0x6B) f++;
        if (f >= n) break;
        if (rx[i + 1] == 0x15 && f == i + 3)
        {
            Serial.printf("WARNING: 电机总线探测到地址 %d\n", rx[i]);
            Serial0.printf("WARNING: 电机总线探测到地址 %d\n", rx[i]);
            found = true;
        }
        i = f + 1;
    }

    if (!found)
    {
        // 收到字节但不是合法应答帧:原样打印,便于判断波特率错位/电平干扰
        Serial.print("WARNING: 电机总线收到无法解析的字节: ");
        Serial0.print("WARNING: 电机总线收到无法解析的字节: ");
        for (size_t i = 0; i < n && i < 48; i++)
        {
            Serial.printf("%02X ", rx[i]);
            Serial0.printf("%02X ", rx[i]);
        }
        Serial.println();
        Serial0.println();
    }
    return found;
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
    while (millis() - tStart < MOTOR_ACK_WINDOW_MS)
    {
        uint8_t rx[64];
        size_t n = busReadReply(rx, sizeof(rx), MOTOR_FRAME_GAP_MS, MOTOR_ACK_WINDOW_MS);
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
    busDrain();  // 残留帧会占满 expect 字节,发送前先清(总线空闲时立即返回,不花时间)
    busSend(c, 3);
    uint8_t rx[24];
    size_t n = busReadReply(rx, sizeof(rx), MOTOR_FRAME_GAP_MS, MOTOR_UART_RX_TIMEOUT_MS, _addr, 0x3A, 4);  // [addr][3A][flags][6B]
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

// 读位置寄存器(0x32 当前位置 / 0x33 目标 / 0x36 实时):
// 应答 [Addr][func][符号][值BE4][6B] 共 8 字节
// 逐帧扫描匹配,容忍总线上粘附的其他轴帧
int32_t Stepper::_readPosReg(uint8_t func)
{
    uint8_t c[3] = {_addr, func, 0x6B};
    busDrain();  // 残留帧会占满 expect 字节,发送前先清(总线空闲时立即返回,不花时间)
    busSend(c, 3);
    uint8_t rx[24];
    size_t n = busReadReply(rx, sizeof(rx), MOTOR_FRAME_GAP_MS, MOTOR_UART_RX_TIMEOUT_MS, _addr, func, 8);  // [addr][func][符号][值4B][6B]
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

// 读当前位置(脉冲):只认 0x32 —— 它直接就是脉冲,不依赖 65536/圈 的单位口径与标定。
// 超出合理范围或读不到都返回 false,由调用方退回软件跟踪值。
// 不用 0x36 换算兜底(test1 修正 9):它的单位随固件不同(65536/圈 或 直接按脉冲),
// 拿错单位算出的 delta 会让电机跑错距离甚至反向 —— 宁可退回软件跟踪值,
// 也不要一个"看起来能用"的错读数。
bool Stepper::_readPositionPulses(int32_t& pulses)
{
    int32_t raw = _readPosReg(0x32);
    if (raw == INT32_MIN || raw < -MOTOR_POS_SANE_PULSES || raw > MOTOR_POS_SANE_PULSES)
        return false;
    pulses = raw;
    return true;
}

// 读相电流(0x27):应答 [Addr][27][电流H][电流L][6B],单位 mA。失败返回 -1。
// 超时比一般查询短:该寄存器不被支持时要尽快失败,不能占着轮询窗口
static const uint32_t CURRENT_RX_TIMEOUT_MS = 30;

int Stepper::_readPhaseCurrent()
{
    uint8_t c[3] = {_addr, 0x27, 0x6B};
    busDrain();  // 残留帧会占满 expect 字节,发送前先清(总线空闲时立即返回,不花时间)
    busSend(c, 3);
    uint8_t rx[16];
    size_t n = busReadReply(rx, sizeof(rx), MOTOR_FRAME_GAP_MS, CURRENT_RX_TIMEOUT_MS, _addr, 0x27, 5);  // [addr][27][电流2B][6B]
    for (size_t i = 0; i + 4 < n; i++)
    {
        if (rx[i] == _addr && rx[i + 1] == 0x27 && rx[i + 4] == 0x6B)
            return ((int)rx[i + 2] << 8) | rx[i + 3];
    }
    return -1;
}

// 应答状态码译码打印(test1 printAckStatus 同款)。正常状态不打印,避免扫描时刷屏
void Stepper::_printAck(const char* what, uint8_t st)
{
    if (st == 0x02 || st == 0x9F || st == 0xFF) return;

    const char* desc;
    switch (st)
    {
    case 0x12:
    case 0x22:
        // 这条最容易误判:驱动器拒绝执行时**电机根本不会动**,而调用方按"已到达"继续,
        // 表现就是"总线通、命令发了、电机不转"。所以要把后果说清楚
        desc = "条件不满足(已在零点/限位触发)——电机不会移动!查驱动器限位输入引脚电平与使能状态(见开机自检的 0x3A 状态位)";
        break;
    case 0xE2: desc = "E2 错误(低压/堵转/过流过热保护)"; break;
    case 0xEE: desc = "EE 帧格式错误"; break;
    default:   desc = "未知状态"; break;
    }
    Serial.printf("WARNING: %c 轴 %s 应答 0x%02X:%s\n", _axis, what, st, desc);
    Serial0.printf("WARNING: %c 轴 %s 应答 0x%02X:%s\n", _axis, what, st, desc);
}

// ==================== 命令封装 ====================

// 位置模式 0xFD,acc = 加减速档,sync 0 = 立即执行
uint8_t Stepper::_cmdMovePosition(uint8_t dir, uint16_t rpm, uint32_t pulses, uint8_t mode)
{
    uint8_t c[13] = {_addr, 0xFD, dir,
                     (uint8_t)(rpm >> 8), (uint8_t)rpm, MOTOR_ACCEL_LEVEL,
                     (uint8_t)(pulses >> 24), (uint8_t)(pulses >> 16),
                     (uint8_t)(pulses >> 8), (uint8_t)pulses,
                     mode, 0x00, 0x6B};
    uint8_t st = _sendExpectAck(c, 13, 0xFD);
    _printAck("位置命令", st);
    return st;
}

uint8_t Stepper::_cmdStopMotor()
{
    uint8_t c[5] = {_addr, 0xFE, 0x98, 0x00, 0x6B};
    uint8_t st = _sendExpectAck(c, 5, 0xFE);
    _printAck("停止", st);
    return st;
}

uint8_t Stepper::_cmdClearPosition()
{
    uint8_t c[4] = {_addr, 0x0A, 0x6D, 0x6B};
    uint8_t st = _sendExpectAck(c, 4, 0x0A);
    _printAck("位置清零", st);
    return st;
}

uint8_t Stepper::_cmdClearProtect()
{
    uint8_t c[4] = {_addr, 0x0E, 0x52, 0x6B};
    uint8_t st = _sendExpectAck(c, 4, 0x0E);
    _printAck("解除堵转保护", st);
    return st;
}

uint8_t Stepper::_cmdEnable(bool en)
{
    // F3 使能帧 = [地址][F3][AB][使能][同步][6B] 共 6 字节(同步 0x00 = 立即执行)
    uint8_t c[6] = {_addr, 0xF3, 0xAB, (uint8_t)(en ? 0x01 : 0x00), 0x00, 0x6B};
    uint8_t st = _sendExpectAck(c, 6, 0xF3);
    _printAck(en ? "使能" : "松轴", st);
    return st;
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

// 探测到在线之后的自检与初始化(上电与运行时恢复共用)
void Stepper::_postOnlineInit()
{
    // 校准检查:0x3B bit1(Cal_Rdy)= 编码器已校准;未校准的电机位置闭环无效
    // 应答 [Addr] 3B [状态] 6B
    {
        uint8_t c[3] = {_addr, 0x3B, 0x6B};
        busSend(c, 3);
        uint8_t rx[16];
        size_t n = busReadReply(rx, sizeof(rx), MOTOR_FRAME_GAP_MS, MOTOR_UART_RX_TIMEOUT_MS);
        if (n >= 4 && rx[0] == _addr && rx[1] == 0x3B && !(rx[2] & 0x02))
        {
            Serial.printf("WARNING: %c 轴电机未校准(Cal_Rdy=0),请用屏幕菜单触发校准\n", _axis);
            Serial0.printf("WARNING: %c 轴电机未校准(Cal_Rdy=0),请用屏幕菜单触发校准\n", _axis);
        }
    }

    // 当前位置定义为软件零点(与开环版语义一致:位置计数从 0 开始)
    _cmdClearPosition();
    _coordOffset = 0;
    _currentPos = 0;
    _targetPos = 0;
    _moving = false;
    _fault = MotorFault::NONE;
    Serial.printf("%c 轴电机在线(地址 %d)\n", _axis, _addr);
    Serial0.printf("%c 轴电机在线(地址 %d)\n", _axis, _addr);
}

void Stepper::begin()
{
    _online = _queryOnline();
    if (!_online)
    {
        Serial.printf("ERROR: %c 轴电机(地址 %d)无应答!检查 UART 接线/地址/共地\n", _axis, _addr);
        Serial0.printf("ERROR: %c 轴电机(地址 %d)无应答!检查 UART 接线/地址/共地\n", _axis, _addr);
        // 离线不是终止状态:主循环会周期性 recheck(),驱动器晚上电或接线恢复后自动重新上线
        Serial.printf("       (%c 轴保持离线轮询,恢复后会自动重新上线)\n", _axis);
        Serial0.printf("       (%c 轴保持离线轮询,恢复后会自动重新上线)\n", _axis);
        return;
    }
    _postOnlineInit();
}

// 运行时重检测:仅离线时调用(主循环节流)。恢复在线则重跑自检与位置清零,
// 语义与上电一致(该轴离线期间位置本就不可信,重新定义零点反而让坐标重新自洽)
void Stepper::recheck()
{
    if (_online) return;
    if (!_queryOnline()) return;

    Serial.printf("(总线恢复) %c 轴电机重新上线\n", _axis);
    Serial0.printf("(总线恢复) %c 轴电机重新上线\n", _axis);
    _online = true;
    _postOnlineInit();
}

// 逐寄存器打印原始 hex 应答:有 hex = RX 通路通(问题在协议/地址/驱动器状态);
// 一个字节都没有 = 片外接线问题。用于一眼区分这两类故障
void Stepper::selfTest()
{
    if (!_online)
    {
        Serial.printf("--- %c 轴(地址 %d)离线,跳过自检 ---\n", _axis, _addr);
        Serial0.printf("--- %c 轴(地址 %d)离线,跳过自检 ---\n", _axis, _addr);
        return;
    }

    Serial.printf("--- %c 轴(地址 %d)自检 ---\n", _axis, _addr);
    Serial0.printf("--- %c 轴(地址 %d)自检 ---\n", _axis, _addr);

    static const struct { uint8_t func; const char* name; } regs[] = {
        {0x1F, "版本(1F)"},
        {0x3B, "回零状态(3B)"},
        {0x3A, "状态(3A)"},
        {0x24, "总线电压(24)"},   // 2 字节 mV。E2 保护若源于"低压"→ 查电机供电
        {0x33, "目标位置(33)"},
        {0x36, "实时位置(36)"},
        {0x32, "当前位置(32)"},
    };

    for (size_t r = 0; r < sizeof(regs) / sizeof(regs[0]); r++)
    {
        uint8_t rx[16];
        busDrain();
        uint8_t c[3] = {_addr, regs[r].func, 0x6B};
        busSend(c, 3);
        size_t n = busReadReply(rx, sizeof(rx), MOTOR_FRAME_GAP_MS, MOTOR_UART_RX_TIMEOUT_MS);

        for (int ch = 0; ch < 2; ch++)
        {
            Print& out = (ch == 0) ? (Print&)Serial : (Print&)Serial0;
            out.printf("  %s: ", regs[r].name);
            if (!printRawFrame(out, rx, n)) out.print("无应答");
            out.println();
        }
    }

    // 0x1F 版本译码(FW[2] HW[2];HW: bit15-12 系列 / bit11-8 类型(1=28) / bit7-0 硬件版本)
    {
        uint8_t c[3] = {_addr, 0x1F, 0x6B};
        uint8_t rx[16];
        busDrain();
        busSend(c, 3);
        size_t n = busReadReply(rx, sizeof(rx), MOTOR_FRAME_GAP_MS, MOTOR_UART_RX_TIMEOUT_MS);
        if (n >= 7 && rx[0] == _addr && rx[1] == 0x1F)
        {
            uint16_t fw = ((uint16_t)rx[2] << 8) | rx[3];
            uint16_t hw = ((uint16_t)rx[4] << 8) | rx[5];
            Serial.printf("  固件 FW=%u 系列=%u 类型=%u 硬件版本=0x%02X\n",
                          fw, (hw >> 12) & 0xF, (hw >> 8) & 0xF, hw & 0xFF);
            Serial0.printf("  固件 FW=%u 系列=%u 类型=%u 硬件版本=0x%02X\n",
                           fw, (hw >> 12) & 0xF, (hw >> 8) & 0xF, hw & 0xFF);
        }
    }

    // 0x24 总线电压(mV)。E2 保护里"低压"与"堵转/过流/过热"的排查方向完全不同,
    // 电压是最省事的一条判别线(24V 供电应读到约 24000mV;明显偏低就是供电问题)
    {
        uint8_t c[3] = {_addr, 0x24, 0x6B};
        uint8_t rx[16];
        busDrain();
        busSend(c, 3);
        size_t n = busReadReply(rx, sizeof(rx), MOTOR_FRAME_GAP_MS, MOTOR_UART_RX_TIMEOUT_MS);
        if (n >= 5 && rx[0] == _addr && rx[1] == 0x24)
        {
            uint16_t mv = ((uint16_t)rx[2] << 8) | rx[3];
            Serial.printf("  总线电压: %u mV (%.2f V)\n", mv, mv / 1000.0f);
            Serial0.printf("  总线电压: %u mV (%.2f V)\n", mv, mv / 1000.0f);
        }
    }

    // 0x42 驱动配置参数块(Emm 应答 33 字节 = 头 4 + 数据 28 + 6B)。
    // 关键项:细分(第 6 项,默认 16)决定"脉冲/圈"换算;电流三项解释各轴空载电流差异。
    // 发送帧是 4 字节 `Addr 42 6C 6B`(带辅助码 6C,不是通用的 3 字节格式)——漏掉 6B 会完全无应答。
    {
        uint8_t c[4] = {_addr, 0x42, 0x6C, 0x6B};
        uint8_t rx[48];
        busDrain();
        busSend(c, 4);
        size_t n = busReadReply(rx, sizeof(rx), MOTOR_FRAME_GAP_MS, 500);

        for (int ch = 0; ch < 2; ch++)
        {
            Print& out = (ch == 0) ? (Print&)Serial : (Print&)Serial0;
            out.print("  参数块(42): ");
            if (!printRawFrame(out, rx, n)) out.print("无应答");
            out.println();
        }

        // 数据从 rx[4] 起(参数序号 1..21):1..5 各 1 字节,6=细分、7=细分插补、8=自动熄屏 各 1 字节,
        // 9..11 各 2 字节,12..17 各 1 字节,18..21 各 2 字节,合计 28 字节
        if (n >= 33 && rx[0] == _addr && rx[1] == 0x42)
        {
            uint8_t type = rx[4];
            uint8_t subdiv = rx[9];
            uint16_t ocCur = ((uint16_t)rx[12] << 8) | rx[13];
            uint16_t clCur = ((uint16_t)rx[14] << 8) | rx[15];
            uint16_t outMv = ((uint16_t)rx[16] << 8) | rx[17];
            uint16_t stallCur = ((uint16_t)rx[26] << 8) | rx[27];
            uint16_t arrive = ((uint16_t)rx[30] << 8) | rx[31];
            for (int ch = 0; ch < 2; ch++)
            {
                Print& out = (ch == 0) ? (Print&)Serial : (Print&)Serial0;
                out.printf("  → 电机类型=%u(%s) 细分=%u %s\n", type,
                           (type == 0x19) ? "0.9°" : (type == 0x32) ? "1.8°" : "?",
                           subdiv,
                           (subdiv == 16) ? "(与固件假设一致)"
                                          : "(与固件假设的 16 不一致 —— 距离会按 16/该值 缩放!)");
                out.printf("  → 开环电流=%umA 闭环最大电流=%umA 最大输出电压=%umV×4=%umV 堵转检测电流=%umA 到位窗口=%u\n",
                           ocCur, clCur, outMv, outMv * 4, stallCur, arrive);
            }
        }
    }

    // 0x3A 状态位译码 —— "总线通但电机不转"几乎都能在这里看出原因:
    // 未使能 / 堵转保护把电机关了(需 0E 52 解除) / 限位输入触发(驱动器会拒绝运动,回 12/22)
    {
        uint8_t f = 0;
        if (_readStatusFlags(f))
        {
            for (int ch = 0; ch < 2; ch++)
            {
                Print& out = (ch == 0) ? (Print&)Serial : (Print&)Serial0;
                out.printf("  状态位: %s | %s | %s%s%s\n",
                           (f & 0x01) ? "已使能" : "**未使能**",
                           (f & 0x02) ? "已到位" : "未到位",
                           (f & 0x04) ? "**堵转** " : "",
                           (f & 0x08) ? "**堵转保护(电机已被关闭,需 0E 52 解除)** " : "",
                           (f & 0x30) ? "**限位输入已触发(驱动器会拒绝运动)**" : "");
            }
        }
        else
        {
            Serial.println("  状态位: 读 0x3A 失败");
            Serial0.println("  状态位: 读 0x3A 失败");
        }
    }

    int mA = _readPhaseCurrent();
    Serial.printf("  相电流(27): %d mA\n", mA);
    Serial0.printf("  相电流(27): %d mA\n", mA);
}

bool Stepper::isOnline() const
{
    return _online;
}

MotorFault Stepper::takeFault()
{
    MotorFault f = _fault;
    _fault = MotorFault::NONE;
    return f;
}

// ==================== 电机控制接口 ====================

void Stepper::enable()
{
    if (_online)
    {
        _cmdEnable(true);
        // 松轴期间可能被手动挪动,使能时以 0x32 位置寄存器重同步
        int32_t p;
        if (_readPositionPulses(p))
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
    _searching = false;  // 急停同时终止搜索态
    bool wasMoving = _moving;
    _moving = false;
    if (!_online) return;

    _cmdStopMotor();

    // 急停后驱动器仍在减速,立即读位置会读到"过程中的值" → 等停稳再读(test1 REVERSE_SETTLE_MS)
    if (wasMoving) delay(MOTOR_SETTLE_MS);

    // 立即重同步位置:位置轮询有 MOTOR_POS_POLL_MS 滞后,高速下急停位置会偏
    int32_t p;
    if (_readPositionPulses(p))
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
    _searching = false;
    _searchHit = false;
    _moveKickLeft = MOTOR_MOVE_KICK_MAX;   // 每次新目标都重新给足重发次数
    _beginMove(targetPulses);
}

// 搜索移动:与 moveTo 同一套守卫与启动流程,区别在运动期间 update() 以相电流阈值判堵转。
// announce=false 静默命中/未命中明文行(批量搜索场景避免逐行刷屏;扫描终端搜索只播报首行)
void Stepper::searchTo(long targetPulses, bool announce, int stallMa,
                       bool pollPositionDuringSearch, bool detectEncoderFreeze)
{
    _searchAnnounce = announce;
    _searchStallMa = stallMa;
    _searchPollPos = pollPositionDuringSearch;
    _searchFreezeDetect = detectEncoderFreeze;
    _searchHitByEncoder = false;
    _encRefValid = false;
    _encRefRaw = 0;
    _encRefMs = 0;
    _encErrCount = 0;
    _searching = true;
    _searchHit = false;
    _overCurrentCount = 0;
    _currentErrCount = 0;
    _lastSearchMa = -1;
    _maxSearchMa = -1;
    _lastCurrentPollMs = millis();
    _lastEncPollMs = millis();
    _beginMove(targetPulses);
}

void Stepper::_beginMove(long targetPulses)
{
    // 未使能:以前是静默 return,命令被丢弃且扫描状态机以为已到位 → 故障完全不可见
    if (!_enabled)
    {
        _fault = MotorFault::NOT_ENABLED;
        _currentPos = targetPulses;
        _targetPos = targetPulses;
        _moving = false;
        _searching = false;  // 命令被丢弃,搜索同步终止(否则残留标志挂在没有运动的轴上)
        unsigned long now = millis();
        if (now - _lastWarnMs >= 2000)
        {
            _lastWarnMs = now;
            Serial.printf("WARNING: %c 轴未使能,运动命令被丢弃\n", _axis);
            Serial0.printf("WARNING: %c 轴未使能,运动命令被丢弃\n", _axis);
        }
        return;
    }

    // 离线电机:置故障标志,按"已到位"返回避免状态机死等——假坐标最多撑到下一帧,
    // Scanner::update() 的 takeFault() 会消费该故障并中止扫描
    if (!_online)
    {
        _fault = MotorFault::OFFLINE;
        _currentPos = targetPulses;
        _targetPos = targetPulses;
        _moving = false;
        _searching = false;  // 命令被跳过,搜索同步终止(标志残留会污染下一次 searchHit() 判读)
        unsigned long now = millis();
        if (now - _lastWarnMs >= 2000)
        {
            _lastWarnMs = now;
            Serial.printf("WARNING: %c 轴电机离线,运动命令被跳过\n", _axis);
            Serial0.printf("WARNING: %c 轴电机离线,运动命令被跳过\n", _axis);
        }
        return;
    }

    _retryLeft = MOTOR_MAX_RETRY;
    _startMove(targetPulses);
}

// 位置基准统一取当场读回的 0x32(单位就是脉冲,无换算);读不到退回软件跟踪值。
// 帧里的"脉冲数"字段含义随 MOTOR_MOVE_MODE 变化:
//   0x01 绝对定位 → 填**绝对目标**(驱动器坐标),基准是驱动器自己的坐标零点;
//   0x02 相对位置 → 填目标与当前位置之差的绝对值。
// 两种模式的共同点:基准都来自当场读回的实时位置/明确零点,不用 0x33 那个单位随固件
// 而变(65536/圈 或 直接按脉冲,差 20.48 倍)的目标寄存器 —— 那正是 test1 修正 9 的根因。
void Stepper::_startMove(long targetPulses)
{
    int32_t cur;
    if (!_readPositionPulses(cur))
        cur = _softToDriver(_currentPos);   // 读不到则按软件位置推算(总线偶发错误时仍能走)
    // 无位移兜底的基准:本程起点(软件坐标)。cur 读不到时由软件跟踪值推算,两者语义一致。
    const long startSoft = _driverToSoft(cur);

    int32_t target = _softToDriver(targetPulses);
#if MOTOR_MOVE_MODE == 0x01
    if (target < 0) target = 0;             // 绝对模式下驱动器坐标零点不能为负
#endif
    int32_t delta = target - cur;
    if (delta == 0)
    {
        _currentPos = targetPulses;
        _targetPos = targetPulses;
        _moving = false;
        if (_searching) { _searching = false; _searchHit = false; }  // 已在目标=非堵转命中,别留搜索标志
        return;
    }

    uint8_t dir = (delta > 0) ? DIR_POS : DIR_NEG;
    uint32_t travel = (uint32_t)(delta > 0 ? delta : -delta);   // 实际行程(用于超时估算)
#if MOTOR_MOVE_MODE == 0x01
    uint32_t pulses = (uint32_t)target;                          // 绝对模式:帧里是绝对目标
#else
    uint32_t pulses = travel;
#endif
    uint16_t rpm = _speedToRpm();

    uint8_t st = _cmdMovePosition(dir, rpm, pulses, MOTOR_MOVE_MODE);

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
            st = _cmdMovePosition(dir, rpm, pulses, MOTOR_MOVE_MODE);
        }
    }

    if (st != 0x02 && st != 0x9F && st != 0xFF)
    {
        // 明确失败(EE 格式错误 / 持续 E2):不动,置故障标志,按已到位处理避免死等;
        // 故障由 Scanner::update() 的 takeFault() 消费并中止扫描
        Serial.printf("ERROR: %c 轴运动命令失败(状态 0x%02X),请检查电源/堵转/过热\n", _axis, st);
        Serial0.printf("ERROR: %c 轴运动命令失败(状态 0x%02X),请检查电源/堵转/过热\n", _axis, st);
        _fault = MotorFault::CMD_REJECTED;
        _currentPos = targetPulses;
        _targetPos = targetPulses;
        _moving = false;
        _searching = false;  // 命令被拒,搜索同步终止
        return;
    }

    // 无应答(0xFF):命令可能根本没到驱动器(共享总线上丢帧/与其他轴的应答碰撞)。
    // 原实现完全静默,现场只能看到半分钟后的"运动超时";至少打一行告警便于定位,
    // 之后的位移由 update() 的无位移兜底负责重发。
    if (st == 0xFF)
    {
        const unsigned long now = millis();
        if (now - _lastWarnMs >= 2000)
        {
            _lastWarnMs = now;
            Serial.printf("WARNING: %c 轴位置命令无应答(0xFF),按已下发处理 — 若轴不动,查总线/驱动器使能\n", _axis);
            Serial0.printf("WARNING: %c 轴位置命令无应答(0xFF),按已下发处理 — 若轴不动,查总线/驱动器使能\n", _axis);
        }
    }

    _targetPos = targetPulses;
    _moving = true;
    _sawClear = false;
    _moveStartMs = millis();
    _moveStartPos = startSoft;
    _lastProgressMs = _moveStartMs;
    _estMoveMs = _estMoveDurationMs(travel, rpm);   // 按实际行程估算,不是帧里的绝对值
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

// 到位:读 0x32 位置寄存器校验误差,超差报警;位置以实测为准
void Stepper::_finishArrive()
{
#if MOTOR_POS_DIAG
    // 到位打印驱动器原始读数,用于标定"脉冲/圈"与导程:
    // 命令 ΔN 脉冲后读 Δ0x36(Emm 下 65536 = 1 圈)→ 实际脉冲/圈 = ΔN × 65536 / Δ0x36
    {
        long p32 = (long)_readPosReg(0x32);
        long p36 = (long)_readPosReg(0x36);
        for (int ch = 0; ch < 2; ch++)
        {
            Print& out = (ch == 0) ? (Print&)Serial : (Print&)Serial0;
            out.printf("[%c] 到位: 0x32=%ld 脉冲  0x36=%ld  软件目标=%ld\n",
                       _axis, p32, p36, _targetPos);
        }
    }
#endif

    int32_t p;
    if (_readPositionPulses(p))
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
    if (_searching) { _searching = false; _searchPollPos = false; _searchHit = false; }  // 到达而非堵转 → 搜索未命中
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
    _fault = MotorFault::STALL;
    Serial.printf("ERROR: %c 轴反复堵转,已停止。排除卡阻后重新命令\n", _axis);
    Serial0.printf("ERROR: %c 轴反复堵转,已停止。排除卡阻后重新命令\n", _axis);
}

// 搜索收尾:停止(含 150ms 稳定 + 0x32 重同步) + 保护已锁存才清 + 明文打印结果。
// 明文行(非 ERROR/WARNING 前缀)上位机解析器忽略,只落在串口监控里,供阈值标定/排查
void Stepper::_finishSearch(bool hit)
{
    _searching = false;
    _searchPollPos = false;
    _searchFreezeDetect = false;
    _encRefValid = false;
    _searchHit = hit;
    stop();

    // 驱动保护已锁存才发解除(不白发 0E 52 占应答窗口,不产生垃圾告警)
    uint8_t flags = 0;
    if (_readStatusFlags(flags) && (flags & 0x08)) _cmdClearProtect();

    // 明文行可静默(批量搜索逐行打印太吵);错误/告警行不受 announce 影响,另有出处
    if (_searchAnnounce)
    {
        char cur[16], peak[16];
        if (_lastSearchMa < 0) strcpy(cur, "未知");
        else snprintf(cur, sizeof(cur), "%dmA", _lastSearchMa);
        if (_maxSearchMa < 0) strcpy(peak, "未知");
        else snprintf(peak, sizeof(peak), "%dmA", _maxSearchMa);

        const char* how = hit
                              ? (_searchHitByEncoder ? "命中(编码器无位移)"
                                                     : "命中(堵转)")
                              : "未命中(到达搜索终点)";
        Serial.printf("[%c] 搜索%s: 相电流=%s(峰值=%s,阈值=%dmA)\n",
                      _axis, how, cur, peak, _searchStallMa);
        Serial0.printf("[%c] 搜索%s: 相电流=%s(峰值=%s,阈值=%dmA)\n",
                       _axis, how, cur, peak, _searchStallMa);
    }
}

// 搜索轮询:相电流(0x27)判命中,0x3A 兜底(驱动保护=命中、到达=未命中),
// 归零时再加 0x36 编码器冻结兜底(相电流始终升不到阈值的情况);各路按超期比例公平交替。
// ⚠ 每次事务本身含 ≥20ms 帧间隔(busReadReply 等 gap 判帧),"now - _lastCurrentPollMs >= 20"
// 几乎恒成立——原实现把电流分支放最前且每次 return,0x3A 兜底被彻底饿死(驱动保护=命中、
// 到达=未命中两条路径永不执行,搜索未命中只能等运动超时兜底、误报"运动超时")。
// 两者都到期时优先"超期比例"更大的一方,保证各自按自身周期被服务;仍保持每次最多一次事务
void Stepper::_updateSearch(unsigned long now)
{
    const unsigned long overdueCur = now - _lastCurrentPollMs;
    const unsigned long overdueSt  = now - _lastStatusPollMs;
    const bool curDue = overdueCur >= MOTOR_SEARCH_CURRENT_POLL_MS;
    const bool stDue  = overdueSt  >= MOTOR_STATUS_POLL_MS;

    // 可选位置轮询(当前调用方均传 false:单向采样下返回段不采样,中途不需要坐标)。
    // 三路按“超期/周期”比例选最该服务的一路,每次仍只做一次总线事务。
    if (_searchPollPos)
    {
        const unsigned long overduePos = now - _lastPosPollMs;
        if (overduePos >= MOTOR_POS_POLL_MS)
        {
            const unsigned long scoreSt  = overdueSt / MOTOR_STATUS_POLL_MS;
            const unsigned long scoreCur = overdueCur / MOTOR_SEARCH_CURRENT_POLL_MS;
            const unsigned long scorePos = overduePos / MOTOR_POS_POLL_MS;
            if (scorePos >= scoreSt && scorePos >= scoreCur)
            {
                _lastPosPollMs = now;
                int32_t p;
                if (_readPositionPulses(p)) _currentPos = _driverToSoft(p);
                return;
            }
        }
    }

    // 编码器冻结兜底(归零搜索,与 _searchPollPos 互斥使用)。
    // 与电流/状态轮询按"超期/周期"比例公平竞争,避免冻结判定把另两路饿死。
    if (_searchFreezeDetect)
    {
        const unsigned long overdueEnc = now - _lastEncPollMs;
        if (overdueEnc >= MOTOR_SEARCH_ENCODER_POLL_MS)
        {
            const unsigned long scoreEnc = overdueEnc / MOTOR_SEARCH_ENCODER_POLL_MS;
            const bool stWins  = stDue  && overdueSt  / MOTOR_STATUS_POLL_MS > scoreEnc;
            const bool curWins = curDue && overdueCur / MOTOR_SEARCH_CURRENT_POLL_MS > scoreEnc;
            if (!stWins && !curWins)
            {
                _lastEncPollMs = now;
                _pollEncoderFreeze(now);
                return;
            }
        }
    }

    if (stDue && (!curDue || overdueSt * MOTOR_SEARCH_CURRENT_POLL_MS > overdueCur * MOTOR_STATUS_POLL_MS))
    {
        _lastStatusPollMs = now;
        uint8_t flags;
        if (_readStatusFlags(flags))
        {
            if (flags & 0x0C)  // 驱动保护触发:电机已被驱动器停住,按堵转命中
            {
                _finishSearch(true);
                return;
            }
            if (flags & 0x02)  // 到达搜索终点而非堵转 = 未命中
            {
                if (_sawClear || now - _moveStartMs >= _estMoveMs) _finishArrive();
            }
            else
            {
                _sawClear = true;
            }
        }
        return;
    }

    if (curDue)
    {
        _lastCurrentPollMs = now;

        int ma = _readPhaseCurrent();
        if (ma < 0)
        {
            if (++_currentErrCount >= MOTOR_SEARCH_CURRENT_ERR_MAX)
            {
                Serial.printf("ERROR: %c 轴相电流(0x27)连续读取失败,搜索中止\n", _axis);
                Serial0.printf("ERROR: %c 轴相电流(0x27)连续读取失败,搜索中止\n", _axis);
                _finishSearch(false);
            }
            return;
        }
        _currentErrCount = 0;
        _lastSearchMa = ma;
        if (ma > _maxSearchMa) _maxSearchMa = ma;

        if (now - _moveStartMs < MOTOR_SEARCH_IGNORE_MS) return;  // 起步加速段不判定

        if (ma >= _searchStallMa)
        {
            if (++_overCurrentCount >= MOTOR_SEARCH_STALL_SAMPLES) _finishSearch(true);
        }
        else
        {
            _overCurrentCount = 0;
        }
    }
}

// 0x36 实时位置冻结判定:判定窗口内原始计数几乎不变 → 判堵转命中。
// 只比较变化量,不做单位换算(test1 修正 9 的坑是拿 0x36 做位置基准,不是判冻结)。
// 读不到 0x36 的驱动器连续失败后自动关闭本兜底,退回纯相电流判据。
void Stepper::_pollEncoderFreeze(unsigned long now)
{
    int32_t raw = _readPosReg(0x36);
    if (raw == INT32_MIN)
    {
        if (++_encErrCount >= MOTOR_SEARCH_ENCODER_ERR_MAX)
        {
            _searchFreezeDetect = false;
            Serial.printf("WARNING: %c 轴 0x36 连续读取失败,关闭编码器冻结兜底,仅用相电流判堵转\n", _axis);
            Serial0.printf("WARNING: %c 轴 0x36 连续读取失败,关闭编码器冻结兜底,仅用相电流判堵转\n", _axis);
        }
        return;
    }
    _encErrCount = 0;

    // 不用相电流那套 400ms 起步忽略窗口:编码器判据看的是"有没有位移",
    // 正常起步/加速期间位移远大于阈值,不会误判;而轴本来就在止点时可提前 ~400ms 停车,
    // 显著缩短堵转噪声持续时间。100ms 窗口在最低搜索速度 0.5mm/s 下仍有约 40 脉冲位移,余量足够。
    if (!_encRefValid)
    {
        _encRefRaw = raw;
        _encRefMs = now;
        _encRefValid = true;
        return;
    }

    if (now - _encRefMs < MOTOR_SEARCH_ENCODER_FREEZE_MS) return;

    int64_t delta = (int64_t)raw - (int64_t)_encRefRaw;
    if (delta < 0) delta = -delta;
    if (delta < MOTOR_SEARCH_ENCODER_FREEZE_DELTA)
    {
        _searchHitByEncoder = true;
        _finishSearch(true);
    }
    else
    {
        _encRefRaw = raw;
        _encRefMs = now;
    }
}

// ==================== 主循环(非阻塞) ====================
// 常规轮询路径每次调用最多一次 UART 事务:状态轮询(到位检测)与位置轮询(线扫追赶采样)按"超期比例"择一
// (例外分支按单次调用的事务数:到位校验 2 次、堵转解除重发 4 次、超时兜底 3 次、搜索收尾 3~4 次)

void Stepper::update()
{
    if (!_moving || !_online) return;

    unsigned long now = millis();

    // 超时兜底:预估时长 ×2 + 2s 仍未到位 → 急停 + 重同步 + 报警
    if (now - _moveStartMs > _estMoveMs * 2 + 2000)
    {
        const bool wasSearch = _searching;
        _cmdStopMotor();
        int32_t p;
        const bool posOk = _readPositionPulses(p);
        if (posOk) _currentPos = _driverToSoft(p);
        uint8_t flags = 0;
        const bool flagsOk = _readStatusFlags(flags);
        _moving = false;
        _searching = false;  // 超时终止搜索
        _fault = MotorFault::TIMEOUT;
        // 现场只有这一行可看(扫描中上位机不记录原始 RX 行),把判定依据一起打出来:
        // 目标/当前(0x32)差多少、驱动器 0x3A 到底报了什么、是不是行末返回的搜索段。
        Serial.printf("ERROR: %c 轴运动超时,已急停。目标=%ld 当前=%ld%s 状态=0x%02X%s 搜索=%d — 检查是否堵转/电源/总线丢帧\n",
                      _axis, _targetPos, _currentPos, posOk ? "" : "(读取失败)",
                      flags, flagsOk ? "" : "(读取失败)", wasSearch ? 1 : 0);
        Serial0.printf("ERROR: %c 轴运动超时,已急停。目标=%ld 当前=%ld%s 状态=0x%02X%s 搜索=%d\n",
                       _axis, _targetPos, _currentPos, posOk ? "" : "(读取失败)",
                       flags, flagsOk ? "" : "(读取失败)", wasSearch ? 1 : 0);
        return;
    }

    // 搜索移动:相电流判定(0x3A 兜底),不走常规到位/保护路径
    if (_searching)
    {
        _updateSearch(now);
        return;
    }

    // 普通运动的"无位移"兜底(搜索段不走这里:搜索本来就可能顶着止点不动)。
    // 0x32 在窗口内没变化 = 位置命令没被执行(丢帧/驱动器未使能/机械卡阻)。
    // 先重发(模式 0x02 从当场位置重算,不会叠加距离);若已经停在目标上,d=0 直接收尾,
    // 正好把"驱动器到位标志不来"变成正常结束。重发几次仍不动才报故障,不再空等 2×预估+2s。
    {
        long moved = _currentPos - _moveStartPos;
        if (moved < 0) moved = -moved;
        if (moved > MOTOR_MOVE_STALL_PULSES)
        {
            _moveStartPos = _currentPos;
            _lastProgressMs = now;
        }
        else if (now - _lastProgressMs >= MOTOR_MOVE_STALL_MS)
        {
            // 位置已经落在目标容差内:轴其实到位了,只是驱动器没把 0x3A bit1 置起来
            // (顶住止点/静摩擦/到位窗口偏小时常见)。按到位收尾,避免整批扫描被拖到超时。
            long err = _currentPos - _targetPos;
            if (err < 0) err = -err;
            if (err <= MOTOR_POS_TOL_PULSES)
            {
                Serial.printf("WARNING: %c 轴已在目标 %.2fmm 内但到位标志未置位,按到位处理\n",
                              _axis, (float)err / MOTOR_PULSES_PER_MM);
                Serial0.printf("WARNING: %c 轴已在目标容差内但到位标志未置位,按到位处理\n", _axis);
                _finishArrive();
                return;
            }
            if (_moveKickLeft > 0)
            {
                _moveKickLeft--;
                Serial.printf("WARNING: %c 轴运动无位移(%ld 脉冲/%.1fs),重发位置命令(剩余 %d 次)\n",
                              _axis, moved, MOTOR_MOVE_STALL_MS / 1000.0f, _moveKickLeft);
                Serial0.printf("WARNING: %c 轴运动无位移(%ld 脉冲/%.1fs),重发位置命令(剩余 %d 次)\n",
                               _axis, moved, MOTOR_MOVE_STALL_MS / 1000.0f, _moveKickLeft);
                _startMove(_targetPos);
                _lastProgressMs = millis();
                return;
            }
            _cmdStopMotor();
            int32_t p;
            if (_readPositionPulses(p)) _currentPos = _driverToSoft(p);
            _moving = false;
            _fault = MotorFault::TIMEOUT;
            Serial.printf("ERROR: %c 轴运动无位移,已停止。目标=%ld 当前=%ld — 查总线/驱动器使能/机械卡阻\n",
                          _axis, _targetPos, _currentPos);
            Serial0.printf("ERROR: %c 轴运动无位移,已停止。目标=%ld 当前=%ld\n",
                           _axis, _targetPos, _currentPos);
            return;
        }
    }

    // 状态(到位判定)与位置(线扫追赶采样的坐标新鲜度)两次轮询都到期时,按"谁超期更久"选一个,
    // 与 _updateSearch 同一套。原实现是硬优先级 if / else if:只要循环一圈 ≥ MOTOR_STATUS_POLL_MS,
    // 状态分支就每圈独占、位置分支永远轮不到 —— 实测位置 70~90ms 才刷一次,
    // 线扫 7~9 个 0.1mm 网格点被打上同一个值。仍保持每次调用最多一次总线事务。
    const unsigned long overdueSt  = now - _lastStatusPollMs;
    const unsigned long overduePos = now - _lastPosPollMs;
    const bool stDue  = overdueSt  >= MOTOR_STATUS_POLL_MS;
    const bool posDue = overduePos >= MOTOR_POS_POLL_MS;

    if (stDue && (!posDue || overdueSt * MOTOR_POS_POLL_MS > overduePos * MOTOR_STATUS_POLL_MS))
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
        return;
    }

    if (posDue)
    {
        _lastPosPollMs = now;
        int32_t p;
        if (_readPositionPulses(p))
            _currentPos = _driverToSoft(p);
    }
}

// ==================== 位置 ====================

long Stepper::getPosition() const
{
    return _currentPos;
}

// 把当前物理位置定义为 pos:以 0x32 位置寄存器重算坐标偏移
void Stepper::setPosition(long pos)
{
    int32_t q;
    if (_online && _readPositionPulses(q))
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
