"""fusion_geometry 单元测试: 质心/主轴/等效长宽/半峰宽/深度指数/标定/剖面。

测试数据全部人工构造(两个 30° 斜置椭圆热点), 不依赖真实扫描 CSV。
"""

import json
import math
from types import SimpleNamespace

import numpy as np
import pytest

from app.models.fusion_geometry import (
    DepthCalibration,
    compute_geometry,
    profiles_at,
)
from app.utils.grid_utils import grid_from_arrays

DX = 1.0
DY = 1.0


def _grid_axes(nx, ny):
    return np.arange(nx, dtype=np.float64) * DX, np.arange(ny, dtype=np.float64) * DY


def _ellipse(nx, ny, cx, cy, a, b, angle_deg):
    """返回 (椭圆内格子列表, 归一化半径平方网格); a/b 为长/短半轴(mm)。"""
    gx, gy = _grid_axes(nx, ny)
    xx, yy = np.meshgrid(gx, gy)
    th = math.radians(angle_deg)
    u = ((xx - cx) * math.cos(th) + (yy - cy) * math.sin(th)) / a
    v = (-(xx - cx) * math.sin(th) + (yy - cy) * math.cos(th)) / b
    r2 = u * u + v * v
    rows, cols = np.nonzero(r2 <= 1.0)
    cells = [(int(r), int(c)) for r, c in zip(rows, cols)]
    return cells, r2


def _fake_result(nx=60, ny=40, peaks=(7.95, 2.05), threshold=1.5):
    """手工构造 GridData + 两个 30° 斜置椭圆热点; bz 峰值即 peaks 里的数值。

    score = 1 + 权重(椭圆内 (1-r²) 剖面), 背景 bz=0.035 → 全图 |BZ| 中位数 0.035。
    """
    gx, gy = _grid_axes(nx, ny)
    bz = np.full((ny, nx), 0.035)
    bx = np.zeros((ny, nx))
    score = np.ones((ny, nx))
    hotspots = []
    shapes = (((20.0, 20.0), 30.0, 10.0, 6.0), ((45.0, 20.0), 30.0, 10.0, 6.0))
    for i, (center, angle, a, b) in enumerate(shapes):
        peak = float(peaks[i])
        cells, r2 = _ellipse(nx, ny, center[0], center[1], a, b, angle)
        prof = np.clip(1.0 - r2, 0.0, None)
        rows = np.array([c[0] for c in cells], dtype=np.int64)
        cols = np.array([c[1] for c in cells], dtype=np.int64)
        bz[rows, cols] = 0.035 + (peak - 0.035) * prof[rows, cols]
        score[rows, cols] = 1.0 + (peak - 1.0) * prof[rows, cols]
        hotspots.append(SimpleNamespace(
            id=i + 1, cells=cells, area_mm2=float(len(cells)) * DX * DY,
            peak_score=peak, x_mm=center[0], y_mm=center[1],
        ))

    grid = grid_from_arrays(gx, gy, bz, bx, source="fake")
    features = SimpleNamespace(
        bz_corr=bz, bx_corr=bx, mag=np.hypot(bz, bx),
        valid_bz=np.isfinite(bz), valid_bx=np.isfinite(bx),
    )
    return SimpleNamespace(
        grid=grid, features=features, score=score,
        threshold=threshold, hotspots=hotspots,
    )


def _angle_diff(a, b):
    """主轴角度差(按 ±180° 等价处理)。"""
    return abs((a - b + 90.0) % 180.0 - 90.0)


def test_geometry_centroid_angle_length_width():
    res = _fake_result()
    geo = compute_geometry(res)
    h = geo[1]

    # 质心: 加权后应落在构造中心附近(≤1 格)
    assert abs(h.cx_mm - 20.0) <= DX
    assert abs(h.cy_mm - 20.0) <= DY
    # 主轴角度: 构造 30°, 误差 ≤5°
    assert _angle_diff(h.angle_deg, 30.0) <= 5.0
    # 等效长宽: 构造 20×12 mm(2a, 2b), 误差 ≤20%
    assert abs(h.length_mm - 20.0) / 20.0 <= 0.2
    assert abs(h.width_mm - 12.0) / 12.0 <= 0.2
    assert h.length_mm > h.width_mm
    assert h.aspect == pytest.approx(h.length_mm / h.width_mm, rel=1e-6)
    # 等效直径 = 2√(area/π); 面积比 = 面积/扫描区面积
    area = float(len(res.hotspots[0].cells)) * DX * DY
    assert h.equiv_diam_mm == pytest.approx(2.0 * math.sqrt(area / math.pi), rel=1e-6)
    assert h.area_ratio == pytest.approx(area / (60.0 * 40.0), rel=1e-6)
    # 半峰宽: 剖面 score=1+6.95(1-r²), 半高 4.725 → 长轴 13.6 / 短轴 8.2 mm
    assert h.fwhm_long_mm == pytest.approx(13.6, rel=0.1)
    assert h.fwhm_short_mm == pytest.approx(8.2, rel=0.1)
    assert h.fwhm_long_mm > h.fwhm_short_mm
    assert h.fwhm_long_mm < h.length_mm


def test_depth_index_not_saturated():
    res = _fake_result()
    geo = compute_geometry(res)
    strong, weak = geo[1], geo[2]

    assert strong.depth_basis == "bz"
    assert strong.peak_proxy_gs == pytest.approx(7.95, rel=0.01)
    assert weak.peak_proxy_gs == pytest.approx(2.05, rel=0.01)
    # 最强热点 1.0, 次强按峰值比例 (2.05-0.035)/(7.95-0.035) ≈ 0.26, 不饱和
    assert strong.depth_index == pytest.approx(1.0, abs=1e-6)
    assert weak.depth_index == pytest.approx(0.26, abs=0.02)
    # 未标定: 只有相对指数, 没有 mm 估计
    assert strong.depth_mm_est is None
    assert strong.depth_source == "relative"
    assert strong.extrapolated is False


def test_single_hotspot_depth_index_is_one():
    res = _fake_result()
    res.hotspots = res.hotspots[:1]
    geo = compute_geometry(res)
    assert list(geo) == [1]
    assert geo[1].depth_index == pytest.approx(1.0, abs=1e-6)
    assert geo[1].depth_source == "relative"


def test_infinite_threshold_uses_median_baseline():
    # 无动态范围时 threshold 为 inf: 权重退回 nanmedian(score), 不崩溃
    res = _fake_result(threshold=float("inf"))
    geo = compute_geometry(res)
    h = geo[1]
    assert np.isfinite(h.cx_mm) and np.isfinite(h.cy_mm)
    assert h.length_mm > 0 and h.width_mm > 0
    assert abs(h.length_mm - 20.0) / 20.0 <= 0.2


def test_calibration_json_roundtrip_and_models(tmp_path):
    raw = {
        "version": 1,
        "model": "linear",
        "input": "bz_peak_abs_gs",
        "coefficients": {"a": 2.0, "b": 1.0, "c": 1.0},
        "depth_unit": "mm",
        "fit_r2": 0.93,
        "n_samples": 12,
        "range": [0.0, 8.0],
        "source": "标定样件说明",
        "date": "2026-10-31",
        "unknown_field": {"ignored": True},
    }
    path = tmp_path / "fusion_depth_calibration.json"
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

    cal = DepthCalibration.from_json(path)
    assert cal.model == "linear"
    assert cal.input == "bz_peak_abs_gs"
    assert cal.a == pytest.approx(2.0)
    assert cal.b == pytest.approx(1.0)
    assert cal.c == pytest.approx(1.0)
    assert cal.depth_unit == "mm"
    assert cal.fit_r2 == pytest.approx(0.93)
    assert cal.n_samples == 12
    assert cal.range == (0.0, 8.0)
    assert cal.source == "标定样件说明"
    assert cal.date == "2026-10-31"
    assert cal.apply(3.0) == pytest.approx(7.0)
    assert cal.in_range(3.0) is True
    assert cal.in_range(9.0) is False
    assert "linear" in cal.describe() and "范围" in cal.describe()

    # 三种模型
    log_cal = DepthCalibration(model="log", input="bz_peak_abs_gs", a=1.5, b=0.5)
    assert log_cal.apply(math.e ** 2) == pytest.approx(3.5)
    pow_cal = DepthCalibration(model="power", input="mag_peak_gs", a=1.0, b=0.0, c=2.0)
    assert pow_cal.apply(2.0) == pytest.approx(4.0)
    # 结果截断到 >=0
    assert DepthCalibration(model="linear", input="bz_peak_abs_gs", a=-1.0).apply(5.0) == 0.0


@pytest.mark.parametrize("bad", [
    {"version": 2, "model": "linear", "input": "bz_peak_abs_gs",
     "coefficients": {"a": 1.0, "b": 0.0}},
    {"version": 1, "model": "quadratic", "input": "bz_peak_abs_gs",
     "coefficients": {"a": 1.0, "b": 0.0}},
    {"version": 1, "model": "linear", "input": "pex", "coefficients": {"a": 1.0, "b": 0.0}},
    {"version": 1, "model": "linear", "input": "bz_peak_abs_gs",
     "coefficients": {"a": float("nan"), "b": 0.0}},
    {"version": 1, "model": "linear", "input": "bz_peak_abs_gs", "coefficients": {}},
])
def test_calibration_json_rejects_bad_file(tmp_path, bad):
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError):
        DepthCalibration.from_json(path)


def test_calibration_json_rejects_broken_json(tmp_path):
    broken = tmp_path / "broken.json"
    broken.write_text("{ not json", encoding="utf-8")
    with pytest.raises(ValueError):
        DepthCalibration.from_json(broken)


def test_calibration_json_depth_unit_must_be_mm(tmp_path):
    """depth_unit 只接受 mm（缺省为 mm），其他单位直接拒绝，避免 mm/inch 混淆。"""
    base = {
        "version": 1, "model": "linear", "input": "bz_peak_abs_gs",
        "coefficients": {"a": 1.0, "b": 0.0},
    }
    ok = tmp_path / "no_unit.json"
    ok.write_text(json.dumps(base), encoding="utf-8")
    assert DepthCalibration.from_json(ok).depth_unit == "mm"

    bad = tmp_path / "inch.json"
    bad.write_text(json.dumps({**base, "depth_unit": "inch"}), encoding="utf-8")
    with pytest.raises(ValueError, match="depth_unit"):
        DepthCalibration.from_json(bad)


def test_fwhm_weak_hotspot_not_erased_by_stronger_neighbor_same_row():
    """同一行两个热点: 弱热点的半峰基准取自己的质心峰值，不被邻居峰值抬高。"""
    nx, ny = 61, 41
    xx, yy = np.meshgrid(np.arange(nx, dtype=np.float64),
                         np.arange(ny, dtype=np.float64))
    score = np.ones((ny, nx), dtype=np.float64)
    bz = np.zeros((ny, nx), dtype=np.float64)
    centers = ((20.0, 8.0), (45.0, 3.0))   # (cx, 峰值增量)
    sigma = 2.0
    for cx, amp in centers:
        gauss = np.exp(-((xx - cx) ** 2 + (yy - 20.0) ** 2) / (2.0 * sigma ** 2))
        score += amp * gauss
        bz += amp * gauss

    hotspots = []
    for hid, (cx, _amp) in enumerate(centers, start=1):
        cells = [(r, c) for r in range(ny) for c in range(nx)
                 if abs(c - cx) <= 4 and abs(r - 20.0) <= 1]
        hotspots.append(SimpleNamespace(
            id=hid, cells=cells, area_mm2=float(len(cells)),
            peak_score=float(score[20, int(cx)]),
            x_mm=cx, y_mm=20.0))
    grid = grid_from_arrays(
        np.arange(nx, dtype=np.float64), np.arange(ny, dtype=np.float64),
        bz, np.zeros_like(bz), source="same_row")
    features = SimpleNamespace(
        bz_corr=bz, bx_corr=np.zeros_like(bz), mag=np.abs(bz),
        valid_bz=np.isfinite(bz), valid_bx=np.isfinite(bz))
    res = SimpleNamespace(grid=grid, features=features, score=score,
                          threshold=1.5, hotspots=hotspots)

    geo = compute_geometry(res)
    # 弱热点(中心 4)自身半高 2.75 → 宽约 4.15mm; 旧实现取整行 nanmax(9) → 半高 5.25 → None
    weak = geo[2]
    assert weak.fwhm_long_mm is not None
    assert weak.fwhm_long_mm == pytest.approx(4.15, rel=0.2)
    assert weak.fwhm_short_mm is not None
    assert geo[1].fwhm_long_mm is not None


def test_calibration_out_of_range_and_mismatch():
    res = _fake_result()
    # 范围 0–3 mm: 7.95 越界(外推), 2.05 在范围内
    cal = DepthCalibration(
        model="linear", input="bz_peak_abs_gs", a=0.5, b=0.0, range=(0.0, 3.0))
    geo = compute_geometry(res, cal)
    strong, weak = geo[1], geo[2]
    assert strong.depth_source == "calibrated"
    assert strong.depth_mm_est == pytest.approx(0.5 * 7.95, rel=0.01)
    assert strong.extrapolated is True
    assert "外推" in strong.note
    assert weak.depth_source == "calibrated"
    assert weak.depth_mm_est == pytest.approx(0.5 * 2.05, rel=0.01)
    assert weak.extrapolated is False
    # 相对指数仍保留, 便于表格同时显示
    assert strong.depth_index == pytest.approx(1.0, abs=1e-6)

    # 标定输入与热点实际代理量不一致: 不套用, 退回相对模式
    cal_mag = DepthCalibration(
        model="linear", input="mag_peak_gs", a=0.5, b=0.0, range=(0.0, 3.0))
    geo2 = compute_geometry(res, cal_mag)
    for h in geo2.values():
        assert h.depth_mm_est is None
        assert h.depth_source == "relative"
        assert h.note == "标定输入不匹配"


def test_profiles_at_matches_grid_rows():
    res = _fake_result()
    bz_before = res.features.bz_corr.copy()
    score_before = res.score.copy()

    coord, bz, bx, score = profiles_at(res, along_x=True, fixed_mm=20.0)
    ri = int(np.argmin(np.abs(res.grid.y - 20.0)))
    assert np.allclose(coord, res.grid.x)
    assert np.allclose(bz, res.features.bz_corr[ri, :])
    assert np.allclose(bx, res.features.bx_corr[ri, :])
    assert np.allclose(score, res.score[ri, :])

    coord_y, bz_y, _, score_y = profiles_at(res, along_x=False, fixed_mm=20.0)
    ci = int(np.argmin(np.abs(res.grid.x - 20.0)))
    assert np.allclose(coord_y, res.grid.y)
    assert np.allclose(bz_y, res.features.bz_corr[:, ci])
    assert np.allclose(score_y, res.score[:, ci])

    # 非整格位置取最近索引
    _, bz_near, _, _ = profiles_at(res, along_x=True, fixed_mm=20.4)
    assert np.allclose(bz_near, res.features.bz_corr[20, :])

    # 返回值与输入数组互不影响
    _, bz_mut, _, score_mut = profiles_at(res, along_x=True, fixed_mm=20.0)
    bz_mut[:] = -1.0
    score_mut[:] = -1.0
    assert np.allclose(res.features.bz_corr, bz_before)
    assert np.allclose(res.score, score_before)


def test_profiles_at_index_axis_differs_from_coord_axis():
    """非方形 + 非等步长网格: 索引轴和坐标轴不是同一根。

    bz/score 形状是 (len(y), len(x)):
      - along_x=True（固定 Y）：行索引取自 y，返回坐标是 x；
      - along_x=False（固定 X）：列索引取自 x，返回坐标是 y。
    两根轴的长度/步长不同时（x 步长 0.5、y 步长 1.0），混用会越界或取错行列。
    """
    x = np.arange(160, dtype=np.float64) * 0.5   # 0..79.5
    y = np.arange(61, dtype=np.float64) * 1.0    # 0..60
    cols = np.arange(160, dtype=np.float64)[None, :]
    rows = np.arange(61, dtype=np.float64)[:, None]
    bz = rows * 1000.0 + cols                     # 值编码 (行, 列)
    bx = bz + 0.5
    score = bz * 2.0
    grid = grid_from_arrays(x, y, bz, bx, source="non_square")
    res = SimpleNamespace(
        grid=grid,
        features=SimpleNamespace(bz_corr=bz, bx_corr=bx),
        score=score,
    )

    # 固定 Y=55 → 行 55；坐标数组必须是 x
    coord, prof_bz, prof_bx, prof_score = profiles_at(
        res, along_x=True, fixed_mm=55.0)
    np.testing.assert_allclose(coord, x)
    np.testing.assert_allclose(prof_bz, bz[55, :])
    np.testing.assert_allclose(prof_bx, bx[55, :])
    np.testing.assert_allclose(prof_score, score[55, :])

    # 固定 X=7.0 → 列 14（0.5 步长）；坐标数组必须是 y
    coord_y, bz_y, bx_y, score_y = profiles_at(
        res, along_x=False, fixed_mm=7.0)
    np.testing.assert_allclose(coord_y, y)
    np.testing.assert_allclose(bz_y, bz[:, 14])
    np.testing.assert_allclose(bx_y, bx[:, 14])
    np.testing.assert_allclose(score_y, score[:, 14])

    # 非有限 fixed：退回索引轴中点（行 30），坐标仍是 x
    coord_mid, bz_mid, _, _ = profiles_at(res, along_x=True, fixed_mm=float("nan"))
    np.testing.assert_allclose(coord_mid, x)
    np.testing.assert_allclose(bz_mid, bz[30, :])
