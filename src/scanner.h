#ifndef SCANNER_H
#define SCANNER_H

#include "config.h"
#include "stepper.h"

enum ScanPhase
{
    PHASE_IDLE,
    PHASE_MOVE_Z,
    PHASE_MOVE_X,
    PHASE_DWELL,
    PHASE_STEP_Y,
    PHASE_SETTLE,
    PHASE_X_RETURN,   // X轴快速返回至零点（不采集数据）
    PHASE_LINE_X,
    PHASE_COMPLETE
};

class Scanner
{
public:
    Scanner();

    void begin(Stepper* xMotor, Stepper* yMotor, Stepper* zMotor);
    void update();

    void processCommand(const String& cmd);
    bool isScanning() const;
    float getProgress() const;

    void setPlatformSize(float x, float y, float z);
    void setResolution(float mm);
    void setSpeed(float freqHz);

    float getCurrentX() const;
    float getCurrentY() const;
    float getCurrentZ() const;
    void setFieldValue(float field);

    bool hasOutputData() const;
    String popOutputData();

private:
    Stepper *_x, *_y, *_z;
    ScanPhase _phase;

    float _platformX, _platformY, _platformZ;
    float _resolution;
    float _speed;
    float _returnSpeed;

    long _totalXSteps, _totalYSteps;
    long _xStepSize, _yStepSize;
    long _targetXStep;
    long _targetYStep;
    long _currentYLine;
    long _totalYLines;
    int _xDirection;
    bool _pointScan;
    bool _lineScanActive;
    bool _scanDecelEnabled;  // 扫描期间是否启用方向切换降速，decel命令控制

    unsigned long _dwellStartMs;
    static const unsigned long DWELL_MS = 200;

    unsigned long _settleStartMs;
    static const unsigned long SETTLE_MS = 150;

    long _nextLineSampleX;   // 线扫描中下一个要采样的网格位置（步数）

    float _lastFieldValue;

    // 环形输出缓冲区：解耦数据采集与发送，
    // _emitData() 将数据行推入缓冲区，main.loop() 从缓冲区取出
    // 通过 Serial + Serial0 + WiFi 三通道发送，消除串口阻塞对采样的影响
    static const int _bufSize = OUTPUT_BUFFER_SIZE;
    String _outputBuffer[OUTPUT_BUFFER_SIZE];
    int _outputHead;
    int _outputTail;
    int _outputCount;
    void _pushOutput(const String& data);

    long _homeOffsetX, _homeOffsetY, _homeOffsetZ;

    float _stepsPerMmX, _stepsPerMmY, _stepsPerMmZ;

    void _startPointScan(const String& cmd);
    void _startLineScan(const String& cmd);
    void _cmdHome();
    void _cmdMove(const String& cmd);
    void _cmdStop();
    void _cmdConfig(const String& cmd);
    void _cmdDecel(const String& cmd);
    void _completeScan();
    void _emitData(long xStepsOverride = -1);

    static float _parseFloat(const String& json, const char* key, float defVal);
    static String _parseStr(const String& json, const char* key);

    static long _mmToSteps(float mm, float spm);
    static float _stepsToMm(long steps, float spm);
};

#endif
