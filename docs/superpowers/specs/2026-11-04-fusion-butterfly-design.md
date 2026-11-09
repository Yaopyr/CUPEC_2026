# 融合分析页「蝶形图」设计

日期：2026-11-04（v2 修订：2026-11-09）
状态：v1 已实现并合并入 `feature/fusion-butterfly`；v2 替换算法，待批准
范围：新增一个视图 Tab，不改动现有检测算法与其他 Tab。

## 1. 意图

在「融合分析」页新增第 4 个 Tab「蝶形图」，把同一份融合结果按**扫描轨迹**画成
`(BX_corr − BX0, BZ_corr − BZ0)` 曲线：探头扫过裂纹时该轨迹会绕成环（蝶形环）。

> **v2 修订**：v1 的「全部扫描行叠加 + 全图中位数基准」被替换为参考脚本
> `plot_butterfly_no_noise.m` 的算法：自动选一条中心线、按 |B| 起伏峰分段、
> 每段用段首局部基准、每段一张子图、按 |B| 着色并标起终点。
> 蓝色虚线阈值圆保留为**可选叠加，默认关闭**。

用户已确认：圆半径沿用现有灵敏度 k，从噪声自适应，不提供手动 Gs 输入。

## 2. 目标（v1，已被 §10 取代）

- 新增 Tab「蝶形图」，与「融合总览 / 通道对比 / 融合后 3D 模型」并列。
- 横轴 `BX_corr − BX0`、纵轴 `BZ_corr − BZ0`，单位 Gs，**等比例锁定**（圆看起来是圆）。
- 每条扫描轨迹一条彩色曲线，按固定坐标（Y 或 X）着色并配色标。
- 蓝色虚线阈值圆，圆心为原点，半径 `R = k × 1.4826 × max(MAD_BX, MAD_BZ)`。
- 与热点表联动：选中热点的轨迹行加粗高亮。
- 信息条显示 `BX0`、`BZ0`、`R`、`k`、出圈点数与口径提示。

## 3. 非目标

- 不做闭环自动识别、不从环的形态反演裂纹长度/深度（无标定支撑，只做定性展示）。
- 不改现有阈值、热点检测、去背景算法与任何既有 Tab 的布局/行为。
- 不引入新依赖（只用 pyqtgraph 与 numpy）。
- 不做逐点悬停读数（第一版只显示曲线与统计量）。

## 4. 口径与约束（v1，已被 §10 取代）

| 项 | 口径 |
|---|---|
| 数据 | `FusionResult.features.bx_corr / bz_corr`（已按当前参数去背景）；不改原始数据 |
| 直流偏置 | `BX0 = median(有限 bx_corr)`，`BZ0 = median(有限 bz_corr)`；全 NaN 时取 0 |
| 噪声尺度 | 复用 `Features.noise_bx / noise_bz`（即 1.4826×MAD），与阈值同源 |
| 圆半径 | `R = k × max(noise_bx, noise_bz)`，`k = params.threshold_k`；取较大者保证是圆且偏保守 |
| 圆的意义 | 出圈 ≠ 缺陷判定：单点出圈可能来自噪声尖峰/边缘效应；"成环"才是可视化特征 |
| 轨迹分组 | 沿 X：每行（固定 Y）一条；沿 Y：每列（固定 X）一条；**行与行之间不连线** |
| BX 轴向 | BX 敏感轴沿平台 X 轴：沿 X 扫才是经典蝶形；沿 Y 扫时环可能不闭合，信息条必须写明 |
| 局限 | 环的形态/大小与裂纹长度、深度、走向、提离、磁化强度都相关，只能定性；定量需标定 |

## 5. 方案

已比较三种放置方式，用户选择 **A：新增第 4 个 Tab**。

- A（选中）：独立 Tab，画布高度充足，不影响现有三 Tab 布局。
- B（否决）：并入「通道对比」，该 Tab 已有三幅图，再加会压缩到看不清。
- C（否决）：独立弹窗，无法跟随表格选中联动。

## 6. 实现

### 6.1 模型层 `host_app/app/models/fusion_butterfly.py`（纯 numpy）

```python
@dataclass
class ButterflyCurve:
    coord_mm: float        # 该曲线的固定坐标：沿 X 时为 Y，沿 Y 时为 X
    axis_mm: np.ndarray    # 曲线自身横坐标（沿 X 时为 X），用于说明与后续扩展
    bx: np.ndarray         # BX_corr - BX0
    bz: np.ndarray         # BZ_corr - BZ0
    has_hotspot: bool

@dataclass
class ButterflyData:
    curves: list[ButterflyCurve]
    bx0: float; bz0: float
    radius: float; k: float
    noise_bx: float; noise_bz: float
    along_x: bool
    n_total: int; n_drawn: int
    n_outside: int         # 全图（非仅抽稀后）出圈点数
    note: str

def build_butterfly(result, along_x=True,
                    max_curves=60, max_points=400) -> ButterflyData
```

规则：

- 逐行（或逐列）取 `bx_corr / bz_corr`，整体减 `BX0 / BZ0`；NaN 保留，绘图用 `connect="finite"`。
- 点数抽稀：`stride = ceil(n / max_points)`，始终保留首尾点。
- 曲线抽稀：曲线数超过 `max_curves` 时按步长取，但**含热点单元的行/列一律保留**（`Hotspot.cells` 的索引）。
- `n_outside` 用全图有效点统计（`hypot(bx-bx0, bz-bz0) > R`），与抽稀无关。
- `noise` 为 0（MAD≈0）时 `R=0`，`note` 说明"噪声尺度为 0，阈值圆不可用"。
- 无同时有效的 `(BX, BZ)` 格点（例如 CSV 缺 BX）时返回空 `curves` 且不抛异常；单点/单行网格只要存在同时有效的格点就照常画 1 条曲线。

### 6.2 视图层 `host_app/app/panels/fusion_butterfly.py`

`FusionButterflyView(QWidget)`：

- 工具栏：`轨迹方向`（沿 X / 沿 Y）、`更新`（可选，方向切换即重绘）。
- 主图：`pg.PlotWidget`，白底、网格、`setAspectLocked(True)`，
  轴标签 `BX − BX0 (Gs)` / `BZ − BZ0 (Gs)`；`setXRange/setYRange` 按数据最大绝对值对称。
- 曲线：每条一个 `PlotCurveItem`，颜色由固定坐标经 `viridis` 映射；选中热点行用红色加粗置顶。
- 阈值圆：181 点闭合折线，蓝色虚线（`Qt.PenStyle.DashLine`），不填充。
- 色标：`GraphicsLayoutWidget + ColorBarItem`，标题 `Y (mm)` / `X (mm)`。
- 信息条：`BX0/BZ0/R/k`、`出圈点 n（全图）`、`显示 n_drawn/n_total 条`、`note`。
- 接口：`set_result(result)`、`set_selected(hotspot_id)`、`refresh()`；异常一律内部捕获并显示提示，不抛给调用方。
- 无 GL 依赖，离屏环境可正常创建与测试。

### 6.3 融合页接线 `host_app/app/panels/fusion_panel.py`

- `_create_tabs` 增加第 4 个 Tab，实例化 `FusionButterflyView`。
- `_apply_result` 中 `set_result` 与 `set_selected` 各自 `try/except`（与 3D 视图同样隔离）。
- `_on_table_selected` 同步 `set_selected`。

## 7. 测试（v1，已被 §10 取代）

- `tests/test_fusion_butterfly.py`（纯 numpy）：
  B0 扣减正确；`R` 公式与 k 一致；非方形网格（160×61）沿 X/沿 Y 的轴不错位；
  含热点行在抽稀后仍保留；点数不超过 `max_points`；全 NaN 通道不崩；出圈点数与手算一致。
- `tests/test_fusion_panel_integration.py` 增补：4 个 Tab 存在；分析后蝶形视图拿到同一 `FusionResult`；表格换选后高亮行变化。
- `tests/test_fusion_butterfly_panel.py`：离屏创建视图、set_result 后曲线数/圆半径/色标标题正确、方向切换重算。

## 8. 文档

- `docs/上位机使用指南.md` 8.4 增加「蝶形图」Tab 小节：轴含义、B0 来源、圆半径公式、
  出圈与成环的解释边界、扫描方向对环闭合的影响、不能定量反演。
- README 功能列表补一句（可选）。

## 9. 风险（v1，已被 §10 取代）

| 风险 | 处理 |
|---|---|
| 200 行曲线重叠成糊 | 默认最多 60 条 + 半透明；热点行必留并加粗 |
| 去背景后 B0≈0，用户以为没生效 | 信息条显示实际 B0 数值 |
| 圆半径过小/为 0 | `noise=0` 时提示不可用，不画误导性的圆 |
| 沿 Y 扫环不闭合被当成"漏检" | 信息条固定写明扫描方向与 BX 轴向的关系 |
| 4 万点重绘卡顿 | 点数与曲线双重抽稀；方向切换才重算 |

## 10. v2 算法（替换 §6.1 / §6.2，参考 `plot_butterfly_no_noise.m`）

### 10.1 目标变化

v1 的"全部扫描行叠加 + 全图中位数基准 + 按 Y 着色 + 单画布"整体替换为：

- **单条中心线**：自动挑一行，或工具栏手动指定 `Y_mm`。
- **按峰分段**：在 |B| 起伏上找峰，相邻峰中点处切段，每段一个缺陷。
- **每段局部基准**：基准 = 该段起始 `baseline_length_mm` 内 `bx/bz` 的均值，曲线画相对值。
- **每段一张子图**：最多 3 列平铺，等比例、统一 ±commonLimit 范围。
- **按 |B| 着色**：`jet` 色标，`|B| = hypot(relativeBx, relativeBz)`，色标 0..max。
- **起点/终点标记**：白底圆/方 + "起点""终点"文字。
- **阈值圆**：可选叠加（工具栏勾选框，默认关），半径与 v1 相同。

### 10.2 参数默认值（写死，不铺到界面）

| 参数 | 默认 | 含义 |
|---|---|---|
| `smoothing_length_mm` | 2.0 | |B| 滑动平均窗（奇数采样点，至少 3） |
| `baseline_window_mm` | 25.0 | 局部基准滑动平均窗 |
| `min_peak_distance_mm` | 20.0 | 峰间最小距离 |
| `min_peak_height_sigma` | 2.5 | 峰高下限（稳健 z） |
| `min_peak_prominence_sigma` | 1.5 | 峰突出度下限（稳健 z） |
| `max_segment_count` | 6 | 最多分段数 |
| `baseline_length_mm` | 6.0 | 每段段首基准长度 |

### 10.3 自动选线

对每一行：

1. `mag = hypot(bx, bz)`；`smoothed = movmean(mag, smooth_win, omitnan)`；
   `baseline = movmean(smoothed, baseline_win, omitnan)`；`fluct = smoothed − baseline`。
2. `sigma = 1.4826 × MAD(fluct)`（下限 eps）；`score = |fluct − median(fluct)| / sigma`。
3. 找峰：`score` 上最小间距 `min_peak_distance`、高度 ≥2.5、突出度 ≥1.5、按高度取前 6。
4. 该行有效条件：至少 1 个峰，且 `score ≤ 1.0` 的基准段采样点数 ≥ `max(10, 10% N)`。
5. 在有效行中取"基准段 `hypot(MAD_bx, MAD_bz)` 最小"的一行。

若没有任何行满足 → 视图显示"未找到同时含显著峰与稳定基准段的扫描线"，不画图、不抛异常。

### 10.4 分段与局部基准

- 峰按 X 升序；第 i 段 = `[前一峰与当前峰中点, 当前峰与下一峰中点]`，首段起点为 `x.min`，末段终点为 `x.max`。
- 段首基准：`[start, min(start + 6mm, end))`，取该区间 `bx/bz` 均值作为 `originBx/originBz`；区间不足 2 点则报错给视图（显示提示）。
- `relativeBx = bx − originBx`，`relativeBz = bz − originBz`。
- `commonLimit = 1.1 × max(|relativeBx|, |relativeBz|)`（全段统一）。
- `colorUpper = max hypot(relativeBx, relativeBz)`。

### 10.5 视图

- `pg.GraphicsLayoutWidget`，`rows = ceil(n/3)`、`cols = min(n,3)`；每格一个 `PlotItem`。
- 曲线：浅灰细线 + 按 `|B|` 着色的散点（pyqtgraph 无逐点渐变的曲线，用密散点近似）。
- 标题：`伤N：X = a-b mm（Y = y mm）` + 第二行 `(BX0,BZ0)=(x,y) Gs`；轴标签 `Bx0（Gs）`/`Bz0（Gs）`。
- 轴：`setAspectLocked(True)`，`setXRange/setYRange(-commonLimit, commonLimit)`。
- 色标：整个视图一个，`jet`，标题 `|B|（Gs）`，范围 `0..colorUpper`。
- 工具栏：`中心线`（自动 / 手动 `Y` 数值框）、`阈值圆` 勾选框（默认关）。
- 信息条：选中行 Y、分段数、每段峰位 X、口径提示（分段边界是相邻峰中点，不是缺陷边界；环只能定性参考）。
- 异常一律内部捕获并显示提示。

### 10.6 与热点表的关系

v2 不再按热点行高亮（每条曲线是独立缺陷段），热点表选中不再驱动蝶形图；保留 `set_selected` 接口但为空实现，避免融合页接线报错。

### 10.7 测试要点

- 峰检测：构造含 2 个高斯峰的 |B|，断言分出 2 段且边界在中点。
- 局部基准：段首 6mm 均值被减去，`relativeBx[0] ≈ 0`。
- 自动选线：两行中一行噪声更低时被选中；无峰时返回空并给提示。
- 统一范围与色标上限。
- 视图：n 段 → n 个子图；起终点标记存在；圆默认隐藏、勾选后出现。

