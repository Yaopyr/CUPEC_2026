# 融合分析页「蝶形图」Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在融合分析页新增第 4 个 Tab「蝶形图」，把 `(BX_corr−BX0, BZ_corr−BZ0)` 的逐行扫描轨迹画成彩色曲线，并叠加按噪声自适应的蓝色虚线阈值圆。

**Architecture:** 纯 numpy 的 `fusion_butterfly.py` 负责取数、扣直流偏置、算圆半径、抽稀与统计；`panels/fusion_butterfly.py` 只做 pyqtgraph 绘制与联动；`fusion_panel.py` 加第 4 个 Tab 并接线。不触碰检测算法与其他 Tab。

**Tech Stack:** Python 3.10+、numpy、pyqtgraph、PyQt6、pytest（离屏 `QT_QPA_PLATFORM=offscreen`）。

**Spec:** `docs/superpowers/specs/2026-11-04-fusion-butterfly-design.md`

## Global Constraints

- 不改动检测算法、阈值定义、去背景流程与现有三个 Tab 的布局/行为。
- 不引入新依赖；只用 numpy + pyqtgraph + PyQt6。
- 圆半径固定为 `R = k × max(noise_bx, noise_bz)`，`k = result.params.threshold_k`，不提供手动 Gs 输入。
- `BX0/BZ0` 取当前 `bx_corr/bz_corr` 有效值的中位数，全 NaN 时取 0。
- 轨迹行与行之间不连线（每条曲线独立）。
- 视图异常必须在内部捕获并显示提示，不得抛给融合页（否则会拖垮 2D 结果）。
- 文档口径：环的形态/大小只能定性参考，不得宣称可反演裂纹长度/深度。
- 所有面向用户的文案用中文；注释与既有代码风格一致。

## Review Focus

- **单通道 CSV（只有 BZ 或只有 BX）**：用户会期望图里给出"无有效数据"提示，而不是空环或异常。
- **退化网格（只有 1 行/1 列）**：扫描点数很少时仍应画出 1 条轨迹，不能 IndexError。
- **关闭去背景后的显著直流偏置**：圆心必须仍在原点（数据已减 B0），不能把圆心画在 (BX0, BZ0)。
- **大网格（200×200）**：抽稀后应秒级重绘，且含热点的行不能被抽掉。
- **沿 Y 方向查看时选中热点**：高亮应按列定位，不能仍按行高亮。

---

### Task 1: 蝶形轨迹模型

**Files:**
- Create: `host_app/app/models/fusion_butterfly.py`
- Test: `host_app/tests/test_fusion_butterfly.py`

**Interfaces:**
- Consumes（来自现有代码）：
  - `result.grid.x` (nx,)、`result.grid.y` (ny,)
  - `result.features.bx_corr / bz_corr`（形状 (ny, nx)，NaN 为无效）
  - `result.features.noise_bx / noise_bz`（1.4826×MAD）
  - `result.params.threshold_k`（float）
  - `result.hotspots[*].cells`（`list[tuple[row, col]]`）
- Produces（后续任务依赖）：
  ```python
  @dataclass
  class ButterflyCurve:
      coord_mm: float          # 固定坐标：沿 X 时为 Y，沿 Y 时为 X
      axis_mm: np.ndarray      # 曲线自身横坐标（沿 X 时为 X）
      bx: np.ndarray           # BX_corr - BX0
      bz: np.ndarray           # BZ_corr - BZ0
      hotspot_ids: tuple[int, ...]   # 落在该行/列的热点编号

      @property
      def has_hotspot(self) -> bool: ...   # bool(hotspot_ids)

  @dataclass
  class ButterflyData:
      curves: list[ButterflyCurve]
      bx0: float
      bz0: float
      radius: float
      k: float
      noise_bx: float
      noise_bz: float
      along_x: bool
      n_total: int
      n_drawn: int
      n_outside: int
      note: str

  def build_butterfly(result, along_x: bool = True,
                      max_curves: int = 60, max_points: int = 400) -> ButterflyData
  ```

- [ ] **Step 1: 写失败测试**

新建 `host_app/tests/test_fusion_butterfly.py`：

```python
"""蝶形轨迹模型单元测试：B0 扣减、阈值圆半径、方向分组、抽稀与统计。"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from app.models.fusion_butterfly import build_butterfly


def _stub(bx, bz, *, noise_bx=0.5, noise_bz=1.0, k=3.5,
          cells=(), hotspot_id=1):
    """最小鸭子类型：只提供 build_butterfly 实际读取的字段。"""
    bx = np.asarray(bx, dtype=float)
    bz = np.asarray(bz, dtype=float)
    ny, nx = bz.shape
    return SimpleNamespace(
        grid=SimpleNamespace(
            x=np.arange(nx, dtype=float), y=np.arange(ny, dtype=float)),
        features=SimpleNamespace(
            bx_corr=bx, bz_corr=bz,
            noise_bx=noise_bx, noise_bz=noise_bz),
        params=SimpleNamespace(threshold_k=k),
        hotspots=[SimpleNamespace(id=hotspot_id, cells=list(cells))],
    )


def test_b0_subtracts_median():
    bx = np.full((4, 5), 2.0)
    bx[0, 0] = 6.0
    bz = np.zeros((4, 5))
    data = build_butterfly(_stub(bx, bz))
    assert data.bx0 == pytest.approx(2.0)
    assert data.curves[0].bx[0] == pytest.approx(4.0)
    assert data.curves[0].bx[1] == pytest.approx(0.0)


def test_radius_is_k_times_larger_noise():
    data = build_butterfly(
        _stub(np.zeros((4, 5)), np.zeros((4, 5)),
              noise_bx=0.5, noise_bz=1.25, k=3.5))
    assert data.radius == pytest.approx(3.5 * 1.25)


def test_along_x_groups_by_row():
    bz = np.arange(60, dtype=float).reshape(6, 10)
    bx = np.zeros((6, 10))
    data = build_butterfly(_stub(bx, bz), along_x=True)
    assert len(data.curves) == 6
    assert data.curves[2].coord_mm == pytest.approx(2.0)
    assert data.curves[2].axis_mm.size == 10
    np.testing.assert_allclose(data.curves[2].bz, bz[2] - np.median(bz))


def test_along_y_groups_by_column():
    bz = np.arange(60, dtype=float).reshape(6, 10)
    bx = np.zeros((6, 10))
    data = build_butterfly(_stub(bx, bz), along_x=False)
    assert len(data.curves) == 10
    assert data.curves[3].coord_mm == pytest.approx(3.0)
    np.testing.assert_allclose(data.curves[3].bz, bz[:, 3] - np.median(bz))


def test_hotspot_rows_kept_when_downsampled():
    bz = np.zeros((50, 10))
    bx = np.zeros((50, 10))
    data = build_butterfly(
        _stub(bx, bz, cells=[(37, 4)]), max_curves=5)
    coords = [c.coord_mm for c in data.curves]
    assert 37.0 in coords
    assert len(data.curves) <= 6
    assert any(c.has_hotspot for c in data.curves)


def test_points_downsampled_but_keep_last():
    bz = np.zeros((3, 1000))
    bx = np.zeros((3, 1000))
    bz[0, -1] = 7.0
    data = build_butterfly(_stub(bx, bz), max_points=100)
    curve = data.curves[0]
    assert curve.bz.size <= 101
    assert curve.bz[-1] == pytest.approx(7.0 - np.median(bz))


def test_outside_count_uses_all_points():
    bx = np.zeros((2, 3))
    bz = np.zeros((2, 3))
    bz[0, 1] = 10.0
    data = build_butterfly(
        _stub(bx, bz, noise_bx=1.0, noise_bz=1.0, k=2.0))
    assert data.radius == pytest.approx(2.0)
    assert data.n_outside == 1


def test_zero_noise_gives_zero_radius_and_note():
    data = build_butterfly(
        _stub(np.zeros((3, 3)), np.zeros((3, 3)),
              noise_bx=0.0, noise_bz=0.0))
    assert data.radius == 0.0
    assert "噪声" in data.note


def test_missing_bx_returns_empty_curves():
    bx = np.full((3, 4), np.nan)
    bz = np.zeros((3, 4))
    data = build_butterfly(_stub(bx, bz))
    assert data.curves == []
    assert "无有效" in data.note


def test_single_row_grid_still_builds_one_curve():
    data = build_butterfly(_stub(np.zeros((1, 5)), np.zeros((1, 5))))
    assert len(data.curves) == 1
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest host_app/tests/test_fusion_butterfly.py -q`
Expected: FAIL，`ModuleNotFoundError: No module named 'app.models.fusion_butterfly'`

- [ ] **Step 3: 实现 `build_butterfly`**

在 `host_app/app/models/fusion_butterfly.py` 实现（模块 docstring 写明"只做展示、不定量反演"的口径）：

- `bx0 = float(np.nanmedian(bx))`（用有限值；无有限值时 0.0），`bz0` 同理。
- `radius = max(0.0, k * max(noise_bx, noise_bz))`，任一噪声非有限时按 0 处理。
- 若 `bx_corr` 或 `bz_corr` 没有"同时有限"的格点：返回空 `curves`、`n_outside=0`，`note` 含"无有效数据"。
- 逐行（`along_x=True`）或逐列取 `bx_corr - bx0` / `bz_corr - bz0`；`coord_mm` 取 `grid.y[ri]`（沿 X）或 `grid.x[ci]`（沿 Y），`axis_mm` 取另一根轴。
- `hotspot_ids`：遍历 `result.hotspots`，若该热点的任一 `cells` 的 `(r, c)` 落在该行（`r == ri`）或该列（`c == ci`），把 `hotspot.id` 记入该曲线的 `hotspot_ids`（升序去重）。
- 点数抽稀：`stride = max(1, ceil(n / max_points))`，取 `0, stride, 2*stride, …`，若末点未包含则追加末点。
- 曲线抽稀：`n_total` 为原始行/列数；超过 `max_curves` 时按同样规则取步长，但 `has_hotspot` 的曲线一律保留；`n_drawn = len(curves)`。
- `n_outside`：在**全部**有效格点上统计 `hypot(bx_corr-bx0, bz_corr-bz0) > radius`，与抽稀无关。
- `note` 至少包含：扫描方向与 BX 轴向的关系（沿 X 平行/沿 Y 垂直，环可能不闭合）、"环只能定性参考，不能据此反演尺寸"、以及 `radius <= 0` 时的"噪声尺度为 0，阈值圆不可用"。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest host_app/tests/test_fusion_butterfly.py -q`
Expected: `10 passed`

- [ ] **Step 5: 提交**

```bash
git add host_app/app/models/fusion_butterfly.py host_app/tests/test_fusion_butterfly.py
git commit -m "feat: add butterfly trajectory model with noise-adaptive threshold"
```

---

### Task 2: 蝶形图视图

**Files:**
- Create: `host_app/app/panels/fusion_butterfly.py`
- Test: `host_app/tests/test_fusion_butterfly_panel.py`

**Interfaces:**
- Consumes: `build_butterfly`、`ButterflyData`、`ButterflyCurve`（Task 1）。
- Produces:
  ```python
  class FusionButterflyView(QWidget):
      def set_result(self, result) -> None
      def set_selected(self, hotspot_id) -> None
      def refresh(self) -> None
      @property
      def data(self) -> ButterflyData | None
      _plot: pg.PlotWidget
      _curve_items: list          # 每条轨迹一个 PlotCurveItem
      _selected_item              # 选中热点的曲线（无选中为 None）
      _circle: pg.PlotCurveItem   # 阈值圆
      _info_label: QLabel
  ```

- [ ] **Step 1: 写失败测试**

新建 `host_app/tests/test_fusion_butterfly_panel.py`：

```python
"""蝶形图视图测试（离屏；不依赖 OpenGL）。"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from app.panels.fusion_butterfly import FusionButterflyView


def _stub(bx, bz, *, cells=(), hotspot_id=1, noise_bx=0.5, noise_bz=1.0,
          k=3.5):
    """与模型测试同构的最小结果对象（各测试文件自带，避免跨文件导入）。"""
    bx = np.asarray(bx, dtype=float)
    bz = np.asarray(bz, dtype=float)
    ny, nx = bz.shape
    return SimpleNamespace(
        grid=SimpleNamespace(
            x=np.arange(nx, dtype=float), y=np.arange(ny, dtype=float)),
        features=SimpleNamespace(
            bx_corr=bx, bz_corr=bz,
            noise_bx=noise_bx, noise_bz=noise_bz),
        params=SimpleNamespace(threshold_k=k),
        hotspots=[SimpleNamespace(id=hotspot_id, cells=list(cells))],
    )


@pytest.fixture()
def view(qapp):
    widget = FusionButterflyView()
    yield widget
    widget.deleteLater()


def test_set_result_draws_one_curve_per_trajectory(view):
    view.set_result(_stub(np.zeros((4, 6)), np.zeros((4, 6))))
    assert view.data is not None
    assert len(view._curve_items) == len(view.data.curves)


def test_aspect_ratio_locked(view):
    view.set_result(_stub(np.zeros((4, 6)), np.zeros((4, 6))))
    assert view._plot.getViewBox().state["aspectLocked"]


def test_circle_radius_matches_model(view):
    view.set_result(_stub(np.zeros((4, 6)), np.zeros((4, 6)),
                          noise_bx=0.5, noise_bz=1.0, k=3.0))
    xs, _ys = view._circle.getData()
    assert float(np.max(np.abs(xs))) == pytest.approx(3.0, rel=1e-6)


def test_direction_switch_rebuilds_along_y(view):
    view.set_result(_stub(np.zeros((4, 6)), np.zeros((4, 6))))
    assert view.data.along_x is True
    view._dir_combo.setCurrentIndex(1)
    assert view.data.along_x is False
    assert len(view.data.curves) == 6


def test_selected_hotspot_curve_is_highlighted(view):
    stub = _stub(np.zeros((5, 6)), np.zeros((5, 6)), cells=[(2, 1)])
    view.set_result(stub)
    view.set_selected(1)
    assert view._selected_item is not None
    assert view._selected_item.opts["pen"].color().red() > 180


def test_no_result_shows_hint(view):
    view.refresh()
    assert view.data is None
    assert "暂无" in view._info_label.text()
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest host_app/tests/test_fusion_butterfly_panel.py -q`
Expected: FAIL，`ModuleNotFoundError: No module named 'app.panels.fusion_butterfly'`

- [ ] **Step 3: 实现 `FusionButterflyView`**

- 布局：顶部工具栏（`QLabel("轨迹方向")` + `ComboBox(["沿 X（每行一条）", "沿 Y（每列一条）"])` + 弹簧）；中部 `QHBoxLayout` 放 `pg.PlotWidget`（stretch 1）与色标 `GraphicsLayoutWidget`（固定宽 120）；底部信息 `QLabel`（自动换行、灰底、可选中）。
- 主图：白底、`showGrid(x=True, y=True, alpha=0.3)`、轴标签 `BX − BX0 (Gs)` / `BZ − BZ0 (Gs)`、**`setAspectLocked(True)`**。
- 阈值圆：`pg.PlotCurveItem(pen=pg.mkPen((30, 110, 220), width=1.6, style=Qt.PenStyle.DashLine))`，用 181 个点画闭合圆，`radius<=0` 时隐藏。
- 曲线：每条 `pg.PlotCurveItem(connect="finite")`；颜色按 `coord_mm` 归一化后用 `pg.colormap.get("viridis").map()` 取色（0–255 → tuple）；普通曲线宽 1.0；`_selected_id in curve.hotspot_ids` 的曲线用红色 `(220, 60, 60)`、宽 2.4，最后添加以保证置顶，并记入 `_selected_item`。
- 色标：`pg.ColorBarItem(values=(lo, hi), colorMap=viridis, label="Y (mm)" 或 "X (mm)", width=16)`，配一个 2×2 dummy `ImageItem`。
- 坐标范围：`m = max(|bx|, |bz|, radius) * 1.1`，`setXRange(-m, m)`、`setYRange(-m, m)`，`padding=0`。
- `set_result(result)`：保存结果、重置 `_selected_id` 为 None、调用 `refresh()`。
- `set_selected(hotspot_id)`：保存并重新绘制高亮（直接重建曲线项即可，≤60 条）。
- 方向下拉 `currentIndexChanged` → 调用 `refresh()` 重算（`along_x = index == 0`）。
- `refresh()`：无结果时清空曲线/圆并显示"暂无融合结果：请先运行融合分析。"；整体包 `try/except Exception`，失败时清空并显示"蝶形图绘制失败：…（其他视图不受影响）"，同时 `logger.exception`。
- 信息条内容：`BX0`、`BZ0`、`R`、`k`、`出圈点 n（全图）`、`显示 n_drawn/n_total 条`、`data.note`。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest host_app/tests/test_fusion_butterfly_panel.py -q`
Expected: `6 passed`

- [ ] **Step 5: 提交**

```bash
git add host_app/app/panels/fusion_butterfly.py host_app/tests/test_fusion_butterfly_panel.py
git commit -m "feat: add butterfly plot view with threshold circle"
```

---

### Task 3: 融合页接线与文档

**Files:**
- Modify: `host_app/app/panels/fusion_panel.py`（`_create_tabs` 约 340–346 行、`_apply_result` 约 751 行、`_on_table_selected` 约 1111 行）
- Modify: `host_app/tests/test_fusion_panel_integration.py`
- Modify: `docs/上位机使用指南.md`（8.4 界面列表、新增 8.6 小节，插在 `## 九、主题与外观` 之前）

**Interfaces:**
- Consumes: `FusionButterflyView`（Task 2）。
- Produces: `FusionAnalysisInterface._butterfly`（第 4 个 Tab 的视图实例）。

- [ ] **Step 1: 写失败测试**

在 `host_app/tests/test_fusion_panel_integration.py` 末尾追加：

```python
def test_four_tabs_include_butterfly(panel):
    assert panel._tabs.count() == 4
    assert panel._tabs.tabText(3) == "蝶形图"


def test_butterfly_receives_result(loaded):
    data = loaded._butterfly.data
    assert data is not None
    assert data.radius > 0
    assert data.n_total == len(loaded._result.grid.y)
    assert len(data.curves) <= data.n_total


def test_table_selection_syncs_butterfly(loaded):
    loaded._table.selectRow(1)
    assert loaded._butterfly._selected_id == loaded._result.hotspots[1].id


def test_butterfly_failure_does_not_break_result(loaded, monkeypatch):
    def boom(_result):
        raise RuntimeError("boom")

    monkeypatch.setattr(loaded._butterfly, "set_result", boom)
    loaded._apply_result(loaded._result)  # 不应抛出
    assert loaded._result is not None
    assert loaded._export_hot_btn.isEnabled()
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest host_app/tests/test_fusion_panel_integration.py -q -k butterfly or four_tabs`
Expected: FAIL（Tab 数为 3；`_butterfly` 不存在）

- [ ] **Step 3: 接线**

- `from app.panels.fusion_butterfly import FusionButterflyView`
- `_create_tabs`：在 3D Tab 之后 `self._butterfly = FusionButterflyView()`，`self._tabs.addTab(self._butterfly, "蝶形图")`。
- `_apply_result`：在 3D 的 try/except 之后，单独一段 `try: self._butterfly.set_result(r); self._butterfly.set_selected(self._selected_id) except Exception: logger.exception("蝶形图更新失败（2D 结果不受影响）")`。
- `_on_table_selected`：在 `self._view3d.set_selected(...)` 后同样隔离调用 `self._butterfly.set_selected(self._selected_id)`。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest host_app/tests/test_fusion_panel_integration.py -q`
Expected: 全部 PASS

- [ ] **Step 5: 更新文档**

- `docs/上位机使用指南.md` 8.4 界面列表补一条：第 4 个 Tab「蝶形图」。
- 在 `## 九、主题与外观` 前新增 `### 8.6 蝶形图 Tab`，写明：轴含义（`BX_corr−BX0` / `BZ_corr−BZ0`，Gs）、`BX0/BZ0` 取中位数、圆半径 `R = k × 1.4826 × max(MAD_BX, MAD_BZ)`、出圈不等于缺陷判定、成环才是有意义的形态、沿 X 与沿 Y 扫的差别（BX 敏感轴沿平台 X）、环不能反演裂纹长度/深度（需标定）。

- [ ] **Step 6: 全量测试与提交**

Run: `python -m pytest host_app/tests -q`
Expected: 全部 PASS（原 71 + 新增 20）

```bash
git add host_app/app/panels/fusion_panel.py host_app/tests/test_fusion_panel_integration.py "docs/上位机使用指南.md" "docs/superpowers/specs/2026-11-04-fusion-butterfly-design.md" "docs/superpowers/plans/2026-11-04-fusion-butterfly.md"
git commit -m "feat: add butterfly tab to fusion analysis page"
```
