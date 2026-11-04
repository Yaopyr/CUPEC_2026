"""蝶形轨迹数据构建（纯 numpy + stdlib，无 Qt）。

口径（不要过度解读）:
  - 每条曲线取一条扫描行(沿 X)或扫描列(沿 Y)的 (BX_corr-BX0, BZ_corr-BZ0)
    轨迹; 行与行之间不连线, 只用于展示, 不参与检测与阈值判定。
  - BX0/BZ0 取全图对应通道有效值的中位数, 只消掉基线偏移, 不改幅值,
    也不等同于零场标定。
  - 阈值圆半径 R = k × max(noise_bx, noise_bz), k 取自 result.params.threshold_k,
    噪声为 1.4826×MAD; 圆只表示噪声尺度, 不是裂纹边界。
  - 环的形态/大小只能定性参考, 不得据此反演裂纹长度/深度。
  - 沿 Y 扫描时 BX 与扫描方向垂直, 环可能不闭合, 这是测量几何决定的,
    不是缺陷特征。

模块自检: PYTHONPATH=host_app python -c "import app.models.fusion_butterfly"
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

# 单条曲线的点数上限与曲线条数上限的默认值
DEFAULT_MAX_CURVES = 60
DEFAULT_MAX_POINTS = 400


# ==================== 数据结构 ====================

@dataclass
class ButterflyCurve:
    """一条扫描行/列的蝶形轨迹; axis_mm/bx/bz 三者等长且同索引。

    coord_mm 是固定坐标(沿 X 时为 Y, 沿 Y 时为 X), 用于区分不同曲线。
    """

    coord_mm: float
    axis_mm: np.ndarray
    bx: np.ndarray
    bz: np.ndarray
    hotspot_ids: tuple[int, ...]

    @property
    def has_hotspot(self) -> bool:
        """该行/列是否落有热点; 抽稀时据此保留曲线。"""
        return bool(self.hotspot_ids)


@dataclass
class ButterflyData:
    """蝶形图所需的全部数据与说明文案; 视图层只读不改。"""

    curves: list[ButterflyCurve]
    bx0: float
    bz0: float
    radius: float
    k: float
    noise_bx: float
    noise_bz: float
    along_x: bool
    n_total: int
    n_drawn: int
    n_outside: int
    note: str


# ==================== 构建 ====================

def build_butterfly(result, along_x: bool = True,
                    max_curves: int = DEFAULT_MAX_CURVES,
                    max_points: int = DEFAULT_MAX_POINTS) -> ButterflyData:
    """按扫描方向把 (BX-BX0, BZ-BZ0) 组织成蝶形轨迹。

    result 只需具备 grid.x/grid.y、features.bx_corr/bz_corr/noise_bx/noise_bz、
    params.threshold_k 与 hotspots[*].cells, 因此不反向依赖融合页。
    返回副本, 调用方改绘图数据不会影响融合结果。
    """
    g = result.grid
    f = result.features
    bx_all = np.asarray(f.bx_corr, dtype=np.float64)
    bz_all = np.asarray(f.bz_corr, dtype=np.float64)
    x = np.asarray(g.x, dtype=np.float64)
    y = np.asarray(g.y, dtype=np.float64)
    ny, nx = bz_all.shape

    noise_bx = _finite_or_zero(getattr(f, "noise_bx", 0.0))
    noise_bz = _finite_or_zero(getattr(f, "noise_bz", 0.0))
    k = _finite_or_zero(getattr(result.params, "threshold_k", 0.0))
    radius = max(0.0, k * max(noise_bx, noise_bz))

    bx0 = _nanmedian(bx_all)
    bz0 = _nanmedian(bz_all)

    n_total = ny if along_x else nx
    direction_note = (
        "沿 X 扫描：轨迹横轴为 X、固定坐标为 Y；BX 与扫描方向平行"
        if along_x else
        "沿 Y 扫描：轨迹横轴为 Y、固定坐标为 X；BX 与扫描方向垂直，环可能不闭合")
    common_note = "环只能定性参考，不能据此反演裂纹长度/深度"

    # 只有 BX/BZ 同时有限的格点才参与轨迹与越界统计
    valid = np.isfinite(bx_all) & np.isfinite(bz_all)
    if not bool(valid.any()):
        return ButterflyData(
            curves=[], bx0=bx0, bz0=bz0, radius=radius, k=k,
            noise_bx=noise_bx, noise_bz=noise_bz, along_x=along_x,
            n_total=n_total, n_drawn=0, n_outside=0,
            note="；".join([
                direction_note,
                "无有效数据：BX/BZ 没有同时有效的格点，无法构建蝶形轨迹",
                common_note,
                *_radius_note(radius),
            ]),
        )

    # 越界统计用全部有效格点, 与抽稀无关
    dbx = bx_all[valid] - bx0
    dbz = bz_all[valid] - bz0
    n_outside = int(np.count_nonzero(np.hypot(dbx, dbz) > radius))

    row_ids, col_ids = _hotspot_index(result)
    id_map = row_ids if along_x else col_ids
    keep = sorted(i for i in id_map if 0 <= i < n_total)
    selected = _select_curve_indices(n_total, max_curves, keep)

    axis_all = x if along_x else y
    point_idx = _point_indices(axis_all.size, max_points)

    curves: list[ButterflyCurve] = []
    for idx in selected:
        if along_x:
            raw_bx = bx_all[idx, :]
            raw_bz = bz_all[idx, :]
            coord = float(y[idx])
        else:
            raw_bx = bx_all[:, idx]
            raw_bz = bz_all[:, idx]
            coord = float(x[idx])
        curves.append(ButterflyCurve(
            coord_mm=coord,
            axis_mm=axis_all[point_idx].copy(),
            bx=(raw_bx - bx0)[point_idx].copy(),
            bz=(raw_bz - bz0)[point_idx].copy(),
            hotspot_ids=tuple(sorted(id_map.get(idx, ()))),
        ))

    n_drawn = len(curves)
    return ButterflyData(
        curves=curves, bx0=bx0, bz0=bz0, radius=radius, k=k,
        noise_bx=noise_bx, noise_bz=noise_bz, along_x=along_x,
        n_total=n_total, n_drawn=n_drawn, n_outside=n_outside,
        note="；".join([
            direction_note,
            f"BX0={bx0:.4g} Gs，BZ0={bz0:.4g} Gs，阈值圆 R={radius:.4g} Gs"
            f"（k={k:.3g}）",
            f"共 {n_total} 条轨迹，绘制 {n_drawn} 条；"
            f"{n_outside} 个点超出阈值圆",
            common_note,
            *_radius_note(radius),
        ]),
    )


# ==================== 内部工具 ====================

def _finite_or_zero(value) -> float:
    """非有限值(含 None/字符串)一律按 0 处理, 避免 NaN 传进半径与文案。"""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.0
    return v if math.isfinite(v) else 0.0


def _nanmedian(values: np.ndarray) -> float:
    """有限值中位数; 没有有限值时返回 0.0(不告警)。"""
    vals = np.asarray(values, dtype=np.float64)
    vals = vals[np.isfinite(vals)]
    return float(np.median(vals)) if vals.size else 0.0


def _hotspot_index(result) -> tuple[dict[int, set[int]], dict[int, set[int]]]:
    """把热点 cells 归到行/列索引上, 返回 (行 → 热点编号, 列 → 热点编号)。"""
    row_ids: dict[int, set[int]] = {}
    col_ids: dict[int, set[int]] = {}
    for h in getattr(result, "hotspots", None) or []:
        try:
            hid = int(h.id)
        except (TypeError, ValueError):
            continue
        for cell in getattr(h, "cells", None) or []:
            if len(cell) < 2:
                continue
            r, c = int(cell[0]), int(cell[1])
            row_ids.setdefault(r, set()).add(hid)
            col_ids.setdefault(c, set()).add(hid)
    return row_ids, col_ids


def _select_curve_indices(total: int, max_curves: int,
                          keep: list[int]) -> list[int]:
    """按步长抽稀行/列索引; 含热点的行/列一律保留, 结果按原始顺序。

    超上限时从尾部裁掉非热点索引, 热点数本身超过上限则全部保留。
    """
    if total <= 0:
        return []
    limit = max(1, int(max_curves))
    if total <= limit:
        return list(range(total))
    stride = max(1, math.ceil(total / limit))
    idx = list(range(0, total, stride))
    if idx[-1] != total - 1:
        idx.append(total - 1)
    keep_set = set(keep)
    out = sorted(set(idx) | keep_set)
    while len(out) > limit:
        for pos in range(len(out) - 1, -1, -1):
            if out[pos] not in keep_set:
                out.pop(pos)
                break
        else:
            break
    return out


def _point_indices(n: int, max_points: int) -> np.ndarray:
    """等步长抽稀点索引; 末点未包含时追加, 保证轨迹收尾不被截断。"""
    if n <= 0:
        return np.empty(0, dtype=np.int64)
    limit = max(1, int(max_points))
    if n <= limit:
        return np.arange(n, dtype=np.int64)
    stride = max(1, math.ceil(n / limit))
    idx = list(range(0, n, stride))
    if idx[-1] != n - 1:
        idx.append(n - 1)
    return np.asarray(idx, dtype=np.int64)


def _radius_note(radius: float) -> list[str]:
    """半径不可用时的提示; 可用时返回空列表。"""
    if radius > 0.0:
        return []
    return ["噪声尺度为 0，阈值圆不可用"]
