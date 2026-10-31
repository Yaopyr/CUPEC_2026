"""Fusion3DView 控件测试：离屏降级 / 场景刷新 / 标定加载 / 导出。

口径：离屏（QT_QPA_PLATFORM=offscreen）下创建 GLViewWidget 会让进程崩溃，
所以本文件只验证“不创建 GL 也能安全刷新”，并锁定信息条与色标文案必须来自场景数据。
"""

from __future__ import annotations

import json

import numpy as np
import pytest
from PyQt6.QtWidgets import QLabel, QWidget
from qfluentwidgets import ComboBox

from app.models.fusion import FusionParams, analyze
from app.models.fusion_geometry import compute_geometry
from app.panels.fusion_3d import (
    SELECTED_TEXT_COLOR, TEXT_COLOR, Fusion3DView, _hotspot_label_z,
)
from app.utils.grid_utils import grid_from_arrays

# 与 fusion_scene3d.DEPTH_MODE_HEIGHTFIELD 同值；这里写常量避免测试依赖实现细节
HEIGHTFIELD = "heightfield"

CALIBRATION_JSON = {
    "version": 1,
    "model": "linear",
    "input": "bz_peak_abs_gs",
    "coefficients": {"a": 0.5, "b": 0.1},
    "range": [0.0, 50.0],
    "fit_r2": 0.92,
    "n_samples": 12,
    "source": "测试标定",
}


def _make_result():
    """合成两个热点（BZ 主导 / BX 主导）的融合结果，不依赖真实扫描 CSV。"""
    nx, ny = 41, 31
    xs = np.arange(nx, dtype=np.float64)
    ys = np.arange(ny, dtype=np.float64)
    xx, yy = np.meshgrid(xs, ys)
    bz = 100.0 + 0.05 * xx - 0.02 * yy
    bx = 10.0 - 0.01 * xx + 0.03 * yy
    bz -= 8.0 * np.exp(-((xx - 15.0) ** 2 + (yy - 12.0) ** 2) / (2 * 1.8 ** 2))
    bx += 3.5 * np.exp(-((xx - 15.0) ** 2 + (yy - 12.0) ** 2) / (2 * 2.0 ** 2))
    bz -= 1.5 * np.exp(-((xx - 28.0) ** 2 + (yy - 18.0) ** 2) / (2 * 2.0 ** 2))
    bx -= 6.0 * np.exp(-((xx - 28.0) ** 2 + (yy - 18.0) ** 2) / (2 * 1.5 ** 2))
    rng = np.random.default_rng(1)
    bz += rng.normal(0.0, 0.05, bz.shape)
    bx += rng.normal(0.0, 0.05, bx.shape)
    grid = grid_from_arrays(xs, ys, bz, bx, source="测试合成数据")
    return analyze(grid, FusionParams())


@pytest.fixture()
def result():
    return _make_result()


def _info_text(view: Fusion3DView) -> str:
    label = view.findChild(QLabel, "fusion3dInfoLabel")
    assert label is not None
    return label.text()


class _StubGLView:
    """GLViewWidget 的替身：只记录调用，完全不创建 OpenGL 上下文。"""

    def __init__(self):
        self.items: list[object] = []
        self.added: list[object] = []
        self.cameras: list[dict] = []

    def addItem(self, item) -> None:
        self.items.append(item)
        self.added.append(item)

    def removeItem(self, item) -> None:
        self.items.remove(item)

    def setCameraPosition(self, **kwargs) -> None:
        self.cameras.append(kwargs)


def test_offscreen_does_not_create_gl(qapp):
    """离屏平台绝不创建 GLViewWidget：降级标签就位，is_gl_available() 为 False。"""
    view = Fusion3DView()
    assert view.is_gl_available() is False
    assert view.findChild(QWidget, "glHolder") is not None
    assert view.findChild(QWidget, "glFallbackLabel") is not None


def test_export_png_without_gl_returns_false(qapp, tmp_path):
    view = Fusion3DView()
    target = tmp_path / "fusion3d.png"
    assert view.export_png(str(target)) is False
    assert not target.exists()


def test_refresh_without_result_shows_empty_state(qapp):
    view = Fusion3DView()
    view.refresh()
    assert view.scene is None
    assert "暂无" in _info_text(view)


def test_set_result_and_refresh_offscreen(qapp, result):
    # 用 fusion 合成数据 → analyze → set_result → refresh，不崩溃
    view = Fusion3DView()
    view.set_result(result)
    view.refresh()

    scene = view.scene
    assert scene is not None
    assert scene.hotspots
    text = _info_text(view)
    # info_label 文本包含“相对”与“信号等效”
    assert "相对" in text
    assert "信号等效" in text
    assert scene.note in text
    # 凹坑视图的标注文字放在坑口平面 z=0
    assert _hotspot_label_z(scene, scene.hotspots[0]) == pytest.approx(0.0)


def test_load_calibration_bad_file_keeps_relative(qapp, tmp_path):
    view = Fusion3DView()
    bad = tmp_path / "bad_calibration.json"
    bad.write_text("{ 不是合法 JSON", encoding="utf-8")

    assert view.load_calibration(str(bad)) is False
    assert view.calibration is None
    assert "相对" in _info_text(view)


def test_load_calibration_emits_object(qapp, tmp_path, result):
    view = Fusion3DView()
    view.set_result(result)
    received: list[object] = []
    view.calibration_changed.connect(received.append)

    path = tmp_path / "calibration.json"
    path.write_text(json.dumps(CALIBRATION_JSON), encoding="utf-8")
    assert view.load_calibration(str(path)) is True

    assert len(received) == 1
    calibration = received[0]
    assert calibration.input == "bz_peak_abs_gs"
    assert calibration.apply(8.0) == pytest.approx(4.1)

    # 结果自带的 geometry 是权威口径：视图不自行按 _calibration 重算，
    # 标定变更要等上游融合页 Stage B 重算后 set_result 传入
    assert view.scene is not None
    assert view.scene.depth_mode == "relative"
    assert "标定" in _info_text(view)

    # 模拟上游 Stage B：analyze 带 depth_calibration 重算 → set_result → 刷新
    result.geometry = compute_geometry(result, calibration)
    view.set_result(result)
    view.refresh(force=True)
    assert view.scene.depth_mode == "calibrated"
    assert "标定" in _info_text(view)


def test_clear_calibration_returns_to_relative(qapp, tmp_path, result):
    view = Fusion3DView()
    view.set_result(result)
    path = tmp_path / "calibration.json"
    path.write_text(json.dumps(CALIBRATION_JSON), encoding="utf-8")
    assert view.load_calibration(str(path)) is True

    # 模拟上游 Stage B：带标定的 geometry 由融合页写入结果
    result.geometry = compute_geometry(result, view.calibration)
    view.set_result(result)
    view.refresh(force=True)
    assert view.scene.depth_mode == "calibrated"

    received: list[object] = []
    view.calibration_changed.connect(received.append)
    view.clear_calibration()

    assert received == [None]
    assert view.calibration is None
    assert "相对" in _info_text(view)

    # 上游清除标定几何后再刷新 → 回到相对模式
    result.geometry = compute_geometry(result, None)
    view.set_result(result)
    view.refresh(force=True)
    assert view.scene.depth_mode == "relative"
    assert "相对" in _info_text(view)


def test_heightfield_offscreen_uses_scene_z_and_color_label(qapp, result):
    """高度场模式：色标文案来自 scene.color_label，标注高度取质心处曲面 z。"""
    view = Fusion3DView()
    view.set_result(result)
    view.refresh()

    combo = view.findChild(ComboBox, "fusion3dModeCombo")
    assert combo is not None
    combo.setCurrentIndex(1)

    scene = view.scene
    assert scene.depth_mode == HEIGHTFIELD
    assert view._cbar.axis.labelText == scene.color_label
    assert scene.note in _info_text(view)

    hotspot = scene.hotspots[0]
    label_z = _hotspot_label_z(scene, hotspot)
    ci = int(np.argmin(np.abs(scene.x_mm - hotspot.cx_mm)))
    ri = int(np.argmin(np.abs(scene.y_mm - hotspot.cy_mm)))
    assert label_z == pytest.approx(float(scene.z_mm[ri, ci]))
    assert label_z < 0.0


def test_disable_gl_env_forces_fallback(qapp, monkeypatch):
    monkeypatch.setenv("CUPEC_DISABLE_GL", "1")
    view = Fusion3DView()
    assert view.is_gl_available() is False
    assert view.findChild(QWidget, "glFallbackLabel") is not None


def test_rebuild_gl_with_stub_view(qapp, result):
    """GL 内容构建用替身视图验证：面片/顶点色/相机/选中高亮参数正确。

    这里只构造 GL 图元（不需要 GL 上下文），绝不创建 GLViewWidget。
    """
    view = Fusion3DView()
    view.set_result(result)
    view.refresh()

    stub = _StubGLView()
    view._view = stub
    view._rebuild_gl(view.scene)

    scene = view.scene
    surface = view._surface
    assert surface is not None
    # 面片 z 必须是 (len(x), len(y))，颜色也按同一顶点顺序
    np.testing.assert_array_equal(surface._z, scene.z_mm.T)
    colors = surface._meshdata.vertexColors()
    assert colors.shape == (len(scene.x_mm), len(scene.y_mm), 4)
    assert float(colors.min()) >= 0.0 and float(colors.max()) <= 1.0

    camera = stub.cameras[-1]
    assert camera["elevation"] == pytest.approx(35.0)
    assert camera["azimuth"] == pytest.approx(-90.0)
    assert camera["distance"] > 0.0

    # 选中只重建轮廓/标注，不重建面片
    selected_id = scene.hotspots[-1].id
    before = len(stub.added)
    view.set_selected(selected_id)
    assert view._surface is surface
    new_items = stub.added[before:]
    labels = [item for item in new_items
              if getattr(item, "text", "").startswith(f"#{selected_id} ")]
    assert labels
    assert labels[-1].color == SELECTED_TEXT_COLOR
    others = [item for item in new_items
              if getattr(item, "text", "").startswith("#")
              and not item.text.startswith(f"#{selected_id} ")]
    assert others and all(item.color == TEXT_COLOR for item in others)

