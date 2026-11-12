"""融合页集成测试：3D Tab / 表新增尺寸与深度列 / 选中同步 / 标定触发 Stage B。

合成数据复用 fusion._synthetic_grid 的固定场（两个热点 + 噪声 + NaN 洞）。
离屏平台下 Fusion3DView 只降级成占位标签，绝不创建 GLViewWidget。
"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import replace

import numpy as np
import pytest
from PyQt6.QtWidgets import QApplication

from app.models import fusion
from app.models.data_store import DataStore
from app.panels.fusion_panel import FusionAnalysisInterface

EXPECTED_HEADERS = [
    "#", "X(mm)", "Y(mm)", "score", "面积(mm²)",
    "BZ 能量", "BX 能量", "通道提示", "长×宽(mm)", "深度",
]
SIZE_PATTERN = re.compile(r"\d(?:\.\d+)?×\d(?:\.\d+)?")

CALIBRATION_JSON = {
    "version": 1,
    "model": "linear",
    "input": "bz_peak_abs_gs",
    "coefficients": {"a": 0.2, "b": 0.0},
    "depth_unit": "mm",
    "fit_r2": 0.9,
    "n_samples": 10,
    "range": [0.0, 50.0],
}


def _write_synthetic_csv(path, with_bx: bool = True) -> str:
    """把 _synthetic_grid 展平成 X/Y/Z/B/BX 列的 CSV；NaN 写成空单元格。"""
    xs, ys, bz, bx = fusion._synthetic_grid()
    xx, yy = np.meshgrid(xs, ys)
    x = xx.ravel()
    y = yy.ravel()
    z = np.zeros_like(x)
    header = ["X(mm)", "Y(mm)", "Z(mm)", "B(Gs)"]
    rows = np.column_stack([x, y, z, bz.ravel()])
    if with_bx:
        header.append("BX(Gs)")
        rows = np.column_stack([rows, bx.ravel()])
    with open(path, "w", newline="", encoding="utf-8") as fp:
        writer = csv.writer(fp)
        writer.writerow(header)
        for row in rows:
            writer.writerow(
                ["" if not np.isfinite(v) else f"{float(v):.6g}" for v in row])
    return str(path)


@pytest.fixture()
def panel(qapp):
    widget = FusionAnalysisInterface(DataStore())
    yield widget
    widget.deleteLater()


@pytest.fixture()
def loaded(panel, tmp_path):
    path = _write_synthetic_csv(tmp_path / "synthetic.csv")
    assert panel._load_csv_path(path) is True
    assert panel._result is not None
    return panel


def _cell_text(table, row: int, col: int) -> str:
    item = table.item(row, col)
    assert item is not None
    return item.text()


# ==================== Tab / 表格结构 ====================

def test_fusion_panel_has_3d_tab(panel):
    assert panel._tabs.count() == 4
    assert panel._tabs.tabText(0) == "蝶形图"
    assert panel._tabs.tabText(1) == "融合后 3D 模型"
    assert panel._tabs.tabText(2) == "通道对比"
    assert panel._tabs.tabText(3) == "融合总览"
    assert hasattr(panel, "_view3d")
    # 离屏环境：3D 视图降级，不创建 GLViewWidget
    assert panel._view3d.is_gl_available() is False


def test_table_has_size_and_depth_columns(loaded):
    table = loaded._table
    assert table.columnCount() == 10
    headers = [table.horizontalHeaderItem(i).text() for i in range(10)]
    assert headers == EXPECTED_HEADERS
    assert table.rowCount() >= 1

    # 深度列未标定时显示相对百分比 + 代理峰值 Gs；尺寸列显示“数字×数字”
    sizes, depths = [], []
    for row in range(table.rowCount()):
        sizes.append(_cell_text(table, row, 8))
        depths.append(_cell_text(table, row, 9))
    matched = [s for s in sizes if SIZE_PATTERN.search(s)]
    assert matched, sizes
    for d in depths:
        assert "%" in d, depths
        assert "Gs" in d, depths

    # 新列 tooltip 说明口径
    for col in (8, 9):
        assert table.horizontalHeaderItem(col).toolTip()


def test_table_geometry_missing_shows_dash(panel):
    """无 geometry 的热点（geometry 为空字典）显示占位符，不报错。"""
    from app.models.fusion import FusionParams, analyze

    xs, ys, bz, bx = fusion._synthetic_grid()
    xx, yy = np.meshgrid(xs, ys)
    from app.utils.grid_utils import points_to_grid

    grid = points_to_grid(xx.ravel(), yy.ravel(), bz.ravel(), bx.ravel(),
                          z=np.zeros_like(xx.ravel()), source="synthetic")
    result = analyze(grid, FusionParams())
    result.geometry = {}
    panel._apply_result(result)
    assert panel._table.columnCount() == 10
    for row in range(panel._table.rowCount()):
        assert _cell_text(panel._table, row, 8) == "—"
        assert _cell_text(panel._table, row, 9) == "—"


# ==================== 选中同步 / 剖面 ====================


def test_selected_row_updates_3d(loaded):
    assert loaded._table.rowCount() >= 2
    loaded._table.selectRow(1)
    QApplication.processEvents()
    assert loaded._selected_id == 2
    assert loaded._view3d._selected_id == 2
    # 首行默认选中也同步到 3D
    loaded._table.selectRow(0)
    QApplication.processEvents()
    assert loaded._view3d._selected_id == 1


def test_section_profile_matches_grid_row_or_column(loaded):
    """剖面曲线必须等于所选热点固定坐标对应的整行/整列（不调用同一个 helper 自证）。"""
    result = loaded._result
    hotspot = loaded._selected_hotspot()
    assert hotspot is not None
    g = result.grid

    def _check(along_x: bool) -> None:
        if along_x:
            idx = int(np.argmin(np.abs(g.y - hotspot.y_mm)))
            coord = g.x
            exp_bz = result.features.bz_corr[idx, :]
            exp_bx = result.features.bx_corr[idx, :]
            exp_score = result.score[idx, :]
            axis_text = f"Y={g.y[idx]:.1f}mm"
        else:
            idx = int(np.argmin(np.abs(g.x - hotspot.x_mm)))
            coord = g.y
            exp_bz = result.features.bz_corr[:, idx]
            exp_bx = result.features.bx_corr[:, idx]
            exp_score = result.score[:, idx]
            axis_text = f"X={g.x[idx]:.1f}mm"
        assert f"选中 #{hotspot.id}" in loaded._section_info.text()
        assert axis_text in loaded._section_info.text()
        for curve, expected in (
            (loaded._sec_bz_curve_bz, exp_bz),
            (loaded._sec_bz_curve_bx, exp_bx),
            (loaded._sec_score_curve, exp_score),
        ):
            xs, ys = curve.getData()
            np.testing.assert_allclose(xs, coord)
            np.testing.assert_allclose(ys, expected, equal_nan=True)

    _check(True)
    loaded._section_dir.setCurrentIndex(1)
    _check(False)


def test_apply_result_enables_exports_when_3d_fails(loaded, monkeypatch):
    """3D 视图抛异常时, 分析结果仍要落地, 导出按钮必须可用。"""
    def boom(*_args, **_kwargs):
        raise RuntimeError("3D 坏了")

    monkeypatch.setattr(loaded._view3d, "set_result", boom)
    monkeypatch.setattr(loaded._view3d, "set_selected", boom)
    loaded._set_result_enabled(False)
    loaded._apply_result(loaded._result)

    assert loaded._result is not None
    assert loaded._table.rowCount() >= 1
    for btn in (loaded._export_grid_btn, loaded._export_hot_btn,
                loaded._export_png_btn):
        assert btn.isEnabled()


# ==================== 深度标定 ====================

def test_calibration_signal_triggers_stage_b(loaded, tmp_path):
    path = tmp_path / "calibration.json"
    path.write_text(json.dumps(CALIBRATION_JSON), encoding="utf-8")
    assert loaded._view3d.load_calibration(str(path)) is True

    result = loaded._result
    # analyze() 用的是传给它的 FusionParams, 所以标定挂在 result.params 上;
    # result.features.params 是 Stage A 的快照, 按架构不会带标定。
    calibration = result.params.depth_calibration
    assert calibration is not None
    assert calibration.input == "bz_peak_abs_gs"
    assert loaded._depth_cal is not None
    assert loaded._read_params().depth_calibration is not None

    sources = {g.depth_source for g in result.geometry.values()}
    assert "calibrated" in sources
    calibrated = [g for g in result.geometry.values()
                  if g.depth_source == "calibrated" and g.depth_mm_est is not None]
    assert calibrated

    # 表格深度列此时给 mm（标定后估计），结论同步
    depths = [_cell_text(loaded._table, r, 9) for r in range(loaded._table.rowCount())]
    assert any(d.endswith("mm") for d in depths), depths
    assert "标定后估计" in loaded._conclusion_label.text()


def test_clear_calibration_returns_to_relative(loaded, tmp_path):
    path = tmp_path / "calibration.json"
    path.write_text(json.dumps(CALIBRATION_JSON), encoding="utf-8")
    assert loaded._view3d.load_calibration(str(path)) is True
    assert loaded._result.params.depth_calibration is not None

    loaded._view3d.clear_calibration()
    assert loaded._depth_cal is None
    result = loaded._result
    assert result.params.depth_calibration is None
    assert all(g.depth_source == "relative" for g in result.geometry.values())
    depths = [_cell_text(loaded._table, r, 9) for r in range(loaded._table.rowCount())]
    assert all("%" in d and "Gs" in d for d in depths), depths


def test_calibration_while_busy_reruns_after_idle(loaded, tmp_path):
    """分析进行中点标定不能静默丢失：本轮结束（busy 释放）后补跑 Stage B。"""
    path = tmp_path / "calibration.json"
    path.write_text(json.dumps(CALIBRATION_JSON), encoding="utf-8")
    loaded._busy = True
    assert loaded._view3d.load_calibration(str(path)) is True
    # 模拟本轮分析结束
    loaded._busy = False
    QApplication.processEvents()
    assert loaded._result.params.depth_calibration is not None
    assert any(g.depth_source == "calibrated"
               for g in loaded._result.geometry.values())


def test_extrapolated_marked_in_table_and_info(loaded):
    """外推热点：表格深度带 *，3D 信息条给出「注意：…外推」。"""
    result = loaded._result
    key = sorted(result.geometry)[0]
    result.geometry[key] = replace(
        result.geometry[key], depth_source="calibrated",
        depth_mm_est=12.5, extrapolated=True,
        note="超出标定范围, 结果外推不可信")
    loaded._apply_result(result)
    loaded._view3d.refresh(force=True)

    depths = [_cell_text(loaded._table, r, 9)
              for r in range(loaded._table.rowCount())]
    assert any(d.endswith("mm*") for d in depths), depths
    info = loaded._view3d._info_label.text()
    assert "注意" in info
    assert "外推" in info
    assert f"#{key}" in info


# ==================== 缺 BX 的降级 ====================

def test_csv_without_bx_still_renders_3d(panel, tmp_path):
    path = _write_synthetic_csv(tmp_path / "no_bx.csv", with_bx=False)
    assert panel._load_csv_path(path) is True
    result = panel._result
    assert result is not None
    assert panel._table.columnCount() == 10
    assert result.geometry
    assert all(g.depth_basis == "bz" for g in result.geometry.values())
    depths = [_cell_text(panel._table, r, 9) for r in range(panel._table.rowCount())]
    assert all("%" in d and "Gs" in d for d in depths), depths

    panel._view3d.refresh(force=True)
    assert "相对" in panel._view3d._info_label.text()
    assert panel._view3d.scene is not None


# ==================== 文案 / 悬停 ====================

def test_vector_labels_use_b_xz(loaded):
    assert loaded._vector_bar.axis.labelText == "|B_xz| (Gs)"
    assert "|B_xz|" in loaded._vector_plot.titleLabel.text
    metrics = loaded._metrics_label.text()
    assert "BZ+BX" in metrics
    assert "无 BY" in metrics or "没有 BY" in metrics


def test_mag_mode_score_colorbar_uses_b_xz(loaded):
    """矢量幅值模式的 score 热力图色标必须写 |B_xz|（两分量合成，不是 |B|）。"""
    from app.models.fusion import FusionParams, MODE_MAG, analyze

    result = analyze(loaded._grid, FusionParams(mode=MODE_MAG),
                     features=loaded._features)
    loaded._apply_result(result)
    assert loaded._score_bar.axis.labelText == "|B_xz| (Gs)"


def test_quality_text_includes_baseline_absorb(loaded):
    result = loaded._result
    result.warnings.insert(
        0, "热点 #1 异常区占扫描面积 80.0%，3 阶基线可能吸收大范围缺陷，尺寸/深度仅供参考")
    text = loaded._quality_text(result)
    assert "基线可能吸收" in text


def test_nearest_index():
    from app.panels.fusion_panel import _nearest_index

    axis = np.array([0.0, 10.0, 20.0])
    assert _nearest_index(axis, 14.0) == 1
    assert _nearest_index(axis, 6.0) == 1
    assert _nearest_index(axis, 4.0) == 0
    assert _nearest_index(axis, 20.0) == 2
    assert _nearest_index(axis, -5.0) == 0
    assert _nearest_index(axis, 25.0) == 2


# ==================== 蝶形图 Tab ====================


def test_four_tabs_include_butterfly(panel):
    assert panel._tabs.count() == 4
    assert panel._tabs.tabText(0) == "蝶形图"


def test_butterfly_receives_result(loaded):
    data = loaded._butterfly.data
    assert data is not None
    # 合成数据可能没有显著峰，因此不断言段数；只验证中心线来自 grid.y
    if data.wave_row >= 0:
        assert data.wave_y_mm == pytest.approx(
            float(loaded._result.grid.y[data.wave_row]))


def test_table_selection_does_not_change_butterfly(loaded):
    """v2 不再按热点联动：set_selected 只存 id，不重建蝶形数据。"""
    before = loaded._butterfly.data
    loaded._table.selectRow(1)
    QApplication.processEvents()

    assert loaded._butterfly.data is before
    assert loaded._butterfly._selected_id == loaded._result.hotspots[1].id


def test_butterfly_failure_does_not_break_result(loaded, monkeypatch):
    def boom(_result):
        raise RuntimeError("boom")

    monkeypatch.setattr(loaded._butterfly, "set_result", boom)
    loaded._apply_result(loaded._result)  # 不应抛出
    assert loaded._result is not None
    assert loaded._export_hot_btn.isEnabled()


def test_butterfly_selected_still_called_when_set_result_fails(loaded, monkeypatch):
    """set_result 抛错不能吞掉 set_selected：两者必须各自隔离。"""
    def boom(_result):
        raise RuntimeError("boom")

    calls = []
    # 屏蔽表格重建触发的选中同步，只观察 _apply_result 蝶形块自身的调用
    monkeypatch.setattr(loaded, "_update_table", lambda: None)
    monkeypatch.setattr(loaded._butterfly, "set_result", boom)
    monkeypatch.setattr(loaded._butterfly, "set_selected",
                        lambda hid: calls.append(hid))
    loaded._apply_result(loaded._result)  # 不应抛出

    assert calls == [loaded._result.hotspots[0].id]
    assert calls == [loaded._selected_id]
    assert loaded._export_hot_btn.isEnabled()
