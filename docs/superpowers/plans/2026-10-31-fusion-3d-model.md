# 融合分析页 3D 缺陷模型 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在现有上位机融合分析页新增“融合后 3D 模型”Tab，由 BX/BZ 数据生成可交互的缺陷凹坑/信号高度场，并显示位置、信号等效长宽与相对/标定深度。

**Architecture:** 算法层新增两个纯 numpy 模块（几何/深度/标定、3D 场景数据），检测流程在 `analyze()` 末尾挂接几何结果；UI 层新增独立 `Fusion3DView` 控件，作为融合页第三个 Tab，复用 `pyqtgraph.opengl`，离屏/无 GL 环境自动降级。现有 2D 视图、参数与导出保持，仅在表头、CSV 末尾列、悬停取格和文案上做安全增补。

**Tech Stack:** Python 3.13、numpy 2.x、PyQt6、qfluentwidgets、pyqtgraph 0.14（含 `pyqtgraph.opengl`/PyOpenGL 3.1）、pytest。

**Spec:** `docs/superpowers/specs/2026-10-31-fusion-3d-model-design.md`

## Global Constraints

- BX 敏感轴平行平台 X 轴；BZ = 法向；两通道同一时刻采样。
- 无标定数据时只输出“相对深度指数”，不得宣称绝对深度；标定后也只能称“估计”。
- 尺寸字段一律标注“信号等效尺寸”，不是真实缺陷尺寸。
- 不引入新依赖；3D 只用 `pyqtgraph.opengl` + 已有 PyOpenGL。
- 不删除/不改变现有 2D 视图、参数、检测默认值与导出列顺序；新 CSV 列只追加。
- 3D 显示网格 ≤160×160；不可见时不重建。
- `QApplication.platformName()` 为 `offscreen`/`minimal`/`vnc` 或 `CUPEC_DISABLE_GL=1` 时禁止创建 `GLViewWidget`（实测会崩溃）。
- PNG 导出用 `grabFramebuffer()`/`renderToArray()`，不用 `QWidget.grab()`。
- 所有新增 UI 文案使用中文；代码注释沿用项目现有中文风格。
- 每个任务结束运行其测试并提交；不回退 `main` 分支。

## Review Focus

- CSV 缺 BX：3D 仍可生成，深度退回合成幅值并在信息条注明“仅 BZ/仅 BX”。
- 只有一个热点：`depth_index` 必为 1.0，界面必须写明“相对本次扫描最强异常”，同时显示原始峰值 Gs。
- 无热点/无数据：3D 显示空底板或空态，不弹异常、不崩溃。
- NaN 空洞与低覆盖率：场景数组必须有限，标签不得指向 NaN 网格。
- 无 GL/离屏：只显示降级提示，绝不实例化 `GLViewWidget`。
- 标定输入与代理量不匹配或超出标定范围：不得静默套用，必须留空/标记外推。
- 200k 点：3D 场景顶点数 ≤160×160，重建不得阻塞界面。
- 大范围热点（面积比 >5%）：必须给出“基线可能吸收/几何假设不成立”的警告。

---

### Task 0: 备份分支与基线验证

**Files:** 无代码改动

**Interfaces:** 无

- [ ] **Step 1: 创建备份分支与工作分支**

```bash
git branch backup/pre-fusion-3d
git switch -c feature/fusion-3d
```

- [ ] **Step 2: 验证基线**

Run:

```bash
$env:PYTHONPATH="host_app"; python -m app.models.fusion
$env:PYTHONPATH="host_app"; python -m app.utils.grid_utils
$env:PYTHONPATH="host_app"; python -m app.utils.csv_io
python -m pytest host_app/tests -v
```

Expected: 三个 self-check OK；现有 3 个测试 PASS。

- [ ] **Step 3: 记录起点**

```bash
git rev-parse HEAD
```

把哈希写入本次交付说明；本任务不提交代码。

---

### Task 1: 几何、深度与标定模块

**Files:**
- Create: `host_app/app/models/fusion_geometry.py`
- Create: `host_app/tests/test_fusion_geometry.py`

**Interfaces:**
- Consumes: `FusionResult`（duck-typed：`grid`、`score`、`threshold`、`hotspots`、`features`）
- Produces:
  - `DepthCalibration(model: str, input: str, a: float, b: float = 0.0, c: float = 1.0, ...)`，方法 `from_json(path) -> DepthCalibration`、`apply(x: float) -> float`、`in_range(x: float) -> bool`、`describe() -> str`
  - `HotspotGeometry(id, cx_mm, cy_mm, angle_deg, length_mm, width_mm, aspect, equiv_diam_mm, fwhm_long_mm, fwhm_short_mm, area_ratio, depth_index, depth_basis, peak_proxy_gs, depth_mm_est, depth_source, extrapolated, note)`
  - `compute_geometry(result, calibration: DepthCalibration | None = None) -> dict[int, HotspotGeometry]`
  - `profiles_at(result, along_x: bool, fixed_mm: float) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]` 返回 `(coord_mm, bz, bx, score)`

- [ ] **Step 1: 写失败测试**

创建 `host_app/tests/test_fusion_geometry.py`，至少包含：

```python
def _fake_result(nx=60, ny=40, peaks=(7.95, 2.05)):
    # 手工构造 GridData + 两个热点 cells（椭圆/矩形块），score = 1 + 权重
    ...

def test_geometry_centroid_angle_length_width():
    # 30° 斜置椭圆 cells；角度误差 ≤5°，长宽误差 ≤20%
    ...

def test_depth_index_not_saturated():
    # p50=0.035，两个热点 proxy 7.95/2.05 → 1.0 / 约 0.26
    ...

def test_single_hotspot_depth_index_is_one():
    ...

def test_calibration_json_roundtrip_and_models(tmp_path):
    # linear/log/power 三种 apply；from_json 字段完整
    ...

def test_calibration_out_of_range_and_mismatch():
    # 越界 → extrapolated=True；input 不匹配 → depth_mm_est is None
    ...

def test_profiles_at_matches_grid_rows():
    ...
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest host_app/tests/test_fusion_geometry.py -v`
Expected: FAIL，`ModuleNotFoundError: app.models.fusion_geometry`。

- [ ] **Step 3: 实现 `fusion_geometry.py`**

实现要点：

- 质心：`w=max(score−T,0)`，`T` 非有限时用 `nanmedian(score)`；全零权重退回 cells 均值。
- PCA：加权协方差 `[[sxx,sxy],[sxy,syy]]`，`np.linalg.eigh`；长轴取较大特征值；角度 `atan2(vy,vx)` 后归一到 `(-90,90]`。
- 长/宽：cells 中心在主/次轴上的投影 `max−min`，再加一个 `dx/dy` 的格距修正；两轴下限 1 格。
- 半峰宽：过质心沿两轴双线性采样 `score`（步长 `min(dx,dy)/2`，最多 200 点）；基线 `T`（非有限用 0），半高 `(peak+base)/2`；从中心向两侧找首次穿越并线性插值；找不到记 `None`。
- 面积比：`h.area_mm2 / ((x[-1]-x[0]+dx)*(y[-1]-y[0]+dy))`。
- 深度代理：热点内 `max(|bz_corr|)`，若无有效 BZ 则 `max(mag)`，同时记 `depth_basis`。
- `p50`：按 basis 取全图 `nanmedian`；`p_ref=max(p_i)`；`d_rel=clip((p−p50)/(p_ref−p50),0,1)`，分母 `1e-9` 以下记 0。
- 标定：输入匹配才套用；`apply` 后 `max(0,·)`；越界置 `extrapolated=True`；不匹配时 `depth_mm_est=None`、`depth_source="relative"`、`note="标定输入不匹配"`。
- `from_json` 校验 `version==1`、`model`/`input` 枚举、系数有限；未知字段忽略；异常抛 `ValueError`。
- `profiles_at`：按 `fixed_mm` 取最近索引，返回对应行/列；不得修改输入数组。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest host_app/tests/test_fusion_geometry.py -v`
Expected: 全部 PASS。

- [ ] **Step 5: 提交**

```bash
git add host_app/app/models/fusion_geometry.py host_app/tests/test_fusion_geometry.py
git commit -m "feat: add hotspot geometry, relative depth and calibration model"
```

---

### Task 2: 3D 场景数据模块

**Files:**
- Create: `host_app/app/models/fusion_scene3d.py`
- Create: `host_app/tests/test_fusion_scene3d.py`

**Interfaces:**
- Consumes: Task 1 的 `HotspotGeometry`；`FusionResult`/`GridData`
- Produces:
  - `Scene3DOptions(mode="pits"|"heightfield", max_cells=160, depth_display_mm=2.0, selected_id=None)`
  - `SceneHotspot(id, cx_mm, cy_mm, angle_deg, length_mm, width_mm, depth_z_mm, depth_value, depth_label)`
  - `Scene3D(x_mm, y_mm, z_mm, color_values, color_label, color_range, depth_mode, hotspots, note)`
  - `build_scene_3d(result, geometry, options) -> Scene3D`

- [ ] **Step 1: 写失败测试**

`host_app/tests/test_fusion_scene3d.py`：

```python
def test_scene_shape_is_capped():
    # 1000×800 输入 → 顶点 ≤160×160

def test_pit_boundary_zero_and_center_deepest():
    # 单热点，椭圆边界 z≈0，中心 z≈−D

def test_overlapping_pits_take_deepest():
    ...

def test_heightfield_mode_handles_nan():
    # 含 NaN 的 score → scene.z 全有限，无 NaN

def test_no_hotspots_returns_empty_plane():
    ...

def test_calibrated_depth_uses_mm():
    # geometry.depth_source="calibrated", depth_mm_est=3.2 → scene depth 3.2
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest host_app/tests/test_fusion_scene3d.py -v`
Expected: FAIL，模块不存在。

- [ ] **Step 3: 实现 `fusion_scene3d.py`**

实现要点：

- 显示网格：`nx3=min(max_cells,nx)`、`ny3=min(max_cells,ny)`，`np.linspace` 覆盖 `x[0]..x[-1]`。
- 凹坑：椭圆坐标 `u=(dx cosθ+dy sinθ)/(L/2)`、`v=(−dx sinθ+dy cosθ)/(W/2)`，`r=√(u²+v²)`；`r≤1` 处 `z_i=−D·cos²(π/2·r)`；重叠 `np.minimum`。
- 深度显示：未标定 `D=depth_index*depth_display_mm`；标定 `D=depth_mm_est`。
- 高度场：`resample_for_display(g.x,g.y,score,max_cells)`；`z=−normalize(score)*depth_display_mm`；NaN 替 0；颜色仍用 score 原值。
- 颜色范围：凹坑 `(0, max depth)`（全 0 时 `(0,1)`）；高度场 `(0, max finite score)`。
- `SceneHotspot.depth_label`：未标定 `f"深度 {index*100:.0f}% (相对)"`；标定 `f"深度 {mm:.2f} mm (估计)"`。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest host_app/tests/test_fusion_scene3d.py -v`
Expected: 全部 PASS。

- [ ] **Step 5: 提交**

```bash
git add host_app/app/models/fusion_scene3d.py host_app/tests/test_fusion_scene3d.py
git commit -m "feat: build 3D pit/heightfield scene data from fusion result"
```

---

### Task 3: 3D 视图控件与降级

**Files:**
- Create: `host_app/app/panels/fusion_3d.py`
- Create: `host_app/tests/test_fusion_3d_panel.py`

**Interfaces:**
- Consumes: Task 1 `DepthCalibration`、Task 2 `build_scene_3d`/`Scene3DOptions`、`FusionResult`
- Produces:
  - `class Fusion3DView(QWidget)`，信号 `calibration_changed = pyqtSignal(object)`
  - 方法 `is_gl_available() -> bool`、`set_result(result)`、`set_selected(hotspot_id)`、`refresh(force=False)`、`export_png(path) -> bool`、`load_calibration(path) -> bool`、`clear_calibration()`
  - 控件 objectName：`fusion3dTabs` 不需要；降级标签 `glFallbackLabel`；GL 容器 `glHolder`

- [ ] **Step 1: 写失败测试**

`host_app/tests/test_fusion_3d_panel.py`：

```python
def test_offscreen_does_not_create_gl(qapp):
    view = Fusion3DView()
    assert view.is_gl_available() is False
    assert view.findChild(QWidget, "glFallbackLabel") is not None

def test_set_result_and_refresh_offscreen(qapp):
    # 用 fusion 合成数据 → analyze → set_result → refresh，不崩溃
    # info_label 文本包含“相对”与“信号等效”

def test_load_calibration_bad_file_keeps_relative(qapp):
    ...

def test_load_calibration_emits_object(qapp, tmp_path):
    ...

def test_export_png_without_gl_returns_false(qapp):
    ...
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest host_app/tests/test_fusion_3d_panel.py -v`
Expected: FAIL，模块不存在。

- [ ] **Step 3: 实现 `fusion_3d.py`**

结构：

- 模块级 `_gl_available()`：检查 `CUPEC_DISABLE_GL` 与 `QApplication.instance().platformName()`；`pyqtgraph.opengl` 只在可用时才 import。
- `__init__` 建工具栏（更新 3D / 模式 / 深度显示尺度 / 重置视角 / 导出 PNG / 加载标定 / 清除标定）、信息条、GL 容器 + ColorBar 容器、底部剖面卡片（方向 + 位置 + 一个 PlotWidget）。
- GL 不可用：`glHolder` 内放 `QLabel(objectName="glFallbackLabel")`，工具栏 3D 相关按钮禁用；剖面仍可用。
- `refresh(force=False)`：无结果→清空；可用→首次 `_ensure_gl()` 创建 `GLViewWidget`（背景白）；`build_scene_3d`；更新 surface（`z.T`、`colors` 形状 `(nx,ny,4)`）、轮廓 `GLLinePlotItem`、编号 `GLTextItem`、坐标轴文字、ColorBar levels/label；相机 `setCameraPosition(pos=QVector3D(cx,cy,zmin/2), distance=diag*1.8, elevation=35, azimuth=-90)`。
- `set_selected`：只重建轮廓/标签颜色；选中红色加粗。
- `showEvent`：若 dirty 调 `refresh()`。
- `load_calibration`：`DepthCalibration.from_json`，异常 `notify_error` 返回 False；成功发信号并更新状态文本。
- `export_png`：无 GL 返回 False；`grabFramebuffer()` 非空则 `save(path)`；否则 `renderToArray((w,h))` 转 `QImage` 保存。
- 剖面：`profiles_at(result, along_x, fixed)`；fixed 取选中热点 `cx/cy`，否则扫描中心；三条曲线 BZ/BX/score。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest host_app/tests/test_fusion_3d_panel.py -v`
Expected: 全部 PASS，且离屏不创建 GL。

- [ ] **Step 5: 提交**

```bash
git add host_app/app/panels/fusion_3d.py host_app/tests/test_fusion_3d_panel.py
git commit -m "feat: add 3D fusion view with OpenGL fallback and section profile"
```

---

### Task 4: 融合模型集成（几何挂接、导出、结论、警告）

**Files:**
- Modify: `host_app/app/models/fusion.py`
- Create/Modify: `host_app/tests/test_fusion_model_integration.py`

**Interfaces:**
- Consumes: Task 1 `compute_geometry`/`DepthCalibration`
- Produces:
  - `FusionParams.depth_calibration: DepthCalibration | None = None`
  - `FusionResult.geometry: dict[int, HotspotGeometry]`
  - `export_hotspots_csv` 末尾新增列：`cx_mm,cy_mm,angle_deg,length_mm,width_mm,aspect,fwhm_long_mm,fwhm_short_mm,area_ratio,depth_index,depth_mm_est,depth_basis,depth_source,extrapolated`
  - 结论新增“深度/尺寸”口径行

- [ ] **Step 1: 写失败测试**

`host_app/tests/test_fusion_model_integration.py`：

```python
def test_analyze_populates_geometry():
    # 合成数据 → analyze → r.geometry 非空，键等于 hotspot id

def test_hotspot_csv_appends_geometry_columns(tmp_path):
    # 读回表头，确认旧列顺序未变、新列存在

def test_calibration_changes_depth_source():
    # FusionParams(depth_calibration=DepthCalibration(...)) → calibrated / depth_mm_est

def test_large_area_warning():
    # 人为把某个热点面积设大/构造大缺陷 → warnings 含“基线可能吸收”

def test_conclusion_mentions_relative_depth():
    assert "相对指数" in "\n".join(r.conclusion)
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest host_app/tests/test_fusion_model_integration.py -v`
Expected: FAIL（`geometry` 字段不存在/CSV 无新列）。

- [ ] **Step 3: 实现模型集成**

- `FusionParams` 末尾加 `depth_calibration: DepthCalibration | None = None`。
- `FusionResult` 加 `geometry: dict[int, HotspotGeometry] = field(default_factory=dict)`。
- `analyze()` 构造 `res` 后：`res.geometry = compute_geometry(res, p.depth_calibration)`；再按 `area_ratio > 0.05` 追加一次警告“异常区占扫描面积 x%，3 阶基线可能吸收大范围缺陷，尺寸/深度仅供参考”。
- `format_conclusion` 追加深/尺寸行：
  - 未标定：`深度：相对指数（未标定，仅本次扫描内比较）`
  - 已标定：`深度：标定后估计（{model}，R²={r2:.2f}，样本 {n}）`
  - 尺寸：`尺寸：信号等效 L/W（随 k/平滑/分辨率变化）`
- `export_hotspots_csv`：在现有列后追加新列；`geometry` 缺失时写空。
- 自检中禁止词列表加入 `"置信度"` 已存在；不要新增夸张措辞。

- [ ] **Step 4: 运行测试与自检**

Run:

```bash
python -m pytest host_app/tests/test_fusion_model_integration.py -v
$env:PYTHONPATH="host_app"; python -m app.models.fusion
```

Expected: 新测试 PASS；原 self-check 仍 OK。

- [ ] **Step 5: 提交**

```bash
git add host_app/app/models/fusion.py host_app/tests/test_fusion_model_integration.py
git commit -m "feat: attach geometry/depth to fusion result and extend CSV export"
```

---

### Task 5: 融合页集成与安全优化

**Files:**
- Modify: `host_app/app/panels/fusion_panel.py`
- Create: `host_app/tests/test_fusion_panel_integration.py`

**Interfaces:**
- Consumes: Task 3 `Fusion3DView`；Task 4 `FusionResult.geometry`/`FusionParams.depth_calibration`；Task 1 `profiles_at`
- Produces:
  - 融合页 3 个 Tab，第三个标题 `融合后 3D 模型`
  - 热点表 10 列：原 8 列 + `长×宽(mm)` + `深度`
  - `_on_calibration_changed(cal)` 触发 Stage B
  - `_nearest_index(axis, value)` 模块级 helper（供悬停与测试）

- [ ] **Step 1: 写失败测试**

`host_app/tests/test_fusion_panel_integration.py`：

```python
def test_fusion_panel_has_3d_tab(qapp):
    # FusionAnalysisInterface(DataStore()) → tabs.count()==3, tabText(2)=="融合后 3D 模型"

def test_table_has_size_and_depth_columns(qapp, tmp_path):
    # 写合成 CSV → _load_csv_path → 表头/行含“长×宽”“深度”

def test_selected_row_updates_3d(qapp):
    # 选中第二行 → _view3d._selected_id == 2

def test_calibration_signal_triggers_stage_b(qapp, tmp_path):
    # view.load_calibration(path) → result.features.params.depth_calibration 非 None

def test_nearest_index():
    # [0,10,20] 取值 14 → 1；6 → 1；4 → 0
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest host_app/tests/test_fusion_panel_integration.py -v`
Expected: FAIL（无第三个 Tab/无新列）。

- [ ] **Step 3: 实现 UI 集成**

- `_create_tabs` 增加 `self._view3d = Fusion3DView()`，`addTab(..., "融合后 3D 模型")`。
- `_read_params` 传入 `depth_calibration=self._depth_cal`（初始 `None`）。
- 连接 `self._view3d.calibration_changed.connect(self._on_calibration_changed)`；该槽更新 `_depth_cal`，有 features 则 `_run_stage_b()`，否则 `_run_stage_a()`。
- `_apply_result`：`self._view3d.set_result(r)`、`set_selected(self._selected_id)`。
- `_on_table_selected`：同步 `set_selected`。
- 表格 10 列；`_update_table` 从 `r.geometry.get(h.id)` 取 `长×宽` 与 `深度`（标定 mm / 相对 %）；无 geometry 显示 `—`；新列 tooltip 说明“信号等效尺寸/相对深度”。
- `_update_section` 改为调用 `profiles_at`；保留原有行为与选中/默认中间截面逻辑。
- `_on_score_mouse` 改为 `_nearest_index` 取最近格，不再用 `searchsorted`。
- 矢量图颜色条/标题改为 `|B_xz| (Gs)`；`_metrics_label` 同步措辞。
- `_quality_text` 的 critical 过滤加入 `"基线可能吸收"`。

- [ ] **Step 4: 运行测试与回归**

Run:

```bash
python -m pytest host_app/tests/test_fusion_panel_integration.py -v
python -m pytest host_app/tests -v
```

Expected: 新测试 PASS；全部旧测试 PASS。

- [ ] **Step 5: 提交**

```bash
git add host_app/app/panels/fusion_panel.py host_app/tests/test_fusion_panel_integration.py
git commit -m "feat: integrate 3D tab, size/depth columns and calibration into fusion page"
```

---

### Task 6: 文档、演示数据与最终验证

**Files:**
- Modify: `docs/上位机使用指南.md`（8.4 融合分析页）
- Modify: `README.md`（融合分析功能列表/说明）
- Create (temporary, not committed): `_demo_fusion.csv`、`_screenshots/*.png`
- Test: 全量测试与离屏构建

**Interfaces:** 无新代码接口

- [ ] **Step 1: 更新文档**

在 8.4 节补充：

- 第三个 Tab 名称与数据源；
- 两种显示模式；
- 深度口径（相对/标定）与标定 JSON 加载方式；
- 尺寸口径（信号等效）与局限；
- 3D 交互（旋转/缩放/平移、重置、导出 PNG）；
- OpenGL 不可用时的降级行为；
- BX 敏感轴平行平台 X 轴、缺 BY 的说明。

README 功能列表加入“融合后 3D 模型”一句话，不改变原有结构。

- [ ] **Step 2: 生成演示 CSV**

用 `python -c` 调用 `app.models.fusion._synthetic_grid` 生成 `_demo_fusion.csv`（X,Y,Z,B,G,BX 列），放在仓库根目录临时文件，验证后删除或加入 `.gitignore`，不提交。

- [ ] **Step 3: 离屏构建与全量测试**

Run:

```bash
$env:QT_QPA_PLATFORM="offscreen"; $env:PYTHONPATH="host_app"; python -c "from PyQt6.QtWidgets import QApplication; from app.main_window import MainWindow; app=QApplication([]); w=MainWindow(); w.switchTo(w._fusion); print('OK')"
python -m pytest host_app/tests -v
$env:PYTHONPATH="host_app"; python -m app.models.fusion
```

Expected: `OK`；全部测试 PASS；self-check OK。

- [ ] **Step 4: 真机 3D 验证（有显示环境时）**

Run（不带 offscreen）：

```bash
$env:PYTHONPATH="host_app"; python -c "import ...; 打开融合页、导入 _demo_fusion.csv、切到 3D Tab、刷新、导出 PNG"
```

检查：可旋转/缩放/平移；标签、色标、坐标轴正确；选中热点联动；PNG 非黑图。若当前环境无显示，记录阻塞点，把截图列为“待真机验收”。

- [ ] **Step 5: 最终提交**

```bash
git add docs/上位机使用指南.md README.md
git commit -m "docs: document fusion 3D model, depth/size semantics and limitations"
```

- [ ] **Step 6: 输出交付清单**

汇总：分支名、提交哈希、改动文件、测试命令与结果、演示数据说明、文献列表、风险与后续建议。不要合并到 `main`，等用户确认。

---

## Self-Review

- 规格覆盖：3D Tab、交互、坐标轴/图例/标签、长宽/深度、标定接口、降级、性能、导出、现有优化、文献口径均有对应任务。
- 类型一致性：`HotspotGeometry` 字段在 Task 1/2/4/5 一致；`DepthCalibration` 在 Task 1/4/5 一致；`Scene3D` 字段在 Task 2/3 一致。
- Review Focus 每项都有测试：Task 1（单热点/标定不匹配）、Task 2（无热点/NaN/重叠）、Task 3（无 GL/离屏）、Task 4（大范围警告/CSV）、Task 5（缺 BX 的 UI 状态/最近格）。
- 未引入新依赖；未改变现有 CSV 旧列顺序；未要求删除任何现有功能。
