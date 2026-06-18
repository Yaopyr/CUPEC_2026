// 扫描控制器 — 双电机螺旋扫描核心
//
// 职责：
//   1. JSON 命令路由（scan / scan_home / home / move / move_to / rotate / rotate_to /
//      stop / config / speed / wifi / filter）
//   2. 扫描状态机驱动（5 阶段：IDLE → HOMING → SCREW_MOVING → ROTATING → COMPLETE）
//   3. 环形输出缓冲区（解耦采集与发送，Serial + WiFi 双通道同步）
//
// 扫描模式（螺旋扫描）：
//   丝杆前进指定步距 → 旋转电机转一圈 (360°) → 每 10° 发射一行采样数据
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

// WiFi 重配置回调（由 main.cpp 注入，解耦 scanner ↔ wifi_server）
typedef void (*WifiReconfigureCb)(const char* ssid, const char* pass, uint16_t port);

// 滤波切换回调
typedef void (*FilterToggleCb)(bool enable);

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

    void setWifiReconfigureCb(WifiReconfigureCb cb) { _wifiReconfigureCb = cb; }
    void setFilterToggleCb(FilterToggleCb cb) { _filterToggleCb = cb; }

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
    long _stepsPerSample;      // 旋转采样间隔（步数）
    long _nextSampleStep;      // 下一个采样位置（旋转步数）
    long _rotaryStartPos;      // 本轮旋转起始位置

    // 点数统计
    long _totalPoints;         // 预计总采样点数（_cmdScan 预计算）
    long _emittedPoints;       // 已发射点数

    // 磁场值缓存（主循环注入）
    float _b1, _b2, _b3;

    // 环形输出缓冲区
    static const int _bufSize = OUTPUT_BUFFER_SIZE;
    String _outputBuffer[OUTPUT_BUFFER_SIZE];
    int _outputHead;
    int _outputTail;
    int _outputCount;
    int _overflowCount;        // 溢出丢弃条数

    WifiReconfigureCb _wifiReconfigureCb = nullptr;
    FilterToggleCb _filterToggleCb = nullptr;
    bool _homePending = false;   // 非扫描归零中，等待双电机到位后设软件零点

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
    void _cmdWifi(const String& cmd);
    void _cmdFilter(const String& cmd);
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
