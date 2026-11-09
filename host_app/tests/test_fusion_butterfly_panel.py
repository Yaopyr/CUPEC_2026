"""蝶形图视图测试（v2：每段缺陷一张子图；离屏，不依赖 OpenGL）。

视图对 result 只做鸭子类型访问，桩对象只提供 build_butterfly 实际读取的字段。
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from app.panels.fusion_butterfly import FusionButterflyView


def _gaussian(x, center, amplitude, width=2.0):
    return amplitude * np.exp(-0.5 * ((x - center) / width) ** 2)


def _stub(bx, bz, *, x=None, y=None, noise_bx=0.5, noise_bz=1.0, k=3.5):
    """与模型测试同构的最小结果对象（各测试文件自带，避免跨文件导入）。"""
    bx = np.asarray(bx, dtype=float)
    bz = np.asarray(bz, dtype=float)
    if bx.ndim == 1:
        bx = bx[None, :]
    if bz.ndim == 1:
        bz = bz[None, :]
    ny, nx = bz.shape
    if x is None:
        x = np.arange(nx, dtype=float)
    if y is None:
        y = np.arange(ny, dtype=float)
    return SimpleNamespace(
        grid=SimpleNamespace(x=np.asarray(x, dtype=float),
                             y=np.asarray(y, dtype=float)),
        features=SimpleNamespace(
            bx_corr=bx, bz_corr=bz,
            noise_bx=noise_bx, noise_bz=noise_bz),
        params=SimpleNamespace(threshold_k=k),
        hotspots=[SimpleNamespace(id=1, cells=[])],
    )


def _two_peak_result(ny: int = 12):
    """80 mm 扫描、x=20 与 x=60 两个高斯峰 → 2 段。"""
    x = np.arange(80, dtype=float)
    row = _gaussian(x, 20.0, 10.0) + _gaussian(x, 60.0, 10.0)
    bx = np.tile(row, (ny, 1))
    bz = np.zeros_like(bx)
    return _stub(bx, bz, x=x)


def _multi_peak_result(n: int = 4, ny: int = 12):
    """n 个等间距峰 → n 段，用于验证多行布局下各子图范围仍一致。"""
    x = np.arange(80, dtype=float)
    row = sum(_gaussian(x, center, 10.0)
              for center in np.linspace(10.0, 70.0, n))
    bx = np.tile(row, (ny, 1))
    bz = np.zeros_like(bx)
    return _stub(bx, bz, x=x)


@pytest.fixture()
def view(qapp):
    widget = FusionButterflyView()
    yield widget
    widget.deleteLater()


def test_one_subplot_per_segment(view):
    view.set_result(_two_peak_result())

    assert view.data is not None
    assert len(view.data.segments) == 2
    assert len(view._plots) == 2


def test_axis_labels_and_aspect(view):
    view.set_result(_two_peak_result())

    limit = view.data.common_limit
    for plot in view._plots:
        assert plot.getAxis("bottom").labelText == "Bx0（Gs）"
        assert plot.getAxis("left").labelText == "Bz0（Gs）"
        assert plot.getViewBox().state["aspectLocked"]
        # 等比例锁定后可见范围必须仍是 ±common_limit（容差 2%），
        # 否则同一尺寸的环在不同子图里视觉大小不同。
        x_range, y_range = plot.getViewBox().viewRange()
        assert x_range == pytest.approx([-limit, limit], rel=0.02)
        assert y_range == pytest.approx([-limit, limit], rel=0.02)
    ranges = [plot.getViewBox().viewRange() for plot in view._plots]
    for rng in ranges[1:]:
        np.testing.assert_allclose(rng, ranges[0], rtol=1e-9)


def test_all_subplots_share_same_range(view):
    """4 段 → 2 行 3 列（含跨行色标），各子图可见范围仍完全一致。"""
    view.set_result(_multi_peak_result(4))

    assert len(view.data.segments) == 4
    assert len(view._plots) == 4
    limit = view.data.common_limit
    ranges = [plot.getViewBox().viewRange() for plot in view._plots]
    for x_range, y_range in ranges:
        assert x_range == pytest.approx([-limit, limit], rel=0.02)
        assert y_range == pytest.approx([-limit, limit], rel=0.02)
    for rng in ranges[1:]:
        np.testing.assert_allclose(rng, ranges[0], rtol=1e-9)


def test_start_end_markers_exist(view):
    view.set_result(_two_peak_result())
    n = len(view.data.segments)

    assert len(view._start_items) == n
    assert len(view._end_items) == n
    assert len(view._start_texts) == n
    assert len(view._end_texts) == n
    assert view._start_items[0].opts["symbol"] == "o"
    assert view._end_items[0].opts["symbol"] == "s"
    assert "起点" in view._start_texts[0].textItem.toPlainText()
    assert "终点" in view._end_texts[0].textItem.toPlainText()

    # 标记坐标必须落在段首/段尾的有限采样点上
    segment = view.data.segments[0]
    finite = np.isfinite(segment.rel_bx) & np.isfinite(segment.rel_bz)
    idx = np.flatnonzero(finite)
    start = (segment.rel_bx[idx[0]], segment.rel_bz[idx[0]])
    end = (segment.rel_bx[idx[-1]], segment.rel_bz[idx[-1]])
    for item, expected in ((view._start_items[0], start),
                           (view._end_items[0], end)):
        xs, ys = item.getData()
        np.testing.assert_allclose(xs, [expected[0]])
        np.testing.assert_allclose(ys, [expected[1]])


def test_circle_hidden_by_default(view):
    view.set_result(_two_peak_result())

    assert view._circle_cb.isChecked() is False
    assert len(view._circle_items) == len(view.data.segments)
    assert all(not item.isVisible() for item in view._circle_items)


def test_circle_toggle_shows_radius(view):
    view.set_result(_two_peak_result())
    assert view.data.radius > 0

    view._circle_cb.setChecked(True)

    assert all(item.isVisible() for item in view._circle_items)
    for item in view._circle_items:
        xs, _ys = item.getData()
        assert float(np.max(np.abs(xs))) == pytest.approx(
            view.data.radius, rel=1e-6)


def test_manual_y_switches_row(view):
    view.set_result(_two_peak_result())

    view._mode_combo.setCurrentIndex(1)
    view._y_spin.setValue(10.0)

    assert view.data.wave_row == 10
    assert view.data.wave_y_mm == pytest.approx(10.0)
    assert view.data.auto_selected is False


def test_no_segments_shows_note(view):
    bx = np.zeros((3, 80))
    bz = np.zeros((3, 80))
    view.set_result(_stub(bx, bz, x=np.arange(80, dtype=float)))

    assert view.data is not None
    assert view.data.segments == []
    assert view._plots == []
    text = view._info_label.text()
    # 自动选线失败时 note 是「未找到同时包含显著峰与稳定基准的扫描线…」，
    # 这里只锁定「无显著峰」这一关键结论，避免复述整段文案。
    assert "无显著峰" in text
    assert view.data.note in text
    assert "nan" not in text.lower()


def test_set_selected_is_noop(view):
    view.set_result(_two_peak_result())
    before = view.data

    view.set_selected(1)  # v2 不按热点联动，不得抛异常、不得重绘

    assert view.data is before
    assert view._selected_id == 1
