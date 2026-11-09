"""蝶形图 v2 模型单元测试：选线、峰检测、分段、局部基准与统一范围。

口径：分段边界是相邻峰中点，不是缺陷边界；测试只验证模型数值，不涉及视图。
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from app.models.fusion_butterfly import (
    ButterflyData,
    _find_peaks,
    build_butterfly,
)


def _stub(bx, bz, *, x=None, y=None, noise_bx=0.5, noise_bz=1.0, k=3.5,
          cells=(), hotspot_id=1):
    """最小鸭子类型：只提供 build_butterfly 实际读取的字段。"""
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
        hotspots=[SimpleNamespace(id=hotspot_id, cells=list(cells))],
    )


def _gaussian(x, center, amplitude, width=2.0):
    return amplitude * np.exp(-0.5 * ((x - center) / width) ** 2)


def _two_peak_grid(ny=4, nx=80, *, noise_std=0.0, seed=0):
    """80 mm 扫描、1 mm 间隔；x=20 与 x=60 两个高斯峰，其余基准为 0。"""
    x = np.arange(nx, dtype=float)
    bx = _gaussian(x, 20.0, 10.0) + _gaussian(x, 60.0, 10.0)
    bx = np.tile(bx, (ny, 1))
    if noise_std:
        rng = np.random.default_rng(seed)
        bx = bx + rng.normal(0.0, noise_std, bx.shape)
    bz = np.zeros_like(bx)
    return x, bx, bz


# ==================== 分段与局部基准 ====================

def test_two_peaks_split_at_midpoints():
    x, bx, bz = _two_peak_grid(ny=3)
    data = build_butterfly(_stub(bx, bz, x=x))

    assert len(data.segments) == 2
    first, second = data.segments
    assert first.index == 1
    assert second.index == 2
    assert first.start_mm == pytest.approx(0.0)
    assert first.end_mm == pytest.approx(40.0, abs=1.0)
    assert second.start_mm == pytest.approx(40.0, abs=1.0)
    assert second.end_mm == pytest.approx(79.0)
    assert first.peak_x_mm == pytest.approx(20.0, abs=1.0)
    assert second.peak_x_mm == pytest.approx(60.0, abs=1.0)


def test_local_baseline_is_first_six_mm_mean():
    x, bx, bz = _two_peak_grid(ny=3)
    data = build_butterfly(_stub(bx, bz, x=x))
    row = data.wave_row

    for segment in data.segments:
        baseline_end = min(segment.start_mm + 6.0, segment.end_mm)
        mask = (x >= segment.start_mm) & (x < baseline_end)
        assert segment.origin_bx == pytest.approx(bx[row, mask].mean())
        # 段首 6 个采样点即基准区间, 相对量均值应为 0
        assert segment.rel_bx[:6].mean() == pytest.approx(0.0, abs=1e-9)
        assert segment.rel_bz[:6].mean() == pytest.approx(0.0, abs=1e-9)


def test_segment_fields_are_consistent():
    x, bx, bz = _two_peak_grid(ny=2)
    data = build_butterfly(_stub(bx, bz, x=x))

    for segment in data.segments:
        assert segment.x_mm.size == segment.rel_bx.size
        assert segment.rel_bz.size == segment.magnitude.size
        np.testing.assert_allclose(
            segment.magnitude,
            np.hypot(segment.rel_bx, segment.rel_bz))
        assert segment.label == (
            f"伤{segment.index}：X = {segment.start_mm:.1f}-"
            f"{segment.end_mm:.1f} mm")


# ==================== 选线 ====================

def test_auto_selects_lowest_baseline_noise_row():
    x = np.arange(80, dtype=float)
    clean = _gaussian(x, 20.0, 10.0) + _gaussian(x, 60.0, 10.0)
    rng = np.random.default_rng(0)
    noisy = clean + rng.normal(0.0, 2.0, x.size)
    bx = np.vstack([noisy, clean])
    bz = np.zeros_like(bx)

    data = build_butterfly(_stub(bx, bz, x=x, y=np.array([0.0, 1.0])))

    assert data.wave_row == 1
    assert data.wave_y_mm == pytest.approx(1.0)
    assert data.auto_selected is True
    assert len(data.segments) == 2


def test_manual_y_overrides_auto():
    x, bx, bz = _two_peak_grid(ny=12)
    data = build_butterfly(_stub(bx, bz, x=x), y_mm=10.0)

    assert data.wave_row == 10
    assert data.wave_y_mm == pytest.approx(10.0)
    assert data.auto_selected is False
    assert len(data.segments) == 2


# ==================== 退化输入 ====================

def test_no_peaks_returns_empty_with_note():
    bx = np.zeros((3, 80))
    bz = np.zeros((3, 80))
    data = build_butterfly(_stub(bx, bz, x=np.arange(80, dtype=float)))

    assert data.segments == []
    assert data.wave_row == -1
    assert "峰" in data.note
    assert data.common_limit == pytest.approx(1.0)
    assert data.color_upper == pytest.approx(1.0)


def test_missing_bx_returns_empty_with_note():
    bx = np.full((3, 80), np.nan)
    bz = np.zeros((3, 80))
    data = build_butterfly(_stub(bx, bz, x=np.arange(80, dtype=float)))

    assert data.segments == []
    assert data.wave_row == -1
    assert "无有效" in data.note


def test_missing_bz_returns_empty_with_note():
    bx = np.zeros((3, 80))
    bz = np.full((3, 80), np.nan)
    data = build_butterfly(_stub(bx, bz, x=np.arange(80, dtype=float)))

    assert data.segments == []
    assert "无有效" in data.note


def test_short_scan_does_not_raise():
    x = np.array([0.0, 1.0, 2.0])
    bx = np.array([[0.0, 10.0, 0.0]])
    bz = np.zeros_like(bx)
    stub = _stub(bx, bz, x=x, y=np.array([0.0]))

    auto = build_butterfly(stub)
    manual = build_butterfly(stub, y_mm=0.0)

    assert isinstance(auto, ButterflyData)
    # 3 点不足以凑够 10 个基准点, 自动选线应放弃而不是抛异常
    assert auto.wave_row == -1
    assert isinstance(manual, ButterflyData)
    assert manual.wave_row == 0


def test_insufficient_baseline_returns_empty_with_note():
    # 间距 7 mm：单段基准区间 [0, 6) 只覆盖 1 个点，不足 2 点
    x = np.arange(0.0, 70.0, 7.0)
    bx = np.array([[0.0, 0.0, 5.0, 10.0, 5.0, 0.0, 0.0, 0.0, 0.0, 0.0]])
    bz = np.zeros_like(bx)

    # 峰阈值放宽, 让本用例只考察"基准点不足"这一条路径
    data = build_butterfly(
        _stub(bx, bz, x=x, y=np.array([0.0])), y_mm=0.0,
        min_peak_height_sigma=1.0, min_peak_prominence_sigma=0.5)

    assert data.segments == []
    assert "基准" in data.note
    assert "伤1" in data.note


# ==================== 统一范围与半径 ====================

def test_common_limit_and_color_upper():
    x, bx, bz = _two_peak_grid(ny=3)
    data = build_butterfly(_stub(bx, bz, x=x))

    max_abs = max(
        max(np.max(np.abs(s.rel_bx)), np.max(np.abs(s.rel_bz)))
        for s in data.segments)
    max_mag = max(np.max(s.magnitude) for s in data.segments)

    assert data.common_limit == pytest.approx(1.1 * max_abs)
    assert data.color_upper == pytest.approx(max_mag)


def test_radius_uses_larger_noise_scale():
    data = build_butterfly(
        _stub(np.zeros((3, 80)), np.zeros((3, 80)),
              x=np.arange(80, dtype=float),
              noise_bx=0.5, noise_bz=1.25, k=3.5))

    assert data.k == pytest.approx(3.5)
    assert data.radius == pytest.approx(3.5 * 1.25)


# ==================== 峰检测与段数上限 ====================

def test_find_peaks_min_distance_and_ascending_order():
    score = np.array(
        [0, 5, 0, 4, 0, 0, 0, 6, 0, 0, 0, 0, 0, 0, 0], dtype=float)
    indices, heights = _find_peaks(
        score, min_dist=5, min_height=1.0, min_prom=0.5, max_count=10)

    np.testing.assert_array_equal(indices, [1, 7])
    np.testing.assert_allclose(heights, [5.0, 6.0])


def test_find_peaks_max_count_keeps_tallest():
    score = np.array(
        [0, 5, 0, 4, 0, 0, 0, 6, 0, 0, 0, 0, 0, 0, 0], dtype=float)
    indices, _ = _find_peaks(
        score, min_dist=1, min_height=1.0, min_prom=0.5, max_count=1)

    np.testing.assert_array_equal(indices, [7])


def test_max_segments_caps_number_of_segments():
    x = np.arange(120, dtype=float)
    bx = (_gaussian(x, 20.0, 8.0) + _gaussian(x, 60.0, 10.0)
          + _gaussian(x, 100.0, 12.0))
    bx = np.tile(bx, (2, 1))
    bz = np.zeros_like(bx)

    data = build_butterfly(
        _stub(bx, bz, x=x), max_segments=2,
        min_peak_height_sigma=1.0, min_peak_prominence_sigma=0.5)

    assert len(data.segments) == 2
    # 只保留最高的两个峰(x=100 与 x=60), 仍按 X 升序排列
    peaks = [segment.peak_x_mm for segment in data.segments]
    assert peaks[0] == pytest.approx(60.0, abs=1.0)
    assert peaks[1] == pytest.approx(100.0, abs=1.0)


# ==================== 文案 ====================

def test_note_states_centerline_rule_and_caveats():
    x, bx, bz = _two_peak_grid(ny=2)
    auto = build_butterfly(_stub(bx, bz, x=x))
    manual = build_butterfly(_stub(bx, bz, x=x), y_mm=1.0)

    assert "Y = " in auto.note and "自动" in auto.note
    assert "Y = " in manual.note and "手动" in manual.note
    for data in (auto, manual):
        assert "中点" in data.note      # 分段边界口径
        assert "定性" in data.note      # 环只能定性参考
        assert "不闭合" in data.note    # 沿 Y 扫描的几何限制
