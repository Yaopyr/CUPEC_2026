"""3D 场景数据构建（纯 numpy + stdlib，无 Qt）。

口径（不要过度解读）:
  - Z 轴向下为负(越负越深): z_mm <= 0 表示凹坑, 椭圆边界 z≈0, 中心最深。
  - 凹坑只是按热点等效几何(长/宽/主轴角度)画出的信号形状, 不是实测坑形;
    深度为相对指数或标定估计值, depth_display_mm 只放大视觉高度。
  - 高度场把 score 归一化后压成显示形状, 颜色保留 score 原值;
    NaN 空洞填 0, 不向 z/颜色传播。
  - 本模块只产出数据, 不建任何 GL/Qt 对象, 选中高亮由视图层处理。

坐标约定: x_mm (nx3,), y_mm (ny3,), z_mm/color_values (ny3, nx3)。
显示网格不超过 max_cells×max_cells; 分析仍用原始网格。

模块自检: PYTHONPATH=host_app python -c "import app.models.fusion_scene3d"
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from app.models.fusion_geometry import (
    DEPTH_CALIBRATED,
    DEPTH_RELATIVE,
    HotspotGeometry,
)
from app.utils.grid_utils import resample_for_display

MODE_PITS = "pits"
MODE_HEIGHTFIELD = "heightfield"
# 3D 显示网格上限: 顶点数再大只增加渲染负担, 不增加信息
DEFAULT_MAX_CELLS = 160
DEFAULT_DEPTH_MM = 6.0
# 高度场模式的 depth_mode 取值: Z 轴是 score 形状, 不代表深度
DEPTH_MODE_HEIGHTFIELD = "heightfield"


# ==================== 数据结构 ====================

@dataclass
class Scene3DOptions:
    """3D 场景构建参数。

    selected_id 只由视图层记录选中热点(高亮), 本模块不据此生成几何。
    """

    mode: str = MODE_HEIGHTFIELD
    max_cells: int = DEFAULT_MAX_CELLS
    depth_display_mm: float = DEFAULT_DEPTH_MM
    selected_id: int | None = None


@dataclass
class SceneHotspot:
    """场景里的热点标注: 位置/主轴/等效长宽/深度及文案。"""

    id: int
    cx_mm: float
    cy_mm: float
    angle_deg: float
    length_mm: float
    width_mm: float
    depth_z_mm: float
    depth_value: float
    depth_label: str
    depth_index: float = 0.0


@dataclass
class Scene3D:
    """可直接喂给 GL 面片的场景数据; z_mm 与 color_values 保证有限。"""

    x_mm: np.ndarray
    y_mm: np.ndarray
    z_mm: np.ndarray
    color_values: np.ndarray
    color_label: str
    color_range: tuple[float, float]
    depth_mode: str
    hotspots: list[SceneHotspot]
    note: str


# ==================== 场景构建 ====================

def build_scene_3d(result, geometry: dict[int, HotspotGeometry],
                   options: Scene3DOptions | None = None) -> Scene3D:
    """由融合结果与热点几何构建 3D 显示数据。

    geometry 是 {hotspot_id: HotspotGeometry}; 缺几何的热点跳过(不猜)。
    凹坑模式画椭圆坑面, 高度场模式画 score 归一化面。
    """
    opts = options if options is not None else Scene3DOptions()
    max_cells = max(2, int(opts.max_cells))
    # 显示尺度非正/非有限时退回默认值(而不是压到 0, 否则整片平面看不出形状)
    disp_mm = _positive_or(opts.depth_display_mm, DEFAULT_DEPTH_MM)
    mode = str(opts.mode)
    if mode not in (MODE_PITS, MODE_HEIGHTFIELD):
        raise ValueError(f"未知 3D 显示模式 {opts.mode!r}")

    g = result.grid
    x = np.asarray(g.x, dtype=np.float64)
    y = np.asarray(g.y, dtype=np.float64)
    hotspots, any_cal, any_rel = _collect_hotspots(
        getattr(result, "hotspots", None), geometry, disp_mm)

    if mode == MODE_HEIGHTFIELD:
        return _heightfield_scene(x, y, result, hotspots, max_cells, disp_mm)
    return _pit_scene(x, y, hotspots, any_cal, any_rel, max_cells, disp_mm)


def _display_axes(x: np.ndarray, y: np.ndarray, max_cells: int
                  ) -> tuple[np.ndarray, np.ndarray]:
    """显示网格: 顶点数截到 max_cells; 未截断时保留原坐标, 截断时用 linspace。"""
    return (_axis_for_display(x, max_cells), _axis_for_display(y, max_cells))


def _axis_for_display(coord: np.ndarray, max_cells: int) -> np.ndarray:
    n = min(max_cells, coord.size)
    if n == coord.size:
        return coord.copy()
    return np.linspace(float(coord[0]), float(coord[-1]), n)


def _pit_scene(x: np.ndarray, y: np.ndarray, hotspots: list[SceneHotspot],
               any_cal: bool, any_rel: bool, max_cells: int,
               disp_mm: float) -> Scene3D:
    """凹坑模式: 每个热点按椭圆坐标画 cos² 剖面, 重叠取 min(最深优先)。

    Z 高度始终是显示深度(相对指数 × 显示尺度 / 标定 mm); 颜色值是独立网格:
    只有全部热点都套用标定时才按 mm 着色, 否则按 0–1 的相对深度指数着色。
    """
    x3, y3 = _display_axes(x, y, max_cells)
    xx, yy = np.meshgrid(x3, y3)
    z = np.zeros_like(xx)
    color_mode = "mm" if (any_cal and not any_rel) else "index"
    color = np.zeros_like(xx)

    for hs in hotspots:
        depth = -float(hs.depth_z_mm)
        if depth <= 0.0:
            continue
        a = float(hs.length_mm) / 2.0
        b = float(hs.width_mm) / 2.0
        if not (np.isfinite(a) and np.isfinite(b) and a > 0.0 and b > 0.0):
            continue
        th = np.radians(float(hs.angle_deg))
        dx = xx - float(hs.cx_mm)
        dy = yy - float(hs.cy_mm)
        u = (dx * np.cos(th) + dy * np.sin(th)) / a
        v = (-dx * np.sin(th) + dy * np.cos(th)) / b
        r = np.sqrt(u * u + v * v)
        # 几何与颜色都跟随同一 cos² 剖面: 中心最强、边界归零
        prof = np.cos(0.5 * np.pi * r) ** 2
        zi = -depth * prof
        inside = r <= 1.0
        z = np.where(inside, np.minimum(z, zi), z)
        # 颜色取最大(更强/更深的热点), 几何仍取最小(最深剖面)
        cv = (float(hs.depth_value) if color_mode == "mm"
              else _unit_index(hs.depth_index))
        color = np.where(inside, np.maximum(color, cv * prof), color)

    color_values = color
    if color_mode == "mm":
        max_color = float(color_values.max()) if color_values.size else 0.0
        color_range = (0.0, max_color) if max_color > 0.0 else (0.0, 1.0)
        color_label = "估计深度 (mm)"
    else:
        color_range = (0.0, 1.0)
        color_label = "相对深度指数"
    depth_mode = DEPTH_CALIBRATED if color_mode == "mm" else DEPTH_RELATIVE
    note = _pit_note(hotspots, any_cal, any_rel, disp_mm)

    return Scene3D(
        x_mm=x3, y_mm=y3, z_mm=z, color_values=color_values,
        color_label=color_label, color_range=color_range,
        depth_mode=depth_mode, hotspots=hotspots, note=note,
    )


def _heightfield_scene(x: np.ndarray, y: np.ndarray, result, hotspots: list[SceneHotspot],
                       max_cells: int, disp_mm: float) -> Scene3D:
    """高度场模式: score 归一化压成显示形状, 颜色保留 score 原值。"""
    x3, y3, score3 = resample_for_display(
        x, y, np.asarray(result.score, dtype=np.float64), max_cells)
    x3 = np.array(x3, dtype=np.float64, copy=True)
    y3 = np.array(y3, dtype=np.float64, copy=True)

    finite = np.isfinite(score3)
    vmax = float(score3[finite].max()) if bool(finite.any()) else 0.0
    if vmax > 0.0:
        norm = np.where(finite, np.clip(score3 / vmax, 0.0, 1.0), 0.0)
    else:
        norm = np.zeros(score3.shape, dtype=np.float64)
    z = -norm * disp_mm
    color_values = np.where(finite, score3, 0.0)
    color_range = (0.0, vmax) if vmax > 0.0 else (0.0, 1.0)
    note = ("高度场为 score 归一化后的显示形状，Z 轴按显示尺度 "
            f"×{disp_mm:g} mm 放大，不代表真实高度；颜色为 score 原值。")

    return Scene3D(
        x_mm=x3, y_mm=y3, z_mm=z, color_values=color_values,
        color_label="score", color_range=color_range,
        depth_mode=DEPTH_MODE_HEIGHTFIELD, hotspots=hotspots, note=note,
    )


# ==================== 标注 ====================

def _collect_hotspots(result_hotspots, geometry: dict[int, HotspotGeometry],
                      disp_mm: float) -> tuple[list[SceneHotspot], bool, bool]:
    """按 id 升序收集标注; 缺几何的热点跳过。

    额外返回 (是否有标定深度, 是否有相对深度), 供颜色标签与说明文案使用。
    """
    items: list[SceneHotspot] = []
    any_cal = False
    any_rel = False
    raw = sorted(list(result_hotspots or []), key=lambda h: int(h.id))
    for h in raw:
        hid = int(h.id)
        geom = geometry.get(hid)
        if geom is None:
            continue
        depth, value, label, calibrated = _hotspot_depth(geom, disp_mm)
        any_cal = any_cal or calibrated
        any_rel = any_rel or not calibrated
        items.append(SceneHotspot(
            id=hid,
            cx_mm=float(geom.cx_mm), cy_mm=float(geom.cy_mm),
            angle_deg=float(geom.angle_deg),
            length_mm=float(geom.length_mm), width_mm=float(geom.width_mm),
            depth_z_mm=-depth, depth_value=value, depth_label=label,
            depth_index=_unit_index(getattr(geom, "depth_index", 0.0)),
        ))
    return items, any_cal, any_rel


def _hotspot_depth(geom, disp_mm: float) -> tuple[float, float, str, bool]:
    """返回 (显示深度, 颜色/信息值, 标签, 是否标定)。

    未标定: D=depth_index*depth_display_mm; 标定: D=depth_mm_est(mm), 不乘显示尺度。
    """
    mm = getattr(geom, "depth_mm_est", None)
    if str(getattr(geom, "depth_source", DEPTH_RELATIVE)) == DEPTH_CALIBRATED \
            and mm is not None:
        depth = _non_negative(mm, 0.0)
        return depth, depth, f"深度 {depth:.2f} mm (估计)", True
    index = _unit_index(getattr(geom, "depth_index", 0.0))
    return index * disp_mm, index, f"深度 {index * 100:.0f}% (相对)", False


def _pit_note(hotspots: list[SceneHotspot], calibrated: bool,
              any_relative: bool, disp_mm: float) -> str:
    if not hotspots:
        return "未发现热点：显示 z=0 空平面。"
    if calibrated and any_relative:
        return ("部分热点为标定后估计深度(mm)，其余热点只有相对深度指数"
                "（仅本次扫描内可比较）；颜色为相对深度指数(0–1)，"
                f"Z 轴按显示尺度 ×{disp_mm:g} mm 放大；"
                "凹坑为信号等效形状，边界归零，不是实测坑深。")
    if calibrated:
        return "深度为标定后估计值(mm)，不是实测坑深；凹坑为信号等效形状，边界归零。"
    return ("深度为相对指数(仅本次扫描内比较)，Z 轴按显示尺度 "
            f"×{disp_mm:g} mm 放大；凹坑为信号等效形状，边界归零，不是实测坑深。")


# ==================== 数值保护 ====================

def _non_negative(value, fallback: float) -> float:
    """转 float 并截断到 >=0; 非有限值退回 fallback。"""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return float(fallback)
    if not np.isfinite(v):
        return float(fallback)
    return max(0.0, v)


def _positive_or(value, fallback: float) -> float:
    """转 float; 非有限或非正时退回 fallback(显示尺度必须为正才有可见起伏)。"""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return float(fallback)
    if not np.isfinite(v) or v <= 0.0:
        return float(fallback)
    return v


def _unit_index(value) -> float:
    """相对深度指数归一到 [0,1]; 非有限值记 0。"""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not np.isfinite(v):
        return 0.0
    return float(min(max(v, 0.0), 1.0))
