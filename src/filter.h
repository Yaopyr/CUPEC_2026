#ifndef FILTER_H
#define FILTER_H

#include "config.h"

// 死区 + 滞回 EMA 滤波
// 专为"稳态平坦 + 缺陷尖峰"信号设计：
//   delta < deadzone   → 输出锁死（OLED 零跳动）
//   窗口内累积变化 > spikeThr → 进入直通模式（完整保留缺陷峰）
//   中间地带            → EMA 平滑跟随
// 滞回：窗口内累积变化 < hystLow 才退出，防止边界抖动
// 窗口化判定：对比当前值与 N 毫秒前的值，适应慢速旋转场景
class Filter
{
public:
    Filter();

    void begin();
    float update(float raw);

    float getFilteredValue() const;
    void setEnabled(bool enabled);
    bool isEnabled() const;
    bool isInSpike() const { return _inSpike; }

    // 动态参数调整（运行时通过 JSON 命令修改）
    void setDeadzone(float gs);
    void setSpikeThreshold(float gs);
    void setAlpha(float alpha);

private:
    static const int RING_SIZE = FILTER_SPIKE_WINDOW_MS / FILTER_SAMPLE_INTERVAL_MS;  // 500 samples
    float _ringBuf[500];      // 环形缓冲区: 存储最近 N 个原始值
    int _ringIdx;             // 当前写入位置
    int _ringCount;           // 已填充的样本数 (满=500)
    float _prevOutput;        // 上一帧滤波输出（动态基准值）
    bool _inSpike;            // 滞回状态：当前是否在尖峰直通模式
    float _deadzone;          // 噪声门限 (Gs)
    float _spikeThreshold;    // 尖峰进入阈值 (Gs)
    float _hystLow;           // 滞回退出阈值 (Gs)
    float _alpha;             // EMA 平滑系数
    bool _enabled;
    bool _initialized;        // 首样本标记
};

#endif
