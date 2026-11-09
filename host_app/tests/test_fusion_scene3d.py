"""fusion_scene3d 单元测试: 显示网格上限/凹坑形状/重叠取最深/高度场 NaN/空场景/标定深度。

测试数据全部人工构造(小网格 + 手工 HotspotGeometry), 不依赖真实扫描 CSV。
"""

from types import SimpleNamespace

import numpy as np
import pytest

from app.models.fusion_geometry import DEPTH_CALIBRATED, HotspotGeometry
from app.models.fusion_scene3d import (
    MODE_HEIGHTFIELD,
    MODE_PITS,
    Scene3DOptions,
    build_scene_3d,
)
from app.utils.grid_utils import grid_from_arrays


def _fake_result(nx, ny, hotspots=(), score=None):
    """构造最小 FusionResult 替身: 只需要 grid.x/y/dx_mm/dy_mm、score、hotspots。"""
    x = np.arange(nx, dtype=np.float64)
    y = np.arange(ny, dtype=np.float64)
    zeros = np.zeros((ny, nx), dtype=np.float64)
    grid = grid_from_arrays(x, y, zeros, zeros, source="fake")
    if score is None:
        score = zeros
    return SimpleNamespace(
        grid=grid, score=np.asarray(score, dtype=np.float64),
        threshold=1.0, hotspots=list(hotspots),
    )


def _geometry(hid, cx, cy, length=20.0, width=10.0, angle=0.0, index=1.0,
              source="relative", depth_mm=None):
    """单个热点的等效几何; 只填场景构建真正读取的字段。"""
    return HotspotGeometry(
        id=hid, cx_mm=cx, cy_mm=cy, angle_deg=angle,
        length_mm=length, width_mm=width, aspect=length / width,
        equiv_diam_mm=0.0, fwhm_long_mm=None, fwhm_short_mm=None,
        area_ratio=0.0, depth_index=index, depth_basis="bz",
        peak_proxy_gs=1.0, depth_mm_est=depth_mm, depth_source=source,
    )


def test_options_defaults():
    opts = Scene3DOptions()
    assert opts.mode == MODE_HEIGHTFIELD
    assert opts.max_cells == 160
    assert opts.depth_display_mm == 6.0
    assert opts.selected_id is None


def test_scene_shape_is_capped():
    """1000×800 输入 → 显示顶点 ≤160×160, 且坐标覆盖原范围。"""
    result = _fake_result(1000, 800, hotspots=[SimpleNamespace(id=1)])
    geometry = {1: _geometry(1, 500.0, 400.0, length=200.0, width=120.0)}
    scene = build_scene_3d(
        result, geometry, Scene3DOptions(mode=MODE_PITS, max_cells=160))
    assert scene.z_mm.shape == (160, 160)
    assert scene.x_mm.size == 160
    assert scene.y_mm.size == 160
    assert scene.x_mm[0] == pytest.approx(0.0)
    assert scene.x_mm[-1] == pytest.approx(999.0)
    assert scene.y_mm[0] == pytest.approx(0.0)
    assert scene.y_mm[-1] == pytest.approx(799.0)
    assert np.all(np.isfinite(scene.z_mm))
    assert np.all(np.isfinite(scene.color_values))


def test_pit_boundary_zero_and_center_deepest():
    """单热点(主轴沿 X): 中心 z=-D, 半轴处 r=0.5 → -D/2, 边界与外部 z≈0。

    Z 高度按显示尺度放大, 颜色是按同一 cos² 剖面渐变的相对深度指数,
    两者不能混为一谈。
    """
    result = _fake_result(101, 81, hotspots=[SimpleNamespace(id=1)])
    geometry = {1: _geometry(1, 50.0, 40.0, length=20.0, width=10.0)}
    scene = build_scene_3d(
        result, geometry, Scene3DOptions(mode=MODE_PITS, depth_display_mm=2.0))

    assert scene.z_mm[40, 50] == pytest.approx(-2.0)          # 中心最深
    assert scene.z_mm[40, 55] == pytest.approx(-1.0)          # r=0.5 → cos²(π/4)=0.5
    assert scene.z_mm[40, 60] == pytest.approx(0.0, abs=1e-9)  # 椭圆边界 r=1
    assert scene.z_mm[40, 61] == pytest.approx(0.0)           # 椭圆外保持平面
    assert np.all(scene.z_mm <= 0.0)

    # 颜色: 相对深度指数(0–1), 最强热点=1.0; 与 Z 的显示 mm 无关
    assert scene.color_label == "相对深度指数"
    assert scene.color_range == (0.0, 1.0)
    assert np.all(scene.color_values >= 0.0)
    assert np.all(scene.color_values <= 1.0)
    assert scene.color_values[40, 50] == pytest.approx(1.0)
    assert scene.color_values[40, 55] == pytest.approx(0.5)   # 与高度同一 cos² 剖面
    assert scene.color_values[40, 60] == pytest.approx(0.0, abs=1e-6)  # 边界归零
    assert scene.color_values[40, 61] == pytest.approx(0.0)   # 足迹外无边着色
    assert scene.color_values.max() == pytest.approx(1.0)
    assert scene.depth_mode == "relative"

    hs = scene.hotspots[0]
    assert hs.depth_label == "深度 100% (相对)"
    assert hs.depth_z_mm == pytest.approx(-2.0)
    assert hs.depth_value == pytest.approx(1.0)
    assert hs.depth_index == pytest.approx(1.0)


def test_pit_color_is_graded_by_profile():
    """坑颜色必须按 cos² 渐变(不再是整片平涂): 中心≈cv, 半轴≈cv/2, 边界≈0。"""
    result = _fake_result(101, 81, hotspots=[SimpleNamespace(id=1)])
    geometry = {1: _geometry(1, 50.0, 40.0, index=0.8)}
    scene = build_scene_3d(result, geometry, Scene3DOptions(mode=MODE_PITS))

    assert scene.color_values[40, 50] == pytest.approx(0.8)    # 中心 = cv
    assert scene.color_values[40, 55] == pytest.approx(0.4)    # r=0.5 → 0.8×0.5
    assert scene.color_values[40, 60] == pytest.approx(0.0, abs=1e-6)  # 边界
    assert scene.color_values.max() < 0.81


def test_unknown_mode_rejected():
    with pytest.raises(ValueError):
        build_scene_3d(_fake_result(21, 11), {}, Scene3DOptions(mode="bogus"))


def test_max_cells_minimum_is_two():
    """max_cells<2 会被抬到 2, 避免单点/空网格；坐标仍覆盖原范围。"""
    scene = build_scene_3d(
        _fake_result(21, 11), {}, Scene3DOptions(mode=MODE_PITS, max_cells=1))

    assert scene.z_mm.shape == (2, 2)
    assert scene.x_mm[0] == pytest.approx(0.0)
    assert scene.x_mm[-1] == pytest.approx(20.0)
    assert scene.y_mm[-1] == pytest.approx(10.0)


def test_non_positive_display_depth_falls_back_to_default():
    """显示尺度 <=0 或非有限时退回 DEFAULT_DEPTH_MM(6mm), 而不是压成平面。"""
    hotspots = [SimpleNamespace(id=1)]
    geometry = {1: _geometry(1, 50.0, 40.0, index=1.0)}
    for value in (0.0, -1.0, float("nan")):
        scene = build_scene_3d(
            _fake_result(101, 81, hotspots=hotspots), geometry,
            Scene3DOptions(mode=MODE_PITS, depth_display_mm=value))
        assert scene.z_mm[40, 50] == pytest.approx(-6.0)
        assert scene.hotspots[0].depth_z_mm == pytest.approx(-6.0)


def test_pit_rotated_major_axis():
    """主轴角度 90°(长轴沿 Y): 深度只随旋转后的椭圆半径变化。"""
    result = _fake_result(101, 81, hotspots=[SimpleNamespace(id=1)])
    geometry = {1: _geometry(1, 50.0, 40.0, length=20.0, width=10.0, angle=90.0)}
    scene = build_scene_3d(
        result, geometry, Scene3DOptions(mode=MODE_PITS, depth_display_mm=2.0))

    assert scene.z_mm[40, 50] == pytest.approx(-2.0)
    assert scene.z_mm[45, 50] == pytest.approx(-1.0)          # u=0.5
    assert scene.z_mm[50, 50] == pytest.approx(0.0, abs=1e-9)  # u=1 → 边界
    assert scene.z_mm[40, 55] == pytest.approx(0.0, abs=1e-9)  # v=-1 → 边界


def test_overlapping_pits_take_deepest():
    """两个 20×10 热点相距 10 mm: 重叠处取更深的一条剖面(np.minimum)。"""
    hotspots = [SimpleNamespace(id=1), SimpleNamespace(id=2)]
    geometry = {
        1: _geometry(1, 45.0, 40.0, index=1.0),
        2: _geometry(2, 55.0, 40.0, index=0.5),
    }
    scene = build_scene_3d(
        _fake_result(101, 81, hotspots=hotspots), geometry,
        Scene3DOptions(mode=MODE_PITS, depth_display_mm=2.0))

    assert scene.z_mm[40, 45] == pytest.approx(-2.0)   # A 中心, B 恰在边界
    assert scene.z_mm[40, 55] == pytest.approx(-1.0)   # B 中心, A 恰在边界
    assert scene.z_mm[40, 50] == pytest.approx(-1.0)   # 两者 r=0.5(-1.0/-0.5) 取更深


def test_heightfield_mode_handles_nan():
    """含 NaN 的 score → z/颜色全有限, 空洞填 0, 颜色保留 score 原值。"""
    nx, ny = 11, 9
    score = np.arange(nx * ny, dtype=np.float64).reshape(ny, nx) / 10.0
    score[2, 3] = np.nan
    score[6, 8] = np.nan
    scene = build_scene_3d(
        _fake_result(nx, ny, score=score), {},
        Scene3DOptions(mode=MODE_HEIGHTFIELD, depth_display_mm=2.0),
    )

    assert scene.z_mm.shape == (ny, nx)
    assert np.all(np.isfinite(scene.z_mm))
    assert np.all(np.isfinite(scene.color_values))
    assert scene.z_mm[2, 3] == 0.0
    assert scene.z_mm[6, 8] == 0.0
    assert scene.color_values[2, 3] == 0.0
    assert scene.color_values[6, 8] == 0.0

    finite = np.isfinite(score)
    np.testing.assert_allclose(scene.color_values[finite], score[finite])
    assert scene.color_range[0] == 0.0
    assert scene.color_range[1] == pytest.approx(float(score[finite].max()))
    assert scene.z_mm.min() == pytest.approx(-2.0)
    assert scene.hotspots == []
    assert scene.depth_mode == MODE_HEIGHTFIELD


def test_heightfield_resampled_to_max_cells():
    """高度场同样受 max_cells 限制, 且降采样后不传播 NaN。"""
    nx, ny = 40, 24
    score = np.arange(nx * ny, dtype=np.float64).reshape(ny, nx) / 10.0
    score[0, 0] = np.nan
    scene = build_scene_3d(
        _fake_result(nx, ny, score=score), {},
        Scene3DOptions(mode=MODE_HEIGHTFIELD, max_cells=8),
    )

    assert scene.z_mm.shape == (8, 8)
    assert scene.x_mm.size == 8
    assert scene.y_mm.size == 8
    assert np.all(np.isfinite(scene.z_mm))
    assert np.all(np.isfinite(scene.color_values))


def test_no_hotspots_returns_empty_plane():
    scene = build_scene_3d(
        _fake_result(21, 11), {}, Scene3DOptions(mode=MODE_PITS))

    assert scene.hotspots == []
    assert scene.z_mm.shape == (11, 21)
    np.testing.assert_array_equal(scene.z_mm, np.zeros((11, 21)))
    assert scene.color_range == (0.0, 1.0)
    assert scene.depth_mode == "relative"
    assert scene.note


def test_zero_depth_uses_fallback_color_range():
    """深度指数 0 → 平面且有热点, 颜色范围退回 (0,1) 避免除零。"""
    result = _fake_result(101, 81, hotspots=[SimpleNamespace(id=1)])
    geometry = {1: _geometry(1, 50.0, 40.0, index=0.0)}
    scene = build_scene_3d(result, geometry, Scene3DOptions(mode=MODE_PITS))

    assert np.all(scene.z_mm == 0.0)
    assert scene.color_range == (0.0, 1.0)
    assert scene.hotspots[0].depth_label == "深度 0% (相对)"


def test_labels_sorted_and_missing_geometry_skipped():
    """按 id 升序输出标注; 缺几何的热点跳过; 相对深度标签为百分比。"""
    hotspots = [SimpleNamespace(id=3), SimpleNamespace(id=1), SimpleNamespace(id=2)]
    geometry = {
        3: _geometry(3, 70.0, 40.0, index=0.25),
        1: _geometry(1, 30.0, 40.0, index=0.75),
    }
    scene = build_scene_3d(
        _fake_result(101, 81, hotspots=hotspots), geometry,
        Scene3DOptions(mode=MODE_PITS, depth_display_mm=2.0))

    assert [h.id for h in scene.hotspots] == [1, 3]
    hs1, hs3 = scene.hotspots
    assert hs1.depth_label == "深度 75% (相对)"
    assert hs3.depth_label == "深度 25% (相对)"
    assert hs1.depth_z_mm == pytest.approx(-1.5)
    assert hs3.depth_z_mm == pytest.approx(-0.5)
    assert hs1.depth_value == pytest.approx(0.75)
    assert scene.z_mm[40, 30] == pytest.approx(-1.5)


def test_calibrated_depth_uses_mm():
    """标定热点直接用 depth_mm_est(mm), 不乘显示放大尺度; 色标也是 mm。"""
    result = _fake_result(101, 81, hotspots=[SimpleNamespace(id=1)])
    geometry = {1: _geometry(1, 50.0, 40.0, index=0.4,
                             source=DEPTH_CALIBRATED, depth_mm=3.2)}
    scene = build_scene_3d(
        result, geometry, Scene3DOptions(mode=MODE_PITS, depth_display_mm=5.0))

    assert scene.z_mm[40, 50] == pytest.approx(-3.2)
    assert scene.color_label == "估计深度 (mm)"
    assert scene.color_range[0] == 0.0
    assert scene.color_range[1] == pytest.approx(3.2)
    assert scene.color_values[40, 50] == pytest.approx(3.2)
    assert scene.color_values[40, 61] == pytest.approx(0.0)
    assert scene.depth_mode == "calibrated"
    assert "mm" in scene.color_label

    hs = scene.hotspots[0]
    assert hs.depth_label == "深度 3.20 mm (估计)"
    assert hs.depth_z_mm == pytest.approx(-3.2)
    assert hs.depth_value == pytest.approx(3.2)
    assert hs.depth_index == pytest.approx(0.4)


def test_mixed_calibration_falls_back_to_relative_colorbar():
    """标定/相对混合: 颜色退回 0–1 相对指数, 标签相对, 说明里点名部分热点是相对口径。"""
    hotspots = [SimpleNamespace(id=1), SimpleNamespace(id=2)]
    geometry = {
        1: _geometry(1, 40.0, 40.0, index=0.8,
                     source=DEPTH_CALIBRATED, depth_mm=3.2),
        2: _geometry(2, 65.0, 40.0, index=0.5, source="relative"),
    }
    scene = build_scene_3d(
        _fake_result(101, 81, hotspots=hotspots), geometry,
        Scene3DOptions(mode=MODE_PITS, depth_display_mm=2.0))

    assert scene.depth_mode == "relative"
    assert scene.color_label == "相对深度指数"
    assert scene.color_range == (0.0, 1.0)
    # 颜色网格按各自 depth_index 着色(不使用 mm)
    assert scene.color_values[40, 40] == pytest.approx(0.8)
    assert scene.color_values[40, 65] == pytest.approx(0.5)
    assert scene.color_values.max() == pytest.approx(0.8)
    # Z 高度保持各自显示深度: 标定热点 3.2mm, 相对热点 0.5×2mm
    assert scene.z_mm[40, 40] == pytest.approx(-3.2)
    assert scene.z_mm[40, 65] == pytest.approx(-1.0)
    assert scene.hotspots[0].depth_index == pytest.approx(0.8)
    assert scene.hotspots[1].depth_index == pytest.approx(0.5)
    assert "部分热点" in scene.note and "相对" in scene.note
