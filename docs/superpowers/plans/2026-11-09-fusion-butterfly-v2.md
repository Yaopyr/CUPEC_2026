# 蝶形图 v2（对齐 plot_butterfly_no_noise.m）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用参考脚本的单行分段算法替换现有蝶形图：自动选中心线、按 |B| 起伏峰分段、每段局部基准、每段一张子图、按 |B| 着色并标起终点；阈值圆改为可选、默认关。

**Architecture:** 重写 `models/fusion_butterfly.py`（选线 + 峰检测 + 分段 + 统计）与 `panels/fusion_butterfly.py`（多子图 + 色标 + 工具栏）。融合页接线与 Tab 位置不变；`set_selected` 保留为空实现。

**Tech Stack:** Python 3.10+、numpy、pyqtgraph、PyQt6、pytest（offscreen）。

**Spec:** `docs/superpowers/specs/2026-11-04-fusion-butterfly-design.md` §10（v2 修订）

## Global Constraints

- 不改检测算法、阈值定义、去背景流程与现有三个 Tab。
- 不引入新依赖；不依赖 matplotlib（jet 色标手写）。
- 参数默认值写死：平滑 2mm、基准窗 25mm、峰间距 20mm、峰高 2.5σ、突出度 1.5σ、最多 6 段、段首基准 6mm。
- 模型层不抛异常：无可用中心线 / 无峰 / 某段基准不足时返回空 `segments` + `note` 说明原因。
- 视图异常内部捕获，显示提示，绝不外抛。
- 阈值圆半径沿用 `R = k × max(noise_bx, noise_bz)`（`features` 全图噪声），默认不显示。
- 文档口径：分段边界是相邻峰中点、不是缺陷边界；环只能定性参考，不得宣称可反演裂纹尺寸。

## Review Focus

- **只有 BZ / 全 NaN 通道**：应给出"无有效数据"提示，而不是空图或异常。
- **扫描线不足 3 点 / 全部 NaN**：不得 IndexError 或除零。
- **无显著峰**：返回空 segments + note，界面显示提示，不画空子图。
- **某段基准不足 2 点**（扫描很短）：返回空 + note，不抛异常。
- **阈值圆默认关闭**：勾选后才出现，且半径与 v1 一致。

---

### Task 1: 模型 v2（选线 + 峰检测 + 分段）

**Files:**
- Modify（整体重写）: `host_app/app/models/fusion_butterfly.py`
- Test（整体重写）: `host_app/tests/test_fusion_butterfly.py`

**Interfaces（Task 2 依赖，必须逐字实现）:**

```python
DEFAULT_SMOOTHING_MM = 2.0
DEFAULT_BASELINE_WINDOW_MM = 25.0
DEFAULT_MIN_PEAK_DISTANCE_MM = 20.0
DEFAULT_MIN_PEAK_HEIGHT_SIGMA = 2.5
DEFAULT_MIN_PEAK_PROMINENCE_SIGMA = 1.5
DEFAULT_MAX_SEGMENTS = 6
DEFAULT_BASELINE_LENGTH_MM = 6.0

@dataclass
class ButterflySegment:
    index: int                 # 1-based
    start_mm: float
    end_mm: float
    x_mm: np.ndarray
    rel_bx: np.ndarray
    rel_bz: np.ndarray
    magnitude: np.ndarray      # hypot(rel_bx, rel_bz)
    origin_bx: float
    origin_bz: float
    peak_x_mm: float
    label: str                 # "伤1：X = 0.0-40.0 mm"

@dataclass
class ButterflyData:
    segments: list[ButterflySegment]
    wave_y_mm: float
    wave_row: int              # -1 表示没有选中任何行
    auto_selected: bool
    common_limit: float
    color_upper: float
    radius: float
    k: float
    note: str

def build_butterfly(result, y_mm: float | None = None,
                    smoothing_mm=DEFAULT_SMOOTHING_MM,
                    baseline_window_mm=DEFAULT_BASELINE_WINDOW_MM,
                    min_peak_distance_mm=DEFAULT_MIN_PEAK_DISTANCE_MM,
                    min_peak_height_sigma=DEFAULT_MIN_PEAK_HEIGHT_SIGMA,
                    min_peak_prominence_sigma=DEFAULT_MIN_PEAK_PROMINENCE_SIGMA,
                    max_segments=DEFAULT_MAX_SEGMENTS,
                    baseline_length_mm=DEFAULT_BASELINE_LENGTH_MM) -> ButterflyData
```

- [ ] **Step 1: 写失败测试**

重写 `host_app/tests/test_fusion_butterfly.py`，至少覆盖：

```python
def test_two_peaks_split_at_midpoints():
    # 80mm 扫描、1mm 间隔；两个高斯峰在 x=20 与 x=60；基准为 0
    # 断言：2 段；第 1 段 end≈40，第 2 段 start≈40；peak_x≈20/60

def test_local_baseline_is_first_six_mm_mean():
    # 每段 rel_bx 的前 6 点均值 ≈ 0（origin 即该区间均值）

def test_auto_selects_lowest_baseline_noise_row():
    # 两行都有峰；第 1 行叠加 std=2 的噪声，第 2 行干净 → wave_row == 1

def test_manual_y_overrides_auto():
    # y_mm=10 → wave_row == 10, auto_selected is False

def test_no_peaks_returns_empty_with_note():
    # 全零场 → segments == []，note 含"峰"

def test_missing_bx_returns_empty_with_note():
    # bx 全 NaN → segments == []，note 含"无有效"

def test_short_scan_does_not_raise():
    # 3 点扫描 → 返回 ButterflyData，不抛异常

def test_common_limit_and_color_upper():
    # common_limit == 1.1 * max(|rel_bx|,|rel_bz|)，color_upper == max(magnitude)

def test_radius_uses_larger_noise_scale():
    # noise_bx=0.5, noise_bz=1.25, k=3.5 → radius == 3.5*1.25
```

测试用 `SimpleNamespace` 桩（`grid.x/y`、`features.bx_corr/bz_corr/noise_bx/noise_bz`、`params.threshold_k`、`hotspots`），与 v1 测试同构。

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest host_app/tests/test_fusion_butterfly.py -q`
Expected: FAIL（`ImportError: cannot import name 'ButterflySegment'` 等）

- [ ] **Step 3: 实现模型**

关键算法（照此实现）：

1. **奇数窗**：`n = max(3, round(length_mm / spacing))`，偶数则 +1；`spacing = median(diff(x))`。
2. **NaN 感知滑动平均**：用 `cumsum` 与有效计数实现（`nan` 不计入），窗口居中。
3. **每行打分**：`mag=hypot(bx,bz)`；`smooth=movmean(mag, smooth_win)`；`base=movmean(smooth, baseline_win)`；`fluct=smooth-base`；`sigma=1.4826*MAD(fluct)`（下限 1e-12）；`score=|fluct-median(fluct)|/sigma`。
4. **找峰** `_find_peaks(score, min_dist, min_height, min_prom, max_count)`：
   - 候选：内部局部极大（`s[i] >= s[i-1] and s[i] > s[i+1]`），且 `s[i] >= min_height`；
   - 突出度：向左/右各走到"更高点或端点"，取两侧最低值中较大者，`prom = s[i] - max(left_min, right_min)`，`prom >= min_prom`；
   - 最小间距：候选按高度降序贪心接受，与已接受峰索引距离 `< min_dist` 的丢弃；最后按索引升序返回。
5. **自动选线**：逐行跑 3-4；要求至少 1 峰且 `score <= 1.0` 的点数 `>= max(10, round(0.10*N))`；在该行 `score<=1.0` 掩码上算 `noise=hypot(MAD(bx), MAD(bz))`，取 noise 最小者。全不满足 → `segments=[]`，`wave_row=-1`，note 说明。
6. **分段**：峰按 X 升序；第 i 段起点 = 前一峰与当前峰中点（首段 `x.min`），终点 = 当前峰与下一峰中点（末段 `x.max`）。
7. **局部基准**：`[start, min(start+6mm, end))` 内 `bx/bz` 均值；点数 <2 → `segments=[]` + note（含段号）。
8. **统一范围**：`common_limit = 1.1 * max(|rel_bx|, |rel_bz|)`（全段、有限值；无有效值用 1.0）；`color_upper = max(magnitude)`（无有效值用 1.0）。
9. `radius = max(0, k*max(noise_bx, noise_bz))`；`note` 写：所选 Y、自动/手动、分段规则（相邻峰中点）、环只能定性参考、沿 Y 扫环可能不闭合。

- [ ] **Step 4: 运行确认通过**

Run: `python -m pytest host_app/tests/test_fusion_butterfly.py -q`
Expected: 全 PASS

- [ ] **Step 5: 提交**

```bash
git add host_app/app/models/fusion_butterfly.py host_app/tests/test_fusion_butterfly.py
git commit -m "feat: replace butterfly model with centerline segmentation algorithm"
```

---

### Task 2: 视图 v2 + 集成测试 + 文档

**Files:**
- Modify（整体重写）: `host_app/app/panels/fusion_butterfly.py`
- Modify: `host_app/tests/test_fusion_butterfly_panel.py`
- Modify: `host_app/tests/test_fusion_panel_integration.py`
- Modify: `docs/上位机使用指南.md`（8.6 节整体改写）

**Interfaces:**
- Consumes: Task 1 的 `build_butterfly` / `ButterflyData` / `ButterflySegment`。
- Produces: `FusionButterflyView`，保持 `set_result(result)`、`set_selected(hotspot_id)`（空实现）、`refresh()`、`data` 属性不变，供现有 `fusion_panel.py` 接线继续使用。

- [ ] **Step 1: 写失败测试**

重写 `host_app/tests/test_fusion_butterfly_panel.py`：

```python
def test_one_subplot_per_segment(view)      # 2 段 → 2 个 PlotItem
def test_axis_labels_and_aspect(view)       # "Bx0（Gs）"/"Bz0（Gs）"，aspectLocked
def test_start_end_markers_exist(view)      # 每段 1 圆 + 1 方 + 2 个文字
def test_circle_hidden_by_default(view)     # 勾选框未选中，圆不可见
def test_circle_toggle_shows_radius(view)   # 勾选后圆可见，半径 == data.radius
def test_manual_y_switches_row(view)        # 手动模式 + y=10 → data.wave_row == 10
def test_no_segments_shows_note(view)       # 无峰桩 → 无子图，信息条含 note
def test_set_selected_is_noop(view)         # 调用不抛、不改变 data
```

更新 `host_app/tests/test_fusion_panel_integration.py`：

```python
# 改：test_butterfly_receives_result 断言 data is not None 且 wave_y_mm 来自 grid.y
# 删：test_table_selection_syncs_butterfly（v2 不再联动）
# 留：test_four_tabs_include_butterfly / 两个异常隔离测试
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest host_app/tests/test_fusion_butterfly_panel.py host_app/tests/test_fusion_panel_integration.py -q`
Expected: FAIL

- [ ] **Step 3: 实现视图**

- 工具栏：`中心线` ComboBox（`自动`/`手动`）、`Y` DoubleSpinBox（仅手动可用，范围取 grid.y）、`阈值圆` CheckBox（默认未选中）。
- 主区：`pg.GraphicsLayoutWidget`，`cols=min(n,3)`、`rows=ceil(n/3)`；每段一个 `addPlot(row, col)`。
- 每段：浅灰 `PlotCurveItem`（`connect="finite"`）+ `ScatterPlotItem`（`size=5`，逐点 `brush` 由 `|B|/colorUpper` 经手写 jet 色标取色）。
- jet 色标手写（不依赖 matplotlib）：
  `pg.ColorMap([0,.125,.375,.625,.875,1], [[0,0,131],[0,60,170],[5,255,255],[255,255,0],[250,0,0],[128,0,0]])`。
- 起终点：`ScatterPlotItem(symbol='o'/'s', size=9, brush='w', pen='k')` + `TextItem("起点"/"终点")`。
- 标题两行：`伤N：X = a-b mm（Y = y mm）<br>(BX0,BZ0)=(x,y) Gs`；轴标签 `Bx0（Gs）`/`Bz0（Gs）`；`setAspectLocked(True)`；`setXRange/setYRange(-common_limit, common_limit)`。
- 色标：`pg.ColorBarItem(values=(0,color_upper), colorMap=jet, label="|B|（Gs）")` 放在最后一列，配 dummy ImageItem。
- 阈值圆：每段一个 181 点闭合 `PlotCurveItem`（蓝色虚线），`radius<=0` 或未勾选时隐藏。
- 信息条：`中心线 Y=…（自动/手动）`、`共 N 段`、每段 `伤i 峰位 X=…`、`data.note`。
- 异常内部捕获，显示"蝶形图绘制失败：…（其他视图不受影响）"，`logger.exception`。

- [ ] **Step 4: 运行确认通过**

Run: `python -m pytest host_app/tests -q`
Expected: 全 PASS

- [ ] **Step 5: 改写指南 8.6**

按 v2 重写：中心线自动/手动、分段规则（相邻峰中点）、每段局部基准（段首 6mm）、按 |B| 着色、起终点、阈值圆默认关、参数默认值表、局限（分段≠缺陷边界、环不可反演尺寸、沿 Y 扫可能不闭合）。

- [ ] **Step 6: 提交**

```bash
git add host_app/app/panels/fusion_butterfly.py host_app/tests/test_fusion_butterfly_panel.py host_app/tests/test_fusion_panel_integration.py "docs/上位机使用指南.md"
git commit -m "feat: replace butterfly view with per-defect subplot layout"
```
