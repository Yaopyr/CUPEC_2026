#ifndef STEPPER_H
#define STEPPER_H

#include "config.h"

class Stepper
{
public:
    Stepper(uint8_t enPin, uint8_t stepPin, uint8_t dirPin, uint8_t ledcChannel);

    void begin();
    void enable();
    void disable();
    bool isEnabled() const;

    void setDirection(bool forward);
    void invertDirection(bool inverted);
    void setSpeed(float freqHz);
    void setDecelEnabled(bool enabled);
    void stop();

    void moveTo(long targetSteps);
    void moveRelative(long steps);
    bool isMoving() const;
    void update();

    long getPosition() const;
    void setPosition(long pos);

private:
    // 方向切换缓冲状态机：避免直接反转产生机械顿挫
    // RAMP_DOWN → WAIT → RAMP_UP → 恢复巡航
    enum DirSwitchPhase
    {
        DIR_SWITCH_NONE,       // 正常运行（加速/巡航/减速）
        DIR_SWITCH_RAMP_DOWN,  // S-Curve 降速至最低频率
        DIR_SWITCH_WAIT,       // 停止 PWM，等待机械振荡衰减
        DIR_SWITCH_RAMP_UP     // S-Curve 加速至目标频率
    };

    uint8_t _enPin, _stepPin, _dirPin, _ledcChannel;
    bool _enabled;
    bool _moving;
    bool _ramping;
    bool _decelEnabled;            // 行程末端 S-Curve 降速及换向缓冲开关，默认关闭
    bool _dirInverted;             // 方向反转标志
    DirSwitchPhase _dirSwitchPhase;
    long _decelZoneSteps;
    long _currentPos;
    long _targetPos;
    long _direction;               // 1=正转 / -1=反转
    long _dirSwitchTarget;         // 换向后的目标位置（缓冲期间暂存）
    float _freqHz;                 // 目标巡航频率
    float _actualFreqHz;           // 当前实际输出频率（已校准 LEDC 取整误差）
    float _decelFromFreqHz;        // 换向降速的起始频率
    long _rampDurationMs;          // 动态加速斜坡时长(ms)，高速自动延长
    unsigned long _rampStartUs;    // 加速/降速的计时基准（micros）
    unsigned long _dirSwitchStartUs;
    unsigned long _lastLedcSetUs;   // 上次更新 LEDC 硬件频率的时间，10ms 节流避免脉冲毛刺
    unsigned long _lastUpdateUs;   // 上一次 update 的时间戳，用于时间积分步数追踪

    // S-Curve 平滑插值：t=0→0, t=1→1, 一阶导在两端为零，消除加速度突变
    static float _smoothstep(float t);
    // 将频率钳位到 [MOTOR_MIN_FREQ_HZ, MOTOR_MAX_FREQ_HZ]
    static float _clampFreq(float hz);
    // 计算 LEDC 实际输出频率（补偿 8-bit 分辨率取整误差）
    static float _ledcFreq(float requestedHz);

    void _startPWM();
    void _stopPWM();
    // 以实际频率 _actualFreqHz 更新 LEDC，并记录当前时间戳
    void _ledcSetFreq(float hz);
};

#endif
