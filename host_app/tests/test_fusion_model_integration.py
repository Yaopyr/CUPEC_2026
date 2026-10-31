"""融合模型集成测试: 几何挂接、CSV 新列、深度标定、大范围警告、结论口径。

测试数据复用 fusion._synthetic_grid 的固定合成场(两个缺陷 + 噪声 + NaN 洞),
不依赖真实扫描 CSV。
"""

from dataclasses import replace

import numpy as np
import pytest

from app.models import fusion, fusion_geometry
from app.models.fusion_geometry import DepthCalibration, HotspotGeometry
from app.utils.csv_io import read_csv_columns
from app.utils.grid_utils import points_to_grid

# 旧热点表头(顺序必须保持不变, 新列只允许追加在末尾)
OLD_HOT_HEADER = [
    "id", "x_mm", "y_mm", "peak_score", "area_mm2",
    "bbox_x0", "bbox_y0", "bbox_w", "bbox_h",
    "bz_peak_Gs", "bx_peak_Gs", "z_bz", "z_bx",
    "contrib_bz", "contrib_bx", "channel_hint", "available",
    "theta_deg", "n_cells", "merged_count",
    "mode", "k", "threshold", "baseline", "order", "smooth", "min_area_mm2", "edge_mm",
]
NEW_HOT_COLUMNS = [
    "cx_mm", "cy_mm", "angle_deg", "length_mm", "width_mm", "aspect",
    "fwhm_long_mm", "fwhm_short_mm", "area_ratio", "depth_index",
    "depth_mm_est", "depth_basis", "depth_source", "extrapolated",
]


def _analyze_synthetic(**params):
    """合成网格 → analyze; params 透传给 FusionParams。"""
    xs, ys, bz, bx = fusion._synthetic_grid()
    xx, yy = np.meshgrid(xs, ys)
    x = xx.ravel()
    y = yy.ravel()
    g = points_to_grid(x, y, bz.ravel(), bx.ravel(), z=np.zeros_like(x),
                       source="synthetic")
    return fusion.analyze(g, fusion.FusionParams(**params))


def _fake_geometry(area_ratio: float) -> HotspotGeometry:
    return HotspotGeometry(
        id=1, cx_mm=10.0, cy_mm=10.0, angle_deg=0.0,
        length_mm=5.0, width_mm=4.0, aspect=1.25, equiv_diam_mm=4.5,
        fwhm_long_mm=4.0, fwhm_short_mm=3.0,
        area_ratio=area_ratio, depth_index=1.0, depth_basis="bz",
        peak_proxy_gs=8.0,
    )


def _patch_geometry(monkeypatch, mutate):
    """用"真实计算 + 改写"的包装替换 fusion.compute_geometry, 构造边界场景。"""
    real = fusion_geometry.compute_geometry

    def fake(result, calibration=None):
        return mutate(real(result, calibration))

    monkeypatch.setattr(fusion, "compute_geometry", fake)


def test_analyze_populates_geometry():
    r = _analyze_synthetic()
    assert r.hotspots
    assert set(r.geometry) == {h.id for h in r.hotspots}
    for gid, geo in r.geometry.items():
        assert geo.id == gid
        assert np.isfinite(geo.depth_index)
        assert np.isfinite(geo.length_mm) and geo.length_mm > 0
        assert np.isfinite(geo.width_mm) and geo.width_mm > 0
        assert np.isfinite(geo.cx_mm) and np.isfinite(geo.cy_mm)
        assert 0.0 < geo.area_ratio <= 1.0
        # 未标定: 只有相对指数, 不给 mm 估计
        assert geo.depth_mm_est is None
        assert geo.depth_source == "relative"


def test_hotspot_csv_appends_geometry_columns(tmp_path):
    r = _analyze_synthetic()
    path = tmp_path / "hotspots.csv"
    n = fusion.export_hotspots_csv(str(path), r)
    assert n == len(r.hotspots)

    back = read_csv_columns(str(path))
    headers = list(back.columns)
    assert headers == OLD_HOT_HEADER + NEW_HOT_COLUMNS
    assert back.n_rows == len(r.hotspots)
    # 未标定时 depth_mm_est 必须是空/NaN, 不能被当成绝对深度写出来
    assert np.all(np.isnan(back.columns["depth_mm_est"]))
    # 几何列数值应与内存中的 geometry 一致(CSV 写成 4 位有效数字)
    for ri, h in enumerate(r.hotspots):
        geo = r.geometry[h.id]
        assert back.columns["cx_mm"][ri] == pytest.approx(geo.cx_mm, rel=1e-3, abs=1e-2)
        assert back.columns["length_mm"][ri] == pytest.approx(geo.length_mm, rel=1e-3, abs=1e-2)
        assert back.columns["depth_index"][ri] == pytest.approx(geo.depth_index, rel=1e-3, abs=1e-2)
        assert back.columns["extrapolated"][ri] == 0.0


def test_hotspot_csv_without_geometry_writes_nan(tmp_path):
    # 直接清空 geometry, 模拟未挂接几何的旧结果
    r = _analyze_synthetic()
    r.geometry = {}
    path = tmp_path / "hotspots_nogeo.csv"
    fusion.export_hotspots_csv(str(path), r)
    back = read_csv_columns(str(path))
    for name in ("cx_mm", "length_mm", "depth_index"):
        assert np.all(np.isnan(back.columns[name]))


def test_calibration_changes_depth_source():
    cal = DepthCalibration(
        model="linear", input="bz_peak_abs_gs", a=0.2, b=0.0,
        range=(0.0, 50.0), fit_r2=0.9, n_samples=10,
    )
    r = _analyze_synthetic(depth_calibration=cal)
    assert r.params.depth_calibration is cal
    calibrated = [g for g in r.geometry.values() if g.depth_source == "calibrated"]
    assert calibrated, [g.note for g in r.geometry.values()]
    assert all(g.depth_mm_est is not None and np.isfinite(g.depth_mm_est)
               for g in calibrated)
    # 相对指数仍然保留, 两种口径同时存在
    assert all(np.isfinite(g.depth_index) for g in r.geometry.values())

    text = "\n".join(r.conclusion)
    assert "标定后估计" in text
    assert "linear" in text and "R²=0.90" in text and "样本 10" in text
    # 全部热点都套用了标定: 不应出现"标定不适用"
    assert "标定不适用" not in text


def test_calibration_all_relative_says_not_applicable():
    # input 与热点深度代理(BZ)不匹配 → 全部退回相对口径, 结论不能说成"标定后估计"
    cal = DepthCalibration(model="linear", input="mag_peak_gs", a=0.2, b=0.0,
                           fit_r2=0.8, n_samples=8)
    r = _analyze_synthetic(depth_calibration=cal)
    assert r.geometry
    assert all(g.depth_source == "relative" for g in r.geometry.values())
    text = "\n".join(r.conclusion)
    assert "深度：标定不适用（按相对指数，仅本次扫描内比较）" in text
    assert "标定后估计" not in text
    assert "部分热点标定不适用" not in text


def test_calibration_mixed_marks_partial_relative(monkeypatch):
    # 一半热点能套标定、一半不能 → 保留"标定后估计"并注明"部分…不适用"
    cal = DepthCalibration(
        model="linear", input="bz_peak_abs_gs", a=0.2, b=0.0,
        range=(0.0, 50.0), fit_r2=0.9, n_samples=10,
    )

    def mutate(geo):
        for key in sorted(geo):
            if geo[key].depth_source == "calibrated":
                geo[key] = replace(geo[key], depth_source="relative",
                                   depth_mm_est=None)
                break
        return geo

    _patch_geometry(monkeypatch, mutate)
    r = _analyze_synthetic(depth_calibration=cal)
    sources = [g.depth_source for g in r.geometry.values()]
    assert "calibrated" in sources and "relative" in sources
    text = "\n".join(r.conclusion)
    assert "标定后估计" in text
    assert "部分热点标定不适用" in text
    assert "标定不适用（按相对指数" not in text


def test_calibration_extrapolated_noted_in_conclusion(monkeypatch):
    """有热点超出标定范围时, 结论必须点出「外推」而不是只给 mm 数。"""
    cal = DepthCalibration(
        model="linear", input="bz_peak_abs_gs", a=0.2, b=0.0,
        range=(0.0, 50.0), fit_r2=0.9, n_samples=10,
    )

    def mutate(geo):
        for key in sorted(geo):
            if geo[key].depth_source == "calibrated":
                geo[key] = replace(geo[key], extrapolated=True)
                break
        return geo

    _patch_geometry(monkeypatch, mutate)
    r = _analyze_synthetic(depth_calibration=cal)
    assert any(g.extrapolated for g in r.geometry.values())
    text = "\n".join(r.conclusion)
    assert "1 个热点超出标定范围（外推）" in text


def test_large_area_warning():
    geometry = {1: _fake_geometry(0.1)}
    warnings = fusion.large_area_warnings(geometry, scan_area_mm2=4800.0)
    assert warnings
    assert any("基线可能吸收" in w for w in warnings)
    assert any("10.0%" in w for w in warnings)
    assert any("3 阶基线" in w for w in warnings)
    # 阶数跟随实际基线阶数
    ordered = fusion.large_area_warnings(geometry, scan_area_mm2=4800.0,
                                         baseline_order=2)
    assert any("2 阶基线可能吸收" in w for w in ordered)

    # 面积比小于阈值: 不报警
    small = {1: _fake_geometry(0.01)}
    assert fusion.large_area_warnings(small, scan_area_mm2=4800.0) == []
    # 扫描面积缺失/非法: 不报警
    assert fusion.large_area_warnings(geometry, scan_area_mm2=float("nan")) == []
    assert fusion.large_area_warnings({}, scan_area_mm2=4800.0) == []


def test_analyze_emits_large_area_warning(monkeypatch):
    """端到端: analyze 里的警告挂接与结论过滤都必须生效(不只是 helper)。"""
    def inflate(geo):
        key = sorted(geo)[0]
        geo[key] = replace(geo[key], area_ratio=0.1)
        return geo

    _patch_geometry(monkeypatch, inflate)
    r = _analyze_synthetic()

    joined = "\n".join(r.warnings)
    assert any("基线可能吸收" in w for w in r.warnings)
    assert f"热点 #{sorted(r.geometry)[0]} 异常区占扫描面积 10.0%" in joined
    assert "3 阶基线可能吸收" in joined
    # 结论必须把这条警告带出来, 否则用户看不到
    assert "基线可能吸收" in "\n".join(r.conclusion)


def test_conclusion_mentions_relative_depth():
    r = _analyze_synthetic()
    text = "\n".join(r.conclusion)
    assert "相对指数" in text
    assert "未标定" in text
    assert "信号等效" in text
