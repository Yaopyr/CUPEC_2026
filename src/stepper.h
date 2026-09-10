// ZDT_XS 闭环步进驱动(UART 总线版)
//
// 与原开环 LEDC 版差异:
//   - 三轴共用 UART1 总线(地址 1/2/3),驱动器内部梯形加减速,MCU 只发位置命令并轮询到位
//   - 速度单位为 mm/s(setSpeed),内部换算为 RPM 发给驱动器
//   - 位置反馈来自编码器(0x36 实时位置),到位后校验误差,超差报警
//
// 坐标映射:软件坐标 s(scanner 看到的脉冲坐标) ↔ 驱动器坐标 q = _coordOffset + _dirSign × s
//   _dirSign=-1 实现 Y 轴机械反向;setPosition(p) 把"当前实时位置"定义为 p(重算偏移)
//
// 位置模式(0xFD)固定用运动模式 0(相对上一输入目标),每次发运动前先读 0x33 同步参考,
// 消除"停车是否改写目标寄存器"的不确定性(test1 现场验证方案)

#ifndef STEPPER_H
#define STEPPER_H

#include "config.h"

class Stepper
{
public:
    Stepper(uint8_t addr, char axisName);

    // 初始化共用 UART1 总线(所有电机实例共用,setup() 中在任何 begin() 前调用一次)
    static void beginBus();

    void begin();                  // 在线检测(0x1F) + 校准检查(0x3B) + 位置清零(0x0A)
    void enable();                 // 使能并重同步位置(松轴期间被手动挪动也能跟踪)
    void disable();                // 松轴
    bool isEnabled() const;

    void invertDirection(bool inverted);
    void setSpeed(float mmPerSec); // 扫描/移动速度(mm/s),下次 moveTo 生效
    void stop();                   // 立即停止并重同步位置

    void moveTo(long targetPulses);
    void moveRelative(long pulses);
    bool isMoving() const;
    void update();                 // 非阻塞:每次最多一次 UART 事务(状态轮询优先,其次位置轮询)

    long getPosition() const;      // 软件坐标(脉冲);运动中由 0x36 轮询刷新
    void setPosition(long pos);    // 把当前物理位置定义为 pos(软件零点设定用)

private:
    uint8_t _addr;
    char    _axis;                 // 轴名('X'/'Y'/'Z'),仅用于日志
    bool    _enabled;
    bool    _moving;
    bool    _online;               // begin() 在线检测结果;离线时 moveTo 直接视为到达
    int     _dirSign;              // 坐标映射方向(1 正向 / -1 反向)
    long    _currentPos;           // 软件坐标当前位置(脉冲)
    long    _targetPos;            // 软件坐标目标位置(脉冲)
    int32_t _coordOffset;          // 驱动器坐标偏移(脉冲)
    float   _speedMmps;

    unsigned long _moveStartMs;
    unsigned long _estMoveMs;      // 本次运动预估时长(两阶段到位检测的兜底)
    unsigned long _lastStatusPollMs;
    unsigned long _lastPosPollMs;
    unsigned long _lastWarnMs;     // 离线/故障告警节流
    bool    _sawClear;             // 两阶段到位检测:已观察到到位标志清零
    int     _retryLeft;            // 堵转保护解除后的剩余重发次数

    // ---- 坐标换算 ----
    int32_t _softToDriver(long s) const;
    long    _driverToSoft(int32_t q) const;

    // ---- 总线协议(每个实例独立,但物理总线共享,靠地址区分) ----
    uint8_t _sendExpectAck(const uint8_t* cmd, size_t len, uint8_t func);
    bool    _readStatusFlags(uint8_t& flags);
    bool    _readArrived();
    int32_t _readPosReg(uint8_t func);                 // 原始 Emm 单位,失败返回 INT32_MIN
    bool    _readRealPosPulses(int32_t& pulses);       // 0x36 实时位置(脉冲)
    bool    _syncTargetFromDriver(int32_t& targetPulses); // 0x33 目标位置(脉冲)

    // ---- 命令 ----
    uint8_t _cmdMovePosition(uint8_t dir, uint16_t rpm, uint32_t pulses); // 0xFD 模式 0
    uint8_t _cmdStopMotor();       // FE 98 00
    uint8_t _cmdClearPosition();   // 0A 6D
    uint8_t _cmdClearProtect();    // 0E 52
    uint8_t _cmdEnable(bool en);   // F3 AB 01/00
    bool    _queryOnline();        // 0x1F 任意应答即在线

    // ---- 运动内部流程 ----
    void    _startMove(long targetPulses); // 同步 0x33 → 计算 delta → 发 0xFD
    void    _finishArrive();               // 到位:读 0x36 校验误差并更新位置
    void    _handleProtect();              // 堵转/保护:解除并重发,无重试次数则停
    uint32_t _estMoveDurationMs(uint32_t pulses, uint16_t rpm) const;
    uint16_t _speedToRpm() const;
};

#endif
