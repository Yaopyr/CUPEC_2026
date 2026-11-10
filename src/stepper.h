// ZDT_XS 闭环步进驱动(UART 总线版)
//
// 与原开环 LEDC 版差异:
//   - 三轴共用 UART1 总线(地址 1/2/3),驱动器内部梯形加减速,MCU 只发位置命令并轮询到位
//   - 速度单位为 mm/s(setSpeed),内部换算为 RPM 发给驱动器
//   - 位置反馈来自 0x32 位置寄存器(输入脉冲数,非编码器寄存器),到位后校验误差,超差报警
//
// 坐标映射:软件坐标 s(scanner 看到的脉冲坐标) ↔ 驱动器坐标 q = _coordOffset + _dirSign × s
//   _dirSign=-1 逐轴实现机械反向(当前三轴均 -1);setPosition(p) 把"当前实时位置"定义为 p(重算偏移)
//
// 位置基准统一用 0x32(输入脉冲数,单位就是脉冲,零换算),运动模式统一用 2(相对当前实时位置):
//   基准 = 当场读回的 0x32,本程脉冲数 = 目标 − 基准,每程都从电机实际所在处重算,
//   急停/堵转打断后不会把没走完的部分算进去,误差不累积。
//   0x33/0x36 的单位随固件不同(65536/圈 或 直接按脉冲,差 20.48 倍),且换算系数要等
//   "完整走到范围端"才标定得上 —— 力控场景里永远轮不到,算出的 delta 会差 20 倍甚至反向
//   (test1 修正 9 的根因)。故不再使用。

#ifndef STEPPER_H
#define STEPPER_H

#include "config.h"

// 运动命令未能执行的原因(置故障标志;Scanner::update() 每帧 takeFault() 消费,非 NONE 即中止扫描)
enum class MotorFault : uint8_t
{
    NONE = 0,
    NOT_ENABLED,   // 未使能,命令被丢弃
    OFFLINE,       // 总线无应答,命令被跳过
    CMD_REJECTED,  // 驱动器明确拒绝(EE / 持续 E2)
    TIMEOUT,
    STALL,
};

const char* motorFaultName(MotorFault f);

class Stepper
{
public:
    Stepper(uint8_t addr, char axisName);

    // 初始化共用 UART1 总线(所有电机实例共用,setup() 中在任何 begin() 前调用一次)
    // 含 RX 空闲电平探测 + UART 片内回环自检,失败时打印可直接照做的排查提示
    static void beginBus();

    // 广播读 ID(00 15 6B,与地址设置无关):有应答但地址不是 1/2/3 → 地址设错;
    // 完全无应答 → 片外接线/电平问题。同样在所有 begin() 前调用一次
    static bool probeBus();

    void begin();                  // 在线检测(0x1F) + 校准检查(0x3B) + 位置清零(0x0A)
    void enable();                 // 使能并重同步位置(松轴期间被手动挪动也能跟踪)
    void disable();                // 松轴
    bool isEnabled() const;
    bool isOnline() const;

    // 运行时重检测:仅离线时调用(主循环节流于 MOTOR_RECHECK_MS 间隔)。
    // 恢复在线则重跑完整自检。没有它,首轮探测失败会让该轴永久离线(必须断电重启)
    void recheck();

    void invertDirection(bool inverted);
    void setSpeed(float mmPerSec); // 扫描/移动速度(mm/s),下次 moveTo 生效
    void stop();                   // 立即停止并重同步位置

    void moveTo(long targetPulses);
    void moveRelative(long pulses);

    // 搜索移动:朝 targetPulses 方向持续运动,期间以相电流(0x27)阈值判堵转,命中即停。
    // 归零寻端/扫描对刀用。结果用 searchHit() 取:true=堵转命中;
    // false=到达搜索终点(未命中)/被停止/故障(未使能、离线、命令被拒)。
    // announce=false 静默命中/未命中明文行(批量搜索场景避免逐行刷屏;扫描终端搜索只播报首行)
    // stallMa=本次搜索的堵转相电流阈值(mA),默认归零/返回的通用阈值;
    // 扫描对刀接触样品力度不同,传 MOTOR_PROBE_STALL_CURRENT_MA
    // pollPositionDuringSearch=true:搜索期间按 MOTOR_POS_POLL_MS 额外轮询 0x32 位置。
    // 当前所有调用方(归零/扫描对刀/行末返回)都传 false:单向采样下返回段不采样,
    // 中途不需要坐标,置 true 只会多占总线时间。
    // detectEncoderFreeze=true:同时按 MOTOR_SEARCH_ENCODER_POLL_MS 轮询 0x36,
    // 判定窗口内编码器无位移也计为堵转命中——相电流升不到阈值的机械止点用它兜底。
    // 归零三轴与行末返回启用;扫描对刀不启用。
    void searchTo(long targetPulses, bool announce = true,
                  int stallMa = MOTOR_STALL_CURRENT_MA,
                  bool pollPositionDuringSearch = false,
                  bool detectEncoderFreeze = false);
    bool searchHit() const { return _searchHit; }

    bool isMoving() const;
    void update();                 // 非阻塞:每次最多一次 UART 事务(状态/位置轮询按"超期比例"择一)

    long getPosition() const;      // 软件坐标(脉冲);运动中由位置轮询刷新
    void setPosition(long pos);    // 把当前物理位置定义为 pos(软件零点设定用)

    // 逐寄存器打印原始 hex 应答 + 0x3A 状态位译码 + 相电流。
    // "总线通、命令发了、电机不转"几乎都能在这里看出原因(未使能/堵转保护/限位触发)
    void selfTest();

    MotorFault takeFault();        // 取走并清除故障标志

private:
    uint8_t _addr;
    char    _axis;                 // 轴名('X'/'Y'/'Z'),仅用于日志
    bool    _enabled;
    bool    _moving;
    bool    _online;               // 在线检测结果;离线时 moveTo 跳过运动并置 MotorFault::OFFLINE
    int     _dirSign;              // 坐标映射方向(1 正向 / -1 反向)
    long    _currentPos;           // 软件坐标当前位置(脉冲)
    long    _targetPos;            // 软件坐标目标位置(脉冲)
    int32_t _coordOffset;          // 驱动器坐标偏移(脉冲)
    float   _speedMmps;
    MotorFault _fault;

    unsigned long _moveStartMs;
    unsigned long _estMoveMs;      // 本次运动预估时长(两阶段到位检测的兜底)
    unsigned long _lastStatusPollMs;
    unsigned long _lastPosPollMs;
    unsigned long _lastWarnMs;     // 离线/故障告警节流
    bool    _sawClear;             // 两阶段到位检测:已观察到到位标志清零
    int     _retryLeft;            // 堵转保护解除后的剩余重发次数
    long    _moveStartPos;         // 本程运动起点(软件坐标,由 0x32 换算),无位移兜底用
    unsigned long _lastProgressMs; // 最近一次观察到位置实际变化的时刻
    int     _moveKickLeft;         // 无位移重发位置命令的剩余次数(仅普通 moveTo)

    // 搜索移动(归零寻端/扫描对刀)状态
    bool    _searching;            // 搜索中:update() 走相电流判定分支
    bool    _searchHit;            // 上次搜索是否因堵转命中结束
    int     _overCurrentCount;     // 连续超阈值计数(达 MOTOR_SEARCH_STALL_SAMPLES 判堵转)
    int     _currentErrCount;      // 0x27 连续读失败计数(达上限中止搜索)
    int     _lastSearchMa;         // 最近一次读到的相电流(mA,-1=未读到)
    int     _maxSearchMa;          // 本次搜索读到的相电流峰值(mA,-1=未读到),供阈值标定
    int     _searchStallMa;        // 本次搜索的堵转阈值(mA),searchTo 入参,默认通用阈值
    bool    _searchPollPos;        // 搜索期间是否额外轮询 0x32 位置(当前调用方均传 false)
    unsigned long _lastCurrentPollMs;
    bool    _searchAnnounce;       // 搜索收尾打印明文行(false=静默)

    // 编码器无位移兜底(相电流阈值够不到时)
    bool    _searchFreezeDetect;   // 本次搜索是否启用 0x36 冻结判定
    bool    _searchHitByEncoder;   // 命中由冻结判定触发(仅用于日志区分)
    bool    _encRefValid;          // 已建立判定窗口基准
    int32_t _encRefRaw;            // 窗口起点的 0x36 原始值
    unsigned long _encRefMs;       // 窗口起点时间
    unsigned long _lastEncPollMs;
    int     _encErrCount;          // 0x36 连续读失败计数(达上限关闭兜底)

    // ---- 坐标换算 ----
    int32_t _softToDriver(long s) const;
    long    _driverToSoft(int32_t q) const;

    // ---- 总线协议(每个实例独立,但物理总线共享,靠地址区分) ----
    uint8_t _sendExpectAck(const uint8_t* cmd, size_t len, uint8_t func);
    bool    _readStatusFlags(uint8_t& flags);
    bool    _readArrived();
    int32_t _readPosReg(uint8_t func);                 // 原始 Emm 单位,失败返回 INT32_MIN
    bool    _readPositionPulses(int32_t& pulses);      // 0x32 当前位置(单位就是脉冲,零换算)
    int     _readPhaseCurrent();                       // 0x27 相电流(mA),失败返回 -1
    void    _printAck(const char* what, uint8_t st);   // 译码打印非正常应答(正常状态静默)

    // ---- 命令 ----
    uint8_t _cmdMovePosition(uint8_t dir, uint16_t rpm, uint32_t pulses, uint8_t mode); // 0xFD
    uint8_t _cmdStopMotor();       // FE 98 00
    uint8_t _cmdClearPosition();   // 0A 6D
    uint8_t _cmdClearProtect();    // 0E 52
    uint8_t _cmdEnable(bool en);   // F3 AB 01/00
    bool    _queryOnline();        // 0x1F 任意应答即在线

    // ---- 运动内部流程 ----
    void    _postOnlineInit();             // 探测到在线之后的自检 + 位置清零(上电与运行时恢复共用)
    void    _beginMove(long targetPulses); // moveTo/searchTo 共用:守卫 + 启动运动
    void    _startMove(long targetPulses); // 读 0x32 定基准 → 计算 delta → 发 0xFD(模式 2)
    void    _finishArrive();               // 到位:读 0x32 校验误差并更新位置
    void    _finishSearch(bool hit);       // 搜索收尾:停 + 重同步 + 保护锁存才清 + 明文打印
    void    _updateSearch(unsigned long now); // 搜索轮询:相电流判定优先,0x3A 兜底
    void    _pollEncoderFreeze(unsigned long now); // 0x36 无位移判定(相电流阈值够不到时兜底)
    void    _handleProtect();              // 堵转/保护:解除并重发,无重试次数则停
    uint32_t _estMoveDurationMs(uint32_t pulses, uint16_t rpm) const;
    uint16_t _speedToRpm() const;
};

#endif
