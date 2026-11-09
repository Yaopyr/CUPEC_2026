"""蝶形图 v2 模型单元测试：选线、峰检测、分段、局部基准与统一范围。

口径：分段边界是相邻峰中点，不是缺陷边界；测试只验证模型数值，不涉及视图。
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from app.models.fusion_butterfly import (
    ButterflyData,
    _COMMON_NOTE,
    _find_peaks,
    _movmean_nan,
    _prominence,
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
    x, _, _ = _two_peak_grid(ny=3)
    # 基准恒为 3.0 Gs, 便于用独立常量断言局部基准的取值
    bx = np.tile(
        3.0 + _gaussian(x, 20.0, 10.0) + _gaussian(x, 60.0, 10.0), (3, 1))
    bz = np.zeros_like(bx)
    data = build_butterfly(_stub(bx, bz, x=x))

    assert len(data.segments) == 2
    for segment in data.segments:
        assert segment.origin_bx == pytest.approx(3.0, abs=1e-6)
        assert segment.origin_bz == pytest.approx(0.0, abs=1e-9)
        # 段首 6 mm 即基准区间, 相对量应全为 0
        np.testing.assert_allclose(segment.rel_bx[:6], 0.0, atol=1e-6)
        np.testing.assert_allclose(segment.rel_bz[:6], 0.0, atol=1e-9)


def test_segment_fields_are_consistent():
    x, bx, bz = _two_peak_grid(ny=2)
    data = build_butterfly(_stub(bx, bz, x=x))

    for segment in data.segments:
        assert segment.x_mm.size == segment.rel_bx.size
        assert segment.rel_bz.size == segment.magnitude.size
        np.testing.assert_allclose(
            segment.magnitude,
            np.hypot(segment.rel_bx, segment.rel_bz))

    first, second = data.segments
    assert "伤1" in first.label
    assert "0.0" in first.label
    assert "40.0" in first.label
    assert "伤2" in second.label
    assert "40.0" in second.label
    assert "79.0" in second.label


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
    assert data.auto_selected is True      # 请求自动, 失败也不回退成手动
    assert "峰" in data.note
    assert data.common_limit == pytest.approx(1.0)
    assert data.color_upper == pytest.approx(1.0)


def test_missing_bx_returns_empty_with_note():
    bx = np.full((3, 80), np.nan)
    bz = np.zeros((3, 80))
    data = build_butterfly(_stub(bx, bz, x=np.arange(80, dtype=float)))

    assert data.segments == []
    assert data.wave_row == -1
    assert data.auto_selected is True
    assert "无有效" in data.note


def test_missing_bz_returns_empty_with_note():
    bx = np.zeros((3, 80))
    bz = np.full((3, 80), np.nan)
    data = build_butterfly(_stub(bx, bz, x=np.arange(80, dtype=float)))

    assert data.segments == []
    assert data.auto_selected is True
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
    assert auto.auto_selected is True
    assert isinstance(manual, ButterflyData)
    assert manual.wave_row == 0
    assert manual.auto_selected is False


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
    assert data.auto_selected is False
    assert "基准" in data.note
    assert "伤1" in data.note


# ==================== 统一范围与半径 ====================

def test_common_limit_and_color_upper():
    x, bx, bz = _two_peak_grid(ny=3)
    data = build_butterfly(_stub(bx, bz, x=x))

    # 两个峰幅值均为 10 Gs、基准为 0 → 独立期望值
    assert data.common_limit == pytest.approx(1.1 * 10.0)
    assert data.color_upper == pytest.approx(10.0)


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


def test_find_peaks_prominence_filters_shoulder():
    # 高峰(10)旁的矮峰(6)突出度只有 6, 阈值 7 应把它滤掉
    score = np.array([0.0, 10.0, 0.0, 0.0, 6.0, 0.0])
    indices, _ = _find_peaks(
        score, min_dist=1, min_height=1.0, min_prom=7.0, max_count=10)

    np.testing.assert_array_equal(indices, [1])


@pytest.mark.parametrize("score, peak_index", [
    (np.array([0.0, 5.0, np.nan, 0.0, 0.0, 0.0]), 1),
    (np.array([0.0, 0.0, np.nan, 5.0, 0.0, 0.0]), 3),
])
def test_find_peaks_keeps_peak_adjacent_to_nan(score, peak_index):
    """NaN 不是"更高点": 峰紧邻 NaN 时仍应被检出, 突出度为正。"""
    indices, heights = _find_peaks(
        score, min_dist=1, min_height=1.0, min_prom=1.0, max_count=10)

    np.testing.assert_array_equal(indices, [peak_index])
    np.testing.assert_allclose(heights, [5.0])
    # 两侧各走到端点, 最低值均为 0
    assert _prominence(score, peak_index) == pytest.approx(5.0)


def test_movmean_nan_uses_valid_values_only():
    # 窗口 3、居中、边界收缩; NaN 不计入分母
    values = np.array([1.0, 2.0, np.nan, 4.0, 5.0])
    smoothed = _movmean_nan(values, 3)

    np.testing.assert_allclose(smoothed, [1.5, 1.5, 3.0, 4.5, 4.5])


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

def test_note_states_segmentation_rule_and_caveats():
    x, bx, bz = _two_peak_grid(ny=2)
    auto = build_butterfly(_stub(bx, bz, x=x))
    manual = build_butterfly(_stub(bx, bz, x=x), y_mm=1.0)

    for data in (auto, manual):
        # 中心线 Y 由视图信息条展示，note 不再重复（避免两处文案不一致）
        assert "中心线" not in data.note
        assert "段首" in data.note      # 每段局部基准
        assert _COMMON_NOTE in data.note
        assert "中点" in data.note      # 分段边界口径
        assert "定性" in data.note      # 环只能定性参考
        assert "不闭合" in data.note    # 沿 Y 扫描的几何限制
