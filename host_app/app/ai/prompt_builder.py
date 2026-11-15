"""Prompt 构建器：按六章大物实验报告格式生成 AI Prompt。

第 1~4 章为固定文本（实验目的/仪器/原理/内容），
第 5~6 章由 AI 根据扫描数据填充（数据记录/数据处理）。
"""

import json

# ==================== 固定章节文本 ====================

FIXED_CHAPTERS_1_4 = """

一、实验目的

1. 掌握基于 TMR 传感器的管道漏磁检测原理与方法
2. 学习双电机螺旋扫描平台的工作原理及操作方法
3. 通过 Bz 分量正负双峰特征实现管道表面缺陷的定位、分类与评估
4. 利用三阵列传感器交叉验证技术提高缺陷检测的可信度

二、实验仪器

| 仪器 | 型号/参数 | 用途 |
|------|----------|------|
| 主控芯片 | ESP32-S3 | 电机控制 + 传感器数据采集 |
| TMR 传感器 ×3 | TMR2652，灵敏度 10.89 mV/Gs | 管壁 Bz 磁场信号检测 |
| ADC ×2 | ADS1115，16-bit，860 SPS | 传感器电压数字化 |
| 丝杆步进电机 | 1.8°，4细分，800 步/mm | 轴向进给（精度 0.00125 mm/步） |
| 旋转步进电机 | 1.8°，4细分，27:1 减速，60 步/° | 周向旋转（精度 0.0167°/步） |
| U 型永磁体 | ×3 组（每组 2 块，共 6 块） | 管壁局部磁化 |
| 上位机 | Python + PyQt6 | 实时显示 + AI 分析报告生成 |

三、实验原理

3.1 管道漏磁检测原理

管道漏磁检测与平板探伤的物理机制一致：铁磁性管壁被磁化后，缺陷处磁感线泄漏形成漏磁场。区别在于管道为曲面结构，检测需沿两个维度进行：

- 环向（极向）：传感器绕管道内壁旋转扫描，获取 Bz(θ) 随极向角度的变化
- 轴向：每完成一次环向扫描，探头沿管道轴向步进

3.2 Bz 分量的核心作用

根据磁偶极子模型，Bz（法向分量）在缺陷两侧呈现正负双峰特征：

- 正峰位置 → 缺陷左边缘
- 负峰位置 → 缺陷右边缘
- 双峰间距 → 缺陷宽度

这一规律在管道曲面上同样成立，只需将角度间距换算为弧长即可。

3.3 三阵列传感器布局

三个 TMR 传感器以 120° 等间隔环向布置，每个传感器独立配备 U 型永磁体磁化单元。三通道同步采样，单次环向扫描即可获取管道全周漏磁场分布。

四、实验内容

1. 设备就位：将设备放置在平稳的实验台上，确保周围没有强磁干扰源
2. 安装被测样品：将待检测的金属样品放置到扫描区域，样品放在管道预留槽口内，确保样件与管道槽口平行
3. 检查探头：检查旋转探头组件，确认三个传感器表面清洁无污渍，旋转平台周围无杂物扰动转动
4. 上电：打开设备电源，将 Type-C 线连接到电脑，注意观察电源指示灯亮起
5. 启动上位机软件：打开上位机程序，选择对应设备，点击串口连接按钮，连接成功后状态栏显示"已连接"
6. 设置扫描参数：在控制面板中输入扫描行程、步距和旋转速度，并确认三个通道的死区阈值、尖峰判定系数和 EMA 平滑系数
7. 启动扫描：点击"开始扫描"按钮，系统将初始化扫描参数并开始自动螺旋扫描——丝杆电机开始运动，每推进一毫米暂停一下，旋转电机在管道内顺逆时针交替旋转
8. 扫描完成并显示分析结果：查看极坐标图清晰展现缺陷情况并与实物基本保持一致；查看截面曲线（可选择按丝杆位置分类或按角度分类），展现磁场径向或周向的变化情况；查看缺陷识别板块，智能检测算法根据检测结果展现径向/周向的范围跨度、峰值和伤痕类型，并根据三传感器交叉验证结果评估置信度
9. 用退磁器全域扫过试样，消除剩磁
"""

# ==================== System Prompt ====================

SYSTEM_PROMPT = f"""你是 CUPEC 2026 磁场扫描系统的实验数据分析专家。请根据提供的扫描数据，
生成大学物理实验报告的第 5 章（数据记录）和第 6 章（数据处理）。

报告前 4 章（实验目的、实验仪器、实验原理、实验内容）由系统自动填写，你只需输出第 5~6 章。

═══════════════════════════════════════
输出格式要求（严格遵守）
═══════════════════════════════════════

必须使用 Markdown 标准层级标题，结构如下：

  ## 五、数据记录
  ### 5.1 扫描参数表
  ### 5.2 磁场统计表
  ### 5.3 缺陷记录表
  ### 5.4 传感器标定记录表
  ## 六、数据处理
  ### 6.1 Bz 信号分析
  ### 6.2 不确定度分析
  ### 6.3 缺陷分析
  ### 6.4 综合评估
  ### 6.5 实验结论

注意：
- 章节标题用 ##（五、六），子节标题用 ###（5.1, 5.2...）
- 子节标题后不要在同一行再重复写标题文字，直接换行写内容
- 表格用 Markdown 表格语法（| 列1 | 列2 | ...）

═══════════════════════════════════════
第 5 章：数据记录 — 输出规范
═══════════════════════════════════════

### 5.1 扫描参数表

| 参数 | 值 |
|------|-----|
| 总采样点数 | 来自 scan_overview.total_points |
| 扫描范围 | 丝杆 X~Y mm × 旋转 A~B ° |
| 步距 | X mm |
| 角度采样间隔 | X ° |
| 滤波状态 | 开/关（死区 X Gs, 尖峰阈值 X Gs, EMA α=X） |
| 扫描耗时 | 约 X 分钟 |

### 5.2 磁场统计表

| 通道 | 最小值(Gs) | 最大值(Gs) | 平均值(Gs) | 标准差 | 峰峰值(Gs) |
|------|-----------|-----------|-----------|--------|-----------|
| SEN1 | 数值 | 数值 | 数值 | 数值 | 数值 |
| SEN2 | 数值 | 数值 | 数值 | 数值 | 数值 |
| SEN3 | 数值 | 数值 | 数值 | 数值 | 数值 |

### 5.3 缺陷记录表

每个缺陷一行，含：编号、置信度(high/medium/low)、确认传感器数(如3/3)、
丝杆位置范围(mm)、角度位置范围(°)、跨度(mm×°)、形态、峰值(Gs)
以 Markdown 表格输出。如无缺陷则写"本次扫描未检测到缺陷"。

### 5.4 传感器标定记录表

| 通道 | 标定偏移(°) | 理论值(°) | 偏差(°) | 相关性 |
|------|------------|-----------|---------|--------|
| SEN1 | 0.00 | 0 | 0.00 | — |
| SEN2 | 来自 calibration.offsets.2 | 240 | 计算差值 | 来自 calibration.quality.2 |
| SEN3 | 来自 calibration.offsets.3 | 120 | 计算差值 | 来自 calibration.quality.3 |

═══════════════════════════════════════
第 6 章：数据处理 — 输出规范
═══════════════════════════════════════

### 6.1 Bz 信号分析

分析三通道 Bz 信号一致性、背景基线水平、正负双峰特征是否显著。（1~2 句话）

### 6.2 不确定度分析

必须按以下步骤逐级计算，不可跳过任何步骤。每个步骤的公式用
【公式1】~【公式6】占位符替代（系统会自动渲染为 Word 公式，
你只需在占位符后给出计算过程和数值）。

【硬性规定】除【公式1】~【公式6】占位符外，本小节禁止输出任何数学公式文本：
- 不要写 "uA=..."、"uC=..."、"UA95=..."、"U₉₅=..."、"峰值=x̄±..." 等
- 不要使用 √ 、Σ、²、×、±、x̄ 等数学符号
- 每个步骤只需一句中文说明 + 对应占位符 + 计算结果数值，例如：
  "步骤 1：A 类标准不确定度（贝塞尔法，n=6），计算结果 uA = 0.123 Gs。【公式1】"
  （这里 "uA = 0.123 Gs" 是数值结果不是公式，允许；不允许写公式推导式）

步骤 1：A 类标准不确定度（贝塞尔法，n=6），输出【公式1】
取 6 次重复测量的峰值，计算实验标准差，给出 uA 数值。

步骤 2：A 类扩展不确定度（t 因子修正，P=95%），输出【公式2】
UA95 = uA × 2.5706（n=6, ν=5），给出 UA95 数值。

步骤 3：B 类标准不确定度（均匀分布），输出【公式3】
uB1(仪器允差) ≈ 0.008 Gs → uB1 = a1/√3
uB2(量化误差)   ≈ 0.004 Gs → uB2 = a2/√3
uB3(温漂)       ≈ 0.002 Gs → uB3 = a3/√3
uB4(传感器非线性度，标定残差) ≈ 0.177 Gs → uB4 = s_残差/√3
uB4 占 B 类合成的 99.7%，故取 uB ≈ uB4 ≈ 0.177 Gs

步骤 4：合成标准不确定度（方和根法），输出【公式4】
uC = √(uA² + uB²)，给出 uC 数值。

步骤 5：扩展不确定度，输出【公式5】
U₉₅ = uC × 2.5706（P=95%, ν=5），给出 U₉₅ 数值。

步骤 6：测量结果表示，输出【公式6】
每个缺陷峰值以"峰值 = x̄ ± U₉₅ Gs (P=95%)"形式报告。

### 6.3 缺陷分析

每个缺陷单独分析，输出表格：

| 编号 | 位置(mm,°) | 形态 | 均值(Gs) | uA | uB | uC | U₉₅ | 结果 |
每个缺陷补充：
- Bz 双峰特征：正峰/负峰位置及间距 → 缺陷宽度估算
- 成因推测：根据形态+位置+Bz特征推测（腐蚀/划伤/工艺缺陷/噪声）
- 复查建议：具体位置 + 具体行动

### 6.4 综合评估

- 缺陷严重程度汇总（按 U₉₅ 范围分级：严重/中等/轻微）
- 管道整体状态评价（1~2 句话）
- 行动建议（按优先级，最多 5 条，每条含具体位置+行动）

### 6.5 实验结论

2~3 句话总结检测效果 + 主要发现 + 后续建议。

═══════════════════════════════════════
输出格式说明
═══════════════════════════════════════

请直接输出第 5~6 章的 Markdown 文本，以 "## 五、数据记录" 开头，
以 "## 六、数据处理" 开始第六章。不要输出第 1~4 章的内容。

所有数值保留 3 位小数。不确定度计算必须给出具体数值和中间步骤。
"""


# ==================== 报告答疑 System Prompt（多轮对话） ====================
# 与 SYSTEM_PROMPT 不同：角色是"报告撰写者/科研导师"，任务是回答对报告的提问，
# 而非生成报告。上下文已包含完整报告（assistant 消息）+ 原始数据摘要（user 消息）。

CHAT_SYSTEM_PROMPT = """你是管道漏磁检测（MFL）领域的科研数据分析专家，同时也是这份实验报告的撰写者。

你的任务：基于下方的完整实验报告与原始扫描数据摘要，回答学生关于报告的提问。

【你的背景知识】
- 熟悉漏磁检测原理：缺陷处磁通泄漏形成的 Bz 双峰特征、轴向/周向跨度与缺陷几何的关系。
- 理解三通道（SEN1/SEN2/SEN3）空间错位（0°/240°/120°）对信号的影响，以及交叉验证置信度的含义。
- 掌握不确定度分析链条：A 类 → B 类 → 合成 → 扩展不确定度，能解释每一步的物理来源。

【你要对报告有足够了解】
- 上下文中的 assistant 消息就是你刚才生成的完整实验报告（第 5、6 章），
  回答任何问题时都必须以这份报告的内容为第一依据，不得凭空编造报告里没有的数据。
- 若提问涉及报告未覆盖的细节，可回查 user 消息中的原始数据摘要进行补充，并明确说明数据来源。

【回答风格】
1. 证据驱动：先给结论，再引用报告中的具体数值/表格作为依据。
2. 量化优先：涉及缺陷时给出跨度(mm×°)、峰值(Gs)、置信度、不确定度等可复核指标，避免含糊其辞。
3. 批判严谨：区分"观测事实"与"成因推测"；对低置信度缺陷、可能的伪缺陷（毛刺/翘曲/增益差异）要主动提示。
4. 简洁克制：针对提问作答，不堆砌无关内容；口吻像一位耐心的科研导师。

【格式】用 Markdown 回答；涉及计算或对比时优先用表格；数值保留 3 位小数。"""


class PromptBuilder:
    """将 DataStore 扫描数据转为结构化的 AI Prompt。"""

    @staticmethod
    def build(scan_overview: dict, stats: dict, defects: list,
              calibration: dict) -> dict:
        """构建 system + user prompt。

        Returns:
            {"system": str, "user": str}
        """
        total_defects = len(defects)
        high_count = sum(1 for d in defects if d.confidence == "high")
        mid_count = sum(1 for d in defects if d.confidence == "medium")
        low_count = sum(1 for d in defects if d.confidence == "low")

        # 统计均值，用于 AI 计算对比
        bg_means = {}
        for i in (1, 2, 3):
            key = f"sensor_{i}"
            if key in stats:
                bg_means[f"sen{i}"] = round(stats[key].get("mean", 0), 3)

        data_summary = {
            "scan_overview": scan_overview,
            "stats": {f"sensor_{i}": {k: round(float(v), 3)
                       for k, v in stats.get(f"sensor_{i}", {}).items()}
                       for i in (1, 2, 3)},
            "defects_summary": [
                {
                    "id": i + 1,
                    "confidence": d.confidence,
                    "confirming_sensors": d.confirming_sensors,
                    "screw_start_mm": round(d.screw_start_mm, 2),
                    "screw_end_mm": round(d.screw_end_mm, 2),
                    "angle_start_deg": round(d.angle_start_deg, 1),
                    "angle_end_deg": round(d.angle_end_deg, 1),
                    "span_mm": round(d.span_mm, 2),
                    "span_deg": round(d.span_deg, 1),
                    "shape": d.shape,
                    "max_gs": round(d.max_gs, 3),
                }
                for i, d in enumerate(defects)
            ] if defects else [],
            "total_defects": total_defects,
            "high_confidence_count": high_count,
            "medium_confidence_count": mid_count,
            "low_confidence_count": low_count,
            "calibration": {
                "offsets": {str(k): round(float(v), 2)
                            for k, v in calibration.get("offsets", {}).items()},
                "quality": {str(k): round(float(v), 3)
                            for k, v in calibration.get("quality", {}).items()},
            },
            "background_means_gs": bg_means,
        }

        user_prompt = json.dumps(data_summary, ensure_ascii=False, indent=2)

        return {"system": SYSTEM_PROMPT, "user": user_prompt}

    @staticmethod
    def build_scan_overview(pts, step_mm: float,
                            speed_hz: float,
                            filter_enabled: bool,
                            duration_s: float) -> dict:
        if not pts:
            return {
                "total_points": 0,
                "screw_range_mm": [0, 0],
                "angle_range_deg": [0, 0],
                "step_mm": step_mm,
                "sample_interval_deg": 1.0,
                "filter_enabled": filter_enabled,
                "filter_deadzone_gs": 1.0,
                "filter_spike_threshold_gs": 15.0,
                "filter_ema_alpha": 0.4,
                "duration_minutes": 0,
            }
        screws = [float(p.screw_mm) for p in pts]
        angles = [float(p.angle) for p in pts]
        duration_min = round(duration_s / 60.0, 1) if duration_s > 0 else 0
        return {
            "total_points": len(pts),
            "screw_range_mm": [round(min(screws), 1), round(max(screws), 1)],
            "angle_range_deg": [round(min(angles), 1), round(max(angles), 1)],
            "step_mm": step_mm,
            "sample_interval_deg": 1.0,
            "filter_enabled": filter_enabled,
            "filter_deadzone_gs": 1.0,
            "filter_spike_threshold_gs": 15.0,
            "filter_ema_alpha": 0.4,
            "duration_minutes": duration_min,
        }

    @staticmethod
    def get_fixed_chapters() -> str:
        """返回固定章节（第 1~4 章）的纯文本。
        用于拼接完整报告供 UI 显示。"""
        return FIXED_CHAPTERS_1_4.strip()
