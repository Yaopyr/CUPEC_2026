// 扫描控制器 — 三轴自动扫描平台核心
//
// 职责：
//   1. JSON 命令路由（scan_point / scan_line / home / move / stop / config / wifi / defect）
//   2. 状态机驱动（11 扫描阶段 + 1 归零阶段，见下方流程说明）
//   3. 环形输出缓冲区（解耦采集与发送，Serial + Serial0 + WiFi 三通道同步；
//      Serial0 的 SCAN 行受 SERIAL0_SCAN_DATA 门控，日志/控制行不受影响）
//
// 扫描模式：
//   点扫描 (scan_point)：快速轴逐网格点移动，每点驻留 200ms 内累加有效读数，结束时取平均发射
//   线扫描 (scan_line)：快速轴连续移动，基于位置追赶采样（每经过一个网格点采集一次）
//   两种模式均为**单向采样**：每行快速轴只在前向 0→终点 时发射数据；行末返回 0
//   的整段不采样、不计数（避免回程反向间隙/齿隙把行数据污染成两份）。慢速轴始终
//   单调进给；整批结束后由上位机统一执行物理归零。
//   返回 0 时若 0 点落在快轴负止点(沿 X 扫且 x0≈0，或沿 Y 扫且 y0≈0)，用一次
//   越过零点的短堵转搜索收尾并重锚 0——普通 moveTo(0) 顶住止点后到位标志不来，会卡到超时。
//   扫描方向由命令参数 "dir" 选择："x"=沿X轴（默认），"y"=沿Y轴；
//   快速轴 = dir 指定的轴，慢速轴 = 另一轴（逐行/逐列步进）
//
// 状态机流程：
//   PHASE_IDLE
//     → PHASE_MOVE_XY  X/Y 移动到扫描原点
//     → PHASE_Z_APPROACH  Z 以对刀速度负向下降至接触样品(相电流判堵转)
//     → PHASE_Z_LIFT   Z 正向提离设定距离,扫描面定义为 Z=0
//     → PHASE_LINE_FAST  线扫描：快速轴 0→终点 连续移动，追赶采样（线扫）
//       或 PHASE_MOVE_FAST  点扫描：快速轴 0→终点 逐点移动（点扫）
//     → PHASE_DWELL    点扫：驻留 200ms 内累加采样，结束取平均（仅点扫）
//     → 行末：慢速轴前进一行 + PHASE_FAST_RETURN 快速轴回 0（全程不采样）
//     → PHASE_STEP_SLOW  等待慢速/返回轴到位
//     → PHASE_SETTLE   等待 150ms 机械稳定
//     → 下一行固定从 0 正向扫描 → 循环
//     → PHASE_COMPLETE 扫描完成，释放 X/Y（Z 保持使能锁定）；DONE 前可能先发 SCAN,OVERFLOW
//
// 归零流程（home 命令，物理寻端；与扫描共用同一状态机，并入枚举使 isScanning() 为真、
// 主循环才会持续驱动 update()）：
//   PHASE_HOME_ALL  X 负向 / Y 负向 / Z 正向 三轴同时堵转搜索 → 全部停稳后
//                   X/Y/Z 三轴堵转命中点均 setPosition(0) → 空闲
//                   （Y 负止点即软件 0，不再做 +130 标定与退回）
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
    PHASE_MOVE_FAST,   // 快速轴点动到下一个网格点（仅点扫，固定正向 0→total）
    PHASE_DWELL,       // 驻留 200ms 内累加采样、等机械稳定，到期取平均发射（仅点扫）
    PHASE_STEP_SLOW,   // 慢速轴前进一行
    PHASE_SETTLE,      // 慢速轴/返回走完后等待 150ms 机械振荡衰减，再启动下一行
    PHASE_FAST_RETURN, // 快速轴从 total 回 0（不采样、不计数；0 点压在快轴负止点时用短堵转搜索收尾）
    PHASE_LINE_FAST,   // 快速轴 0→total 连续移动 + 位置追赶采样（仅线扫）
    PHASE_COMPLETE,           // 扫描完成
    // 物理归零（堵转搜索）：三轴同时行动。并入同一枚举，使 isScanning() 为真 → 主循环持续驱动 update()
    PHASE_HOME_ALL            // X/Y/Z 三轴同时堵转搜索；全部停稳后三轴命中点均设为 0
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

    // 电机重新上线会重写该轴坐标零点(_postOnlineInit 把 _coordOffset 清零),
    // 绝对坐标映射失效。main.cpp 在 recheck() 成功后调用,强制扫描前重新归零。
    void invalidateHoming() { _homed = false; }

    // 环形输出缓冲区接口（由 main.cpp::loop() 消费）
    bool hasOutputData() const;
    String popOutputData();

private:
    Stepper *_x, *_y, *_z;
    ScanPhase _phase;

    // 扫描方向与模式标志
    bool _scanAlongY;        // 扫描轴选择：false=沿X轴（快轴X），true=沿Y轴（快轴Y）
    bool _pointScan;         // 点扫描进行中
    bool _lineScanActive;    // 线扫描进行中
    bool _fastReversed;      // 保留字段；单向采样下恒为 false
    bool _fastZeroAtStop;    // 快轴 0 点是否位于 X 负止点(归零压入点)。是则返回 0 时用
                             // 短堵转搜索收尾，避免普通 moveTo(0) 顶住止点后到位标志不来
    bool _terminalZeroPoint; // 保留字段（单向采样下不再使用）
    bool _terminalZeroFallback; // 返回搜索未命中且越过零点后,已发出退回 0 的修正移动
    bool _returnResolved;    // 本行返回段是否已执行过终端搜索/重锚（防止重复触发）
    bool _returnHitLogged;   // 本轮扫描首个返回搜索的命中/未命中明细已打印(避免逐行刷屏)

    // 角色访问器：快速轴=扫描轴，慢速轴=逐行步进轴
    Stepper* _fast() { return _scanAlongY ? _y : _x; }
    Stepper* _slow() { return _scanAlongY ? _x : _y; }
    float _fastSpm() const { return _scanAlongY ? _stepsPerMmY : _stepsPerMmX; }  // 快轴脉冲/mm

    // 平台参数
    float _platformX, _platformYMin, _platformYMax, _platformZ;
    float _resolution;
    float _speed;           // 扫描移动速度（mm/s）
    float _liftMm;          // 扫描起始 Z 对刀后的提离距离(mm,命令 "z" 参数)

    // 扫描步数规划（角色坐标：fast=扫描轴，slow=步进轴）
    long _totalFastSteps, _totalSlowSteps;  // 快/慢轴总扫描步数
    long _fastStepSize, _slowStepSize;      // 网格步长（steps）
    long _targetFastStep;                   // 点扫下一个网格目标（固定正向递增）
    long _targetSlowStep;                   // 当前慢速轴行位置（用于 _emitData 同行稳定坐标）
    long _currentLine;                      // 当前行号（0 起始）
    long _totalLines;                       // 总行数

    // 时序相关
    unsigned long _dwellStartMs;
    static const unsigned long DWELL_MS = 200;

    unsigned long _settleStartMs;
    static const unsigned long SETTLE_MS = 150;

    long _nextLineSample;    // 线扫下一个采样网格位置；单向采样下从 0 递增到 total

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
    // 归零(home)以堵转搜索定义物理零点:X∈[0,平台X]、Y∈[0,平台Y](负止点=0)、
    // Z∈[-平台Z,0](顶部止点=0,向下为负);扫描时 Z 对刀提离后把扫描面定义为 Z=0
    float _stepsPerMmX, _stepsPerMmY, _stepsPerMmZ;

    // 绝对坐标:软件坐标 0 对应的平台绝对脉冲坐标。
    // 归零成功清零;每次扫描到达原点时累加。内部行计数器仍以扫描原点为 0(相对),
    // 只有 SCAN 输出/手动移动限位/getCurrent* 用这两个偏移换算成平台绝对坐标。
    long _absOffsetStepsX, _absOffsetStepsY;
    bool _homed;   // 自上次成功归零后,软件坐标仍对应平台绝对零点

    // 命令处理
    void _startPointScan(const String& cmd);
    void _startLineScan(const String& cmd);
    void _startScanCommon(const String& cmd, bool isLineScan);
    void _cmdHome(float speedMmps = MOTOR_HOME_SPEED_MMPS);
    bool _motorsOnline(const char* action);  // 三轴在线检查,失败经输出缓冲报 ERROR
    bool _isHoming() const;     // 归零阶段(PHASE_HOME_ALL)
    void _homeFail(char axis);  // 归零失败:停三轴 + ERROR + 回空闲
    void _cmdMove(const String& cmd);
    void _cmdStop();
    void _cmdConfig(const String& cmd);
    void _cmdDefect(const String& cmd);
    void _cmdWifi(const String& cmd);
    void _completeScan();

    // 行末返回：慢轴步进（调用方先 moveTo）后把快轴送回 0，全程不采样。
    // 0 点压在快轴负止点(X 或 Y)时用越过零点的短堵转搜索，避免 moveTo(0) 顶住后到位不来。
    void _startRowReturn();
    // 返回段终端搜索收尾:命中止点且离零点足够近 → 重锚 0;
    // 未命中且越过零点 → (可选)发退回 0 的移动,由 PHASE_STEP_SLOW 等它停稳;
    // 命中点离零点过远 → 判为途中卡阻,中止扫描(避免把错误位置当 0 点)
    void _resolveTerminalZero(bool allowFallbackMove);
    void _abortScan(const String& reason);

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
