// 扫描控制器 — 双电机螺旋扫描核心
//
// 职责：
//   1. JSON 命令路由（scan / scan_home / home / move / move_to / rotate / rotate_to /
//    stop / config / speed / filter / release / lock / zero / origin）
//   2. 扫描状态机驱动（5 阶段：IDLE → HOMING → SCREW_MOVING → ROTATING → COMPLETE）
//   3. 环形输出缓冲区（解耦采集与发送，Serial 输出）
//
// 扫描模式（螺旋扫描，顺逆时针交替）：
//   丝杆前进指定步距 → 旋转电机转一圈 (360°)
//   奇圈 (step 0,2,4...): CW 顺时针 0→360°
//   偶圈 (step 1,3,5...): CCW 逆时针 360→0°
//   → 丝杆再前进 → 重复至平台限位自动停止
//
// 状态机流程：
//   PHASE_IDLE
//     → PHASE_HOMING      双电机物理归零（丝杆移到0mm，旋转台移到最近0°）
//     → PHASE_SCREW_MOVING 丝杆移动到下一个采样位置 → 到位后启动旋转
//     → PHASE_ROTATING     旋转电机转360°，按采样间隔发射数据
//     → 循环 SCREW_MOVING/ROTATING 直到完成
//     → PHASE_COMPLETE     扫描完成，发送 "SCAN,DONE"，释放电机
//
// 输出缓冲：
//   _emitData() → _pushOutput() 入队（采样线程，无阻塞）
//   main.cpp::loop() → hasOutputData()/popOutputData() 出队 → 双通道发送

#ifndef SCANNER_H
#define SCANNER_H

#include "config.h"
#include "stepper.h"

// 扫描状态机阶段
enum ScanPhase
{
    PHASE_IDLE,          // 空闲，等待命令
    PHASE_HOMING,        // 归零中：双电机动到物理零点（丝杆→0mm，旋转→最近0°）
    PHASE_SCREW_MOVING,  // 丝杆移动中：前进到下一个采样位置
    PHASE_ROTATING,      // 旋转采样中：旋转电机转360°，每N°发射数据
    PHASE_COMPLETE       // 扫描完成
};

// 滤波切换回调
typedef void (*FilterToggleCb)(bool enable);

// 滤波参数回调（上位机动态调整 deadzone / spikeThreshold / alpha）
typedef void (*FilterParamCb)(float deadzone, float spikeThreshold, float alpha);

class Scanner
{
public:
    Scanner();

    void begin(Stepper* screw, Stepper* rotary);
    void update();      // 每帧由主循环调用，驱动状态机 + 电机 step

    void processCommand(const String& cmd);
    bool isScanning() const;
    float getProgress() const;

    // 当前位置查询（mm / deg，用于 OLED 显示 + 空闲数据）
    float getCurrentScrewMm() const;
    float getCurrentRotaryDeg() const;

    // 主循环注入当前 3 通道磁场值供 _emitData 使用
    void setFieldValues(float b1, float b2, float b3);

    // 尖峰标志：由主循环每 FILTER_SAMPLE_INTERVAL_MS 注入
    // 直接赋值模式：当前采样周期内所有 _emitData() 看到相同标志，避免竞争丢失
    void setSpikeFlags(bool s1, bool s2, bool s3)
    { _s1Spike = s1; _s2Spike = s2; _s3Spike = s3; }

    void setFilterToggleCb(FilterToggleCb cb) { _filterToggleCb = cb; }
    void setFilterParamCb(FilterParamCb cb) { _filterParamCb = cb; }

    // 环形输出缓冲区接口（由 main.cpp::loop() 消费）
    bool hasOutputData() const;
    String popOutputData();

private:
    Stepper *_screw, *_rotary;
    ScanPhase _phase;

    // 扫描参数
    float _stepMm;             // 丝杆步距 (mm)
    float _rotarySpeedHz;      // 旋转电机频率 (Hz)
    float _maxTravelMm;        // 丝杆最大行程
    float _sampleIntervalDeg;  // 采样角度间隔 (°)

    // 扫描步数规划
    long _totalSteps;          // 总丝杆步数 (不含第0位置)
    long _currentStep;         // 当前丝杆步进序号（-1=归零后的第0位置）
    float _stepsPerSample;      // 旋转采样间隔（浮点步数，累积避免舍入误差）
    float _nextSampleStep;      // 下一个采样位置（浮点步数）
    long _rotaryStartPos;      // 本轮旋转起始位置

    // 点数统计
    long _totalPoints;         // 预计总采样点数（_cmdScan 预计算）
    long _emittedPoints;       // 已发射点数
    long _sampleIndexPerRev;   // 当前圈内采样序号（0-based，用于精确角度计算）
    long _samplesPerRev;       // 每圈采样点数上限 (360/采样间隔)，防止速度补偿超行程产生多余采样

    // 磁场值缓存（主循环注入）
    float _b1, _b2, _b3;

    // 尖峰标志（主循环注入）
    bool _s1Spike, _s2Spike, _s3Spike;

    // 环形输出缓冲区
    static const int _bufSize = OUTPUT_BUFFER_SIZE;
    String _outputBuffer[OUTPUT_BUFFER_SIZE];
    int _outputHead;
    int _outputTail;
    int _outputCount;
    int _overflowCount;        // 溢出丢弃条数

    FilterToggleCb _filterToggleCb = nullptr;
    FilterParamCb _filterParamCb = nullptr;
    bool _homePending = false;   // 非扫描归零中，等待双电机到位后设软件零点
    bool _rotationCW = true;     // 当前圈旋转方向（true=CW顺时针, false=CCW逆时针）
    bool _homed = false;         // 是否已完成手动归零校准（上电=未校准，不限位）

    // 反向间隙补偿
    bool _firstRevolution;       // 扫描首圈标记（首圈从归零位出发, 无需补偿）
    bool _lastManualCW;          // 手动旋转上次运动方向 (true=CW), 用于检测换向

    // 命令处理
    void _cmdScan(const String& cmd, bool homeFirst);
    void _cmdHome();
    void _cmdMove(const String& cmd);
    void _cmdMoveTo(const String& cmd);
    void _cmdRotate(const String& cmd);
    void _cmdRotateTo(const String& cmd);
    void _cmdStop();
    void _cmdConfig(const String& cmd);
    void _cmdSpeed(const String& cmd);
    void _cmdFilter(const String& cmd);
    void _cmdRelease();
    void _cmdLock();
    void _cmdZero();
    void _cmdOrigin();
    void _completeScan();

    // 数据发射
    void _emitData();

    // 环形缓冲
    void _pushOutput(const String& data);

    // 轻量级 JSON 解析
    static float _parseFloat(const String& json, const char* key, float defVal);
    static String _parseStr(const String& json, const char* key);

    // 坐标转换
    long _mmToSteps(float mm) const;
    float _stepsToMm(long steps) const;
    long _degToSteps(float deg) const;
    float _stepsToDeg(long steps) const;
};

#endif
