#ifndef FILTER_H
#define FILTER_H

#include "config.h"

// 死区 + 滞回 EMA 滤波
// 专为"稳态平坦 + 缺陷尖峰"信号设计：
//   delta < deadzone   → 输出锁死（OLED 零跳动）
//   delta > spikeThr   → 进入直通模式（完整保留缺陷峰）
//   中间地带            → EMA 平滑跟随
// 滞回：尖峰内部 delta < hystLow 才退出，防止边界抖动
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
