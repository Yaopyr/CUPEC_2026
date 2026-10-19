// 扫描控制器 — 三轴自动扫描平台核心
//
// 职责：
//   1. JSON 命令路由（scan_point / scan_line / home / move / stop / config / wifi / defect）
//   2. 状态机驱动（12 扫描阶段 + 2 归零阶段，见下方流程说明）
//   3. 环形输出缓冲区（解耦采集与发送，Serial + Serial0 + WiFi 三通道同步）
//
// 扫描模式：
//   点扫描 (scan_point)：快速轴逐网格点移动，每点驻留 200ms 采集一次
//   线扫描 (scan_line)：快速轴连续移动，基于位置追赶采样（每经过一个网格点采集一次）
//   两种模式均采用快速轴回零单向扫描（每行从零点正向扫描，行间快速返回零不采集）
//   扫描方向由命令参数 "dir" 选择："x"=沿X轴（默认），"y"=沿Y轴；
//   快速轴 = dir 指定的轴，慢速轴 = 另一轴（逐行/逐列步进）
//
// 状态机流程：
//   PHASE_IDLE
//     → PHASE_MOVE_XY  X/Y 移动到扫描原点
//     → PHASE_Z_APPROACH  Z 以对刀速度负向下降至接触样品(相电流判堵转)
//     → PHASE_Z_LIFT   Z 正向提离设定距离,扫描面定义为 Z=0
//     → PHASE_LINE_FAST  线扫描：快速轴连续正向移动，追赶采样（线扫）
//       或 PHASE_MOVE_FAST  点扫描：快速轴逐点移动（点扫）
//     → PHASE_DWELL    点扫：驻留 200ms 后采样（仅点扫）
//     → PHASE_STEP_SLOW  慢速轴前进一行
//     → PHASE_SETTLE   等待 150ms 机械稳定
//     → PHASE_FAST_RETURN 快速轴以扫描速度跑回零点（堵转搜索，不采样；目标越过零点
//                          MOTOR_RETURN_MARGIN_MM——驱动器够不到才会持续顶住、相电流才涨得起来）：
//                          命中(顶住止点) → 把该处重锚为零点，消除逐行累积漂移；
//                          未命中(零点在自由空间) → 顶过后退回零点
//     → PHASE_FAST_RETURN_SETTLE 等待 150ms 机械稳定再反转 → 循环
//     → PHASE_COMPLETE 扫描完成，释放 X/Y（Z 保持使能锁定）；DONE 前可能先发 SCAN,OVERFLOW
//
// 归零流程（home 命令，物理寻端；与扫描共用同一状态机，并入枚举使 isScanning() 为真、
// 主循环才会持续驱动 update()）：
//   PHASE_HOME_ALL  X 负向 / Y 正向 / Z 正向 三轴同时堵转搜索 → 全部停稳后
//                   X/Z setPosition(0)、Y setPosition(+Y_HOME_OFFSET_MM)
//     → PHASE_HOME_Y_BACKOFF  Y 退回软件 0 → 空闲
// 搜索速度缺省 MOTOR_HOME_SPEED_MMPS，可被 home 命令的可选 "speed" 参数覆盖（三轴共用）
// ⚠ 三轴同时动作意味着 X/Y 水平移动开始时不保证 Z(探头)已抬到顶——归零前须确认
//   探针不会与样品/夹具水平干涉（原先"先升 Z 再水平移动"的防刮蹭顺序已不适用）。
//   探针被障碍卡住拖行时,堵转会被判成"命中"并把该处定义为零点(零点静默错位)
//
// 输出缓冲：
//   _emitData() → _pushOutput() 入队（采样线程，无阻塞）
//   main.cpp::loop() → hasOutputData()/popOutputData() 出队 → 三通道发送

#ifndef SCANNER_H
#define SCANNER_H

#include "config.h"
#include "stepper.h"

// 扫描状态机阶段
enum ScanPhase
{
    PHASE_IDLE,        // 空闲，等待命令
    PHASE_MOVE_XY,     // X/Y 移动到扫描原点 (x0, y0)
    PHASE_Z_APPROACH,  // Z 负向下降对刀：至相电流判堵转(探针接触样品)
    PHASE_Z_LIFT,      // Z 正向提离设定距离，扫描面定义为 Z=0
    PHASE_MOVE_FAST,   // 快速轴点动到下一个网格点（仅点扫）
    PHASE_DWELL,       // 驻留 200ms 等待机械+传感器稳定（仅点扫）
    PHASE_STEP_SLOW,   // 慢速轴前进一行
    PHASE_SETTLE,             // 慢速轴走完后等待 150ms 机械振荡衰减
    PHASE_FAST_RETURN,        // 快速轴跑回零点(不采样):目标越过零点的堵转搜索,命中重锚/未命中退回
    PHASE_FAST_RETURN_SETTLE, // 快速轴归零后等待 150ms 机械稳定再反转，避免未归零就正转
    PHASE_LINE_FAST,          // 快速轴连续正向移动 + 位置追赶采样（仅线扫）
    PHASE_COMPLETE,           // 扫描完成
    // 物理归零（堵转搜索）：三轴同时行动。并入同一枚举，使 isScanning() 为真 → 主循环持续驱动 update()
    PHASE_HOME_ALL,           // X/Y/Z 三轴同时堵转搜索；全部停稳后按命中情况设坐标
    PHASE_HOME_Y_BACKOFF      // Y 退回软件 0（即退回 Y_HOME_OFFSET_MM）
};

// WiFi 重配置回调（由 main.cpp 注入，解耦 scanner ↔ wifi_server）
typedef void (*WifiReconfigureCb)(const char* ssid, const char* pass, uint16_t port);

class Scanner
{
public:
    Scanner();

    void begin(Stepper* xMotor, Stepper* yMotor, Stepper* zMotor);
    void update();      // 每帧由主循环调用，驱动状态机 + 电机 step

    void processCommand(const String& cmd);
    bool isScanning() const;
    float getProgress() const;

    // 运行时配置（可通过命令动态修改）
    void setPlatformSize(float x, float yMin, float yMax, float z);
    void setResolution(float mm);
    void setSpeed(float mmPerSec);

    // 当前位置查询（mm，用于 OLED 显示）
    float getCurrentX() const;
    float getCurrentY() const;
    float getCurrentZ() const;

    // 成对注入:同一拍的两个通道值共用一个时间戳,保证 B/BX 锁步
    // (LINE_FAST 追赶跳点复用时不跨拍拼配)
    void setFieldValue(float fieldB, float fieldBx)
    {
        _lastFieldValue = fieldB;
        _lastFieldValueBx = fieldBx;
        _lastFieldUpdateMs = millis();
    }

    static const unsigned long FIELD_TIMEOUT_MS = 50;  // 字段超过50ms未更新视为过期

    void setWifiReconfigureCb(WifiReconfigureCb cb) { _wifiReconfigureCb = cb; }

    // 环形输出缓冲区接口（由 main.cpp::loop() 消费）
    bool hasOutputData() const;
    String popOutputData();

private:
    Stepper *_x, *_y, *_z;
    ScanPhase _phase;

    // 扫描方向与模式标志
    bool _scanAlongY;        // 扫描方向：false=沿X轴（快轴X），true=沿Y轴（快轴Y）
    bool _pointScan;         // 点扫描进行中
    bool _lineScanActive;    // 线扫描进行中

    // 角色访问器：快速轴=扫描轴，慢速轴=逐行步进轴
    Stepper* _fast() { return _scanAlongY ? _y : _x; }
    Stepper* _slow() { return _scanAlongY ? _x : _y; }
    float _fastSpm() const { return _scanAlongY ? _stepsPerMmY : _stepsPerMmX; }  // 快轴脉冲/mm

    // 平台参数
    float _platformX, _platformYMin, _platformYMax, _platformZ;
    float _resolution;
    float _speed;           // 扫描移动速度（mm/s），同时也是返回速度
    float _liftMm;          // 扫描起始 Z 对刀后的提离距离(mm,命令 "z" 参数)

    // 扫描步数规划（角色坐标：fast=扫描轴，slow=步进轴）
    long _totalFastSteps, _totalSlowSteps;  // 快/慢轴总扫描步数
    long _fastStepSize, _slowStepSize;      // 网格步长（steps）
    long _targetFastStep;                   // 当前目标快速轴网格位置（点扫）
    long _targetSlowStep;                   // 当前慢速轴行位置（用于 _emitData 同行稳定坐标）
    long _currentLine;                      // 当前行号（0 起始）
    long _totalLines;                       // 总行数

    // 时序相关
    unsigned long _dwellStartMs;
    static const unsigned long DWELL_MS = 200;

    unsigned long _settleStartMs;
    static const unsigned long SETTLE_MS = 150;

    bool _returnCorrected;   // 行间返回:未命中(零点在自由空间)后的修正退回已发出
    bool _returnHitLogged;   // 行间返回:本轮扫描首行的命中/未命中明细已打印(之后静默,避免逐行刷屏)

    long _nextLineSample;    // 线扫中下一个采样的网格快速轴位置（步数），纯软件计数器

    float _lastFieldValue;    // 主循环注入的最新磁场原始值(主通道 BZ)
    float _lastFieldValueBx;  // 同拍注入的新通道 BX 原始值
    unsigned long _lastFieldUpdateMs;  // 两值共同的最近更新时间戳

    // 点扫驻留期累积平均（充分利用 200ms 驻留时间）——两通道各自累加
    float _dwellFieldSum;           // 驻留期内 B 值累加
    int   _dwellSampleCount;        // 驻留期内 B 采样次数
    float _dwellFieldSumBx;         // 驻留期内 BX 值累加
    int   _dwellSampleCountBx;      // 驻留期内 BX 采样次数

    // 环形输出缓冲区
    // 采样时 _emitData() 推入 → 主循环 popOutputData() 取出 → 三通道发送
    // 缓冲区满时丢弃并计数，首次溢出 + 扫描结束时告警
    static const int _bufSize = OUTPUT_BUFFER_SIZE;
    String _outputBuffer[OUTPUT_BUFFER_SIZE];
    int _outputHead;
    int _outputTail;
    int _outputCount;
    int _overflowCount;         // 溢出丢弃条数（_completeScan 时报告并清零）
    void _pushOutput(const String& data);

    WifiReconfigureCb _wifiReconfigureCb = nullptr;

    // 扫描总点数缓存（_startScanCommon 预计算，getProgress 直接使用）
    long _totalPoints;

    // 坐标系统
    // 归零(home)以堵转搜索定义物理零点:X∈[0,平台X]、Y∈[Y下限,Y上限](正止点=+Y上限,归零后退回0)、
    // Z∈[-平台Z,0](顶部止点=0,向下为负);扫描时 Z 对刀提离后把扫描面定义为 Z=0
    float _stepsPerMmX, _stepsPerMmY, _stepsPerMmZ;

    // 命令处理
    void _startPointScan(const String& cmd);
    void _startLineScan(const String& cmd);
    void _startScanCommon(const String& cmd, bool isLineScan);
    void _cmdHome(float speedMmps = MOTOR_HOME_SPEED_MMPS);
    bool _isHoming() const;     // 归零阶段(PHASE_HOME_*)
    void _homeFail(char axis);  // 归零失败:停三轴 + ERROR + 回空闲
    void _cmdMove(const String& cmd);
    void _cmdStop();
    void _cmdConfig(const String& cmd);
    void _cmdDefect(const String& cmd);
    void _cmdWifi(const String& cmd);
    void _completeScan();

    // 数据发射
    // useGridPosition=true：线扫使用网格对齐位置（fastStepsOverride 有效）
    // useGridPosition=false（默认）：点扫使用快速轴电机当前位置并对齐到网格
    // fieldValue: 当前磁场原始值（线扫时由调用者传入最新值，避免多点共用同一值）
    void _emitData(bool useGridPosition, long fastStepsOverride, float fieldB, float fieldBx);

    // 轻量级 JSON 解析（避免依赖完整 JSON 库）
    static float _parseFloat(const String& json, const char* key, float defVal);
    static String _parseStr(const String& json, const char* key);

    // 坐标转换
    static long _mmToSteps(float mm, float spm);
    static float _stepsToMm(long steps, float spm);
};

#endif
