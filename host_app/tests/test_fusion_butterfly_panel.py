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
