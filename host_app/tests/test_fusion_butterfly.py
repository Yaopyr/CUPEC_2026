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
    # 抽稀后三轴仍按同一组索引, 且末点保留
    assert curve.axis_mm.size == curve.bx.size == curve.bz.size
    assert curve.axis_mm[-1] == pytest.approx(999.0)


def test_outside_count_uses_all_points():
    # 8 行 × 3 列, max_curves=3 时只绘制第 0/3/6 行; 离群点放在未绘制的第 4 行,
    # 若 n_outside 只统计绘制出的曲线, 这里会得到 0。
    bx = np.zeros((8, 3))
    bz = np.zeros((8, 3))
    bz[4, 1] = 10.0
    data = build_butterfly(
        _stub(bx, bz, noise_bx=1.0, noise_bz=1.0, k=2.0),
        max_curves=3, max_points=2)
    assert data.radius == pytest.approx(2.0)
    assert 4.0 not in [c.coord_mm for c in data.curves]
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


def test_note_does_not_repeat_numeric_summary():
    """note 只留方向/定性/半径提示, 数值口径由视图信息条单独展示。"""
    data = build_butterfly(_stub(np.zeros((4, 5)), np.zeros((4, 5))))
    assert "BX0=" not in data.note
    assert "共" not in data.note
