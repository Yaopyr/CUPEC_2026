"""BX/BZ 交叉融合分析（纯 numpy，无 Qt）。

核心口径（不要过度解读）:
  - 联合异常分数 score = hypot(z_BZ, z_BX): 两通道各自按噪声尺度标准化后的
    无量纲统计检测分数, 不是物理量/概率/置信度。
  - 矢量幅值 mag = hypot(BZ_corr, BX_corr): 传感器处的漏磁扰动幅值(Gs),
    只能在同一扫描内相对比较。
  - 热点面积 = 阈值分割出的异常区面积, 随 k/平滑/分辨率变化, 不等同缺陷尺寸。
  - 等效长/宽与 depth_index 由 fusion_geometry 计算, 是"信号等效尺寸/相对深度指数",
    不是缺陷真实尺寸/绝对深度; 只有套用标定文件后才给出深度估计。
  - 通道贡献 = 异常区内 z_BZ² 与 z_BX² 的能量占比, 不是缺陷类型。
  - 物理口径: BZ 为法向分量, BX 为敏感轴平行平台 X 轴的切向分量(无 BY);
    因此 theta_deg = atan2(BZ_corr, BX_corr) 是漏磁矢量在 X–Z 平面内相对
    平台 X 轴的倾角, 不是俯视平面内的走向。

运行自检: PYTHONPATH=host_app python -m app.models.fusion
"""

from __future__ import annotations

import csv
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from app.models.baseline import BaselineCorrector
from app.models.fusion_geometry import (
    DEPTH_CALIBRATED,
    DEPTH_RELATIVE,
    DepthCalibration,
    HotspotGeometry,
    compute_geometry,
)
from app.utils.grid_utils import (
    GridData,
    cell_areas,
    connected_components,
    robust_threshold,
    robust_z,
    smooth_nan_mean_3x3,
)

MODE_JOINT = "joint"
MODE_MAG = "mag"
MODE_LABELS = {MODE_JOINT: "联合异常", MODE_MAG: "矢量幅值"}


@dataclass
class FusionParams:
    baseline_enabled: bool = True
    baseline_order: int = 3
    baseline_robust: bool = True
    mode: str = MODE_JOINT
    smooth: bool = False
    threshold_k: float = 3.5
    min_area_mm2: float = 5.0
    edge_mm: float = 2.0
    merge_gap_mm: float = 0.0
    max_hotspots: int = 50
    label_top: int = 20
    depth_calibration: DepthCalibration | None = None


@dataclass
class ChannelBaseline:
    applied: bool = False
    r_squared: float = 0.0
    rms_residual: float = 0.0
    n_valid: int = 0
    n_terms: int = 0
    message: str = ""


@dataclass
class Features:
    grid: GridData
    params: FusionParams
    bz_corr: np.ndarray
    bx_corr: np.ndarray
    valid_bz: np.ndarray
    valid_bx: np.ndarray
    valid_any: np.ndarray
    z_bz: np.ndarray
    z_bx: np.ndarray
    mag: np.ndarray
    score_joint: np.ndarray
    theta: np.ndarray
    baseline_bz: ChannelBaseline
    baseline_bx: ChannelBaseline
    noise_bz: float
    noise_bx: float
    r: float | None
    warnings: list[str] = field(default_factory=list)


@dataclass
class Hotspot:
    id: int
    x_mm: float
    y_mm: float
    peak_score: float
    bz_peak: float
    bx_peak: float
    z_bz: float
    z_bx: float
    contrib_bz: float | None
    contrib_bx: float | None
    area_mm2: float
    bbox_mm: tuple[float, float, float, float]
    n_cells: int
    channel_hint: str
    available: str
    theta_deg: float | None  # 峰值点漏磁矢量在 X–Z 平面内相对平台 X 轴的倾角
    merged_count: int = 1
    cells: list[tuple[int, int]] = field(default_factory=list)


@dataclass
class FusionResult:
    grid: GridData
    features: Features
    params: FusionParams
    mode: str
    score: np.ndarray
    threshold: float
    threshold_scale: float
    hotspots: list[Hotspot]
    warnings: list[str]
    conclusion: list[str] = field(default_factory=list)
    elapsed_s: float = 0.0
    geometry: dict[int, HotspotGeometry] = field(default_factory=dict)


# ==================== 去背景 / 特征 ====================

def _baseline_correct(
    values: np.ndarray,
    x: np.ndarray,
    y: np.ndarray,
    valid: np.ndarray,
    order: int,
    robust: bool,
    label: str,
) -> tuple[np.ndarray, ChannelBaseline]:
    clean = np.where(valid & np.isfinite(values), values, np.nan)
    n_valid = int(np.isfinite(clean).sum())
    n_terms = (int(order) + 1) * (int(order) + 2) // 2
    if n_valid < max(9, n_terms * 2):
        return clean, ChannelBaseline(
            applied=False, n_valid=n_valid, n_terms=n_terms,
            message=f"有效点不足({n_valid}<{max(9, n_terms * 2)}),未去背景")
    try:
        corr, _baseline, metrics = BaselineCorrector(
            order=int(order), robust=bool(robust)
        ).correct_grid_2d_with_metrics(x, y, clean)
    except (ValueError, np.linalg.LinAlgError, RuntimeError) as e:
        return clean, ChannelBaseline(
            applied=False, n_valid=n_valid, n_terms=n_terms,
            message=f"去背景失败: {e}")
    applied = metrics.get("n_valid", 0) >= metrics.get("n_terms", 1) * 2
    return corr, ChannelBaseline(
        applied=applied,
        r_squared=float(metrics.get("r_squared", 0.0)),
        rms_residual=float(metrics.get("rms_residual", 0.0)),
        n_valid=int(metrics.get("n_valid", n_valid)),
        n_terms=int(metrics.get("n_terms", n_terms)),
        message="" if applied else "有效点不足,未去背景",
    )


def _pearson(a: np.ndarray, b: np.ndarray, valid: np.ndarray) -> float | None:
    ok = valid & np.isfinite(a) & np.isfinite(b)
    va, vb = a[ok], b[ok]
    if va.size < 3 or np.std(va) < 1e-12 or np.std(vb) < 1e-12:
        return None
    return float(np.corrcoef(va, vb)[0, 1])


def prepare_features(g: GridData, p: FusionParams) -> Features:
    """去背景 + 稳健标准化 + 两个模式共用的特征。"""
    warnings = list(g.warnings)
    valid_bz = g.valid_bz & np.isfinite(g.bz)
    valid_bx = g.valid_bx & np.isfinite(g.bx)

    if p.baseline_enabled:
        bz_corr, info_bz = _baseline_correct(
            g.bz, g.x, g.y, valid_bz, p.baseline_order, p.baseline_robust, "BZ")
        bx_corr, info_bx = _baseline_correct(
            g.bx, g.x, g.y, valid_bx, p.baseline_order, p.baseline_robust, "BX")
    else:
        bz_corr = np.where(valid_bz, g.bz, np.nan)
        bx_corr = np.where(valid_bx, g.bx, np.nan)
        info_bz = ChannelBaseline(applied=False, message="已关闭")
        info_bx = ChannelBaseline(applied=False, message="已关闭")

    if p.baseline_enabled and not info_bz.applied:
        warnings.append(f"BZ 去背景跳过: {info_bz.message}")
    if p.baseline_enabled and not info_bx.applied:
        warnings.append(f"BX 去背景跳过: {info_bx.message}")

    valid_bz = np.isfinite(bz_corr)
    valid_bx = np.isfinite(bx_corr)
    valid_any = valid_bz | valid_bx
    if not valid_any.any():
        raise ValueError("BZ/BX 都没有有效数据")

    z_bz, _med_bz, noise_bz, ok_bz = robust_z(bz_corr, valid_bz)
    z_bx, _med_bx, noise_bx, ok_bx = robust_z(bx_corr, valid_bx)
    if valid_bz.any() and not ok_bz:
        warnings.append("BZ 几乎无变化(MAD≈0),该通道不提供异常信息")
    if valid_bx.any() and not ok_bx:
        warnings.append("BX 几乎无变化(MAD≈0),该通道不提供异常信息")

    # 单通道缺失处缺失分量按 0 计, 不因一个通道缺失丢掉另一个通道的异常
    zb = np.where(valid_bz, z_bz, 0.0)
    zx = np.where(valid_bx, z_bx, 0.0)
    score_joint = np.hypot(zb, zx)
    score_joint[~valid_any] = np.nan

    bz_f = np.where(valid_bz, bz_corr, 0.0)
    bx_f = np.where(valid_bx, bx_corr, 0.0)
    mag = np.hypot(bz_f, bx_f)
    mag[~valid_any] = np.nan

    theta = np.full(g.bz.shape, np.nan, dtype=np.float64)
    both = valid_bz & valid_bx
    theta[both] = np.arctan2(bz_corr[both], bx_corr[both])

    if not g.has_bx:
        warnings.append("BX 无有效数据，按 BZ 单通道分析，通道贡献不可用")
    if not g.has_bz:
        warnings.append("BZ 无有效数据，按 BX 单通道分析")
    cov_any = float(valid_any.mean())
    if cov_any < 0.5:
        warnings.append(f"有效覆盖率仅 {cov_any * 100:.1f}%，热点可靠性低")

    r = _pearson(bz_corr, bx_corr, both)
    if r is not None and abs(r) >= 0.95:
        warnings.append(
            f"BZ/BX 全图线性相关 r={r:.2f}（描述性；可能来自残余背景/共模漂移/真实相关场）")
    if g.z is not None:
        zz = g.z[np.isfinite(g.z)]
        if zz.size > 1 and float(np.std(zz)) > 0.5:
            warnings.append("Z 不恒定，按 XY 投影分析，结果可能失真")

    return Features(
        grid=g, params=p,
        bz_corr=bz_corr, bx_corr=bx_corr,
        valid_bz=valid_bz, valid_bx=valid_bx, valid_any=valid_any,
        z_bz=z_bz, z_bx=z_bx,
        mag=mag, score_joint=score_joint, theta=theta,
        baseline_bz=info_bz, baseline_bx=info_bx,
        noise_bz=float(noise_bz), noise_bx=float(noise_bx),
        r=r, warnings=warnings,
    )


def score_map(f: Features, mode: str) -> np.ndarray:
    if mode == MODE_MAG:
        return f.mag.copy()
    return f.score_joint.copy()


def _score_unit(mode: str) -> str:
    return " Gs" if mode == MODE_MAG else ""


# ==================== 热点 ====================

def _make_hotspot(
    cells: list[tuple[int, int]],
    score: np.ndarray,
    f: Features,
    g: GridData,
    areas: np.ndarray,
    mag_noise: float,
    merged_count: int = 1,
) -> Hotspot | None:
    if not cells:
        return None
    rc = np.asarray(cells, dtype=np.int64)
    rows, cols = rc[:, 0], rc[:, 1]
    vals = score[rows, cols]
    if not np.isfinite(vals).any():
        return None
    k = int(np.nanargmax(vals))
    r, c = int(rows[k]), int(cols[k])
    area = float(np.nansum(areas[rows, cols]))

    bz_p = float(f.bz_corr[r, c]) if f.valid_bz[r, c] else float("nan")
    bx_p = float(f.bx_corr[r, c]) if f.valid_bx[r, c] else float("nan")
    z_bz_p = float(f.z_bz[r, c]) if f.valid_bz[r, c] else float("nan")
    z_bx_p = float(f.z_bx[r, c]) if f.valid_bx[r, c] else float("nan")

    # 通道能量贡献: 热点区内 z² 求和
    zb = f.z_bz[rows, cols]
    zx = f.z_bx[rows, cols]
    zb = zb[np.isfinite(zb)]
    zx = zx[np.isfinite(zx)]
    e_bz = float(np.sum(zb ** 2)) if zb.size else 0.0
    e_bx = float(np.sum(zx ** 2)) if zx.size else 0.0
    has_bz = bool(f.valid_bz[rows, cols].any())
    has_bx = bool(f.valid_bx[rows, cols].any())
    if has_bz and has_bx and (e_bz + e_bx) > 0:
        contrib_bz = e_bz / (e_bz + e_bx)
        contrib_bx = e_bx / (e_bz + e_bx)
    elif has_bz and not has_bx:
        contrib_bz, contrib_bx = 1.0, None
    elif has_bx and not has_bz:
        contrib_bz, contrib_bx = None, 1.0
    else:
        contrib_bz = contrib_bx = None

    if has_bz and has_bx:
        available = "BZ+BX"
        if contrib_bz is not None and contrib_bz >= 0.65:
            hint = "BZ 较强"
        elif contrib_bx is not None and contrib_bx >= 0.65:
            hint = "BX 较强"
        else:
            hint = "双通道接近"
    elif has_bz:
        available, hint = "仅 BZ", "仅 BZ"
    else:
        available, hint = "仅 BX", "仅 BX"

    dx = g.dx_mm
    dy = g.dy_mm
    x_lo = float(g.x[cols].min() - dx / 2.0)
    x_hi = float(g.x[cols].max() + dx / 2.0)
    y_lo = float(g.y[rows].min() - dy / 2.0)
    y_hi = float(g.y[rows].max() + dy / 2.0)

    theta_deg = None
    if f.valid_bz[r, c] and f.valid_bx[r, c]:
        if f.mag[r, c] > mag_noise:
            theta_deg = float(np.degrees(np.arctan2(f.bz_corr[r, c], f.bx_corr[r, c])))

    return Hotspot(
        id=0, x_mm=float(g.x[c]), y_mm=float(g.y[r]),
        peak_score=float(vals[k]),
        bz_peak=bz_p, bx_peak=bx_p, z_bz=z_bz_p, z_bx=z_bx_p,
        contrib_bz=contrib_bz, contrib_bx=contrib_bx,
        area_mm2=area, bbox_mm=(x_lo, y_lo, x_hi - x_lo, y_hi - y_lo),
        n_cells=len(cells), channel_hint=hint, available=available,
        theta_deg=theta_deg, merged_count=merged_count, cells=list(cells),
    )


def _box_gap(a: Hotspot, b: Hotspot) -> float:
    ax0, ay0, aw, ah = a.bbox_mm
    bx0, by0, bw, bh = b.bbox_mm
    gx = max(0.0, max(ax0, bx0) - min(ax0 + aw, bx0 + bw))
    gy = max(0.0, max(ay0, by0) - min(ay0 + ah, by0 + bh))
    return float(np.hypot(gx, gy))


def detect_hotspots(
    score: np.ndarray, f: Features, g: GridData, p: FusionParams
) -> tuple[list[Hotspot], float, float]:
    """返回 (hotspots, threshold T, robust scale)。"""
    valid = np.isfinite(score) & f.valid_any
    x, y = g.x, g.y
    if len(x) < 2 or len(y) < 2:
        return [], float("inf"), 0.0
    edge_x = max(float(p.edge_mm), g.dx_mm)
    edge_y = max(float(p.edge_mm), g.dy_mm)
    edge_mask = (
        (x[None, :] < x[0] + edge_x) | (x[None, :] > x[-1] - edge_x)
        | (y[:, None] < y[0] + edge_y) | (y[:, None] > y[-1] - edge_y)
    )
    valid_detect = valid & ~edge_mask
    med, scale, thr, ok = robust_threshold(score, valid_detect, p.threshold_k)
    if not ok:
        return [], thr, scale

    mask = valid_detect & (score >= thr)
    comps = connected_components(mask)
    if not comps:
        return [], thr, scale

    areas = cell_areas(x, y)
    mag_valid = np.isfinite(f.mag)
    mag_noise = 0.0
    if mag_valid.any():
        mv = f.mag[mag_valid]
        mag_noise = float(np.median(mv) + 1.4826 * np.median(np.abs(mv - np.median(mv))))

    raw: list[Hotspot] = []
    for cells in comps:
        h = _make_hotspot(cells, score, f, g, areas, mag_noise)
        if h is not None and h.area_mm2 >= float(p.min_area_mm2):
            raw.append(h)
    if not raw:
        return [], thr, scale

    # 可选: bbox 间距 ≤ merge_gap 的邻近分量合并(默认关)
    if p.merge_gap_mm and p.merge_gap_mm > 0:
        raw.sort(key=lambda h: h.peak_score, reverse=True)
        merged: list[Hotspot] = []
        for h in raw:
            target = None
            for m in merged:
                if _box_gap(m, h) <= float(p.merge_gap_mm):
                    target = m
                    break
            if target is None:
                merged.append(h)
            else:
                union = list(set(target.cells) | set(h.cells))
                nh = _make_hotspot(union, score, f, g, areas, mag_noise,
                                   merged_count=target.merged_count + h.merged_count)
                if nh is not None:
                    merged[merged.index(target)] = nh
        raw = merged

    raw.sort(key=lambda h: h.peak_score, reverse=True)
    out = raw[: max(1, int(p.max_hotspots))]
    for i, h in enumerate(out, start=1):
        h.id = i
    return out, thr, scale


# ==================== 几何挂接 ====================

def _scan_area_mm2(g: GridData) -> float:
    """扫描区面积(mm²), 与 compute_geometry 内 area_ratio 的分母口径一致。"""
    return float(g.x[-1] - g.x[0] + g.dx_mm) * float(g.y[-1] - g.y[0] + g.dy_mm)


def large_area_warnings(
    geometry: dict[int, HotspotGeometry],
    scan_area_mm2: float,
    ratio_threshold: float = 0.05,
    baseline_order: int = 3,
) -> list[str]:
    """异常区占扫描面积过大时提示: N 阶基线可能吸收大范围缺陷。"""
    if not geometry or not np.isfinite(scan_area_mm2) or scan_area_mm2 <= 0:
        return []
    out: list[str] = []
    for gid, geo in sorted(geometry.items()):
        ratio = float(geo.area_ratio)
        if not np.isfinite(ratio) or ratio <= float(ratio_threshold):
            continue
        out.append(
            f"热点 #{gid} 异常区占扫描面积 {ratio * 100:.1f}%，"
            f"{int(baseline_order)} 阶基线可能吸收大范围缺陷，尺寸/深度仅供参考")
    return out


# ==================== 结论 ====================

def _contrib_text(h: Hotspot) -> str:
    if h.contrib_bz is not None and h.contrib_bx is not None:
        return f"BZ {h.contrib_bz * 100:.0f}% / BX {h.contrib_bx * 100:.0f}%"
    if h.contrib_bz is not None:
        return "仅 BZ 有效"
    if h.contrib_bx is not None:
        return "仅 BX 有效"
    return "—"


def _depth_size_lines(r: FusionResult) -> list[str]:
    """结论里的深度/尺寸口径行: 未标定或标定全不适用时只给相对指数。"""
    cal = r.params.depth_calibration
    n_calibrated = sum(
        1 for g in r.geometry.values() if g.depth_source == DEPTH_CALIBRATED)
    n_relative = sum(
        1 for g in r.geometry.values() if g.depth_source == DEPTH_RELATIVE)
    n_extrapolated = sum(
        1 for g in r.geometry.values() if bool(getattr(g, "extrapolated", False)))
    if cal is None:
        depth = "深度：相对指数（未标定，仅本次扫描内比较）"
    elif n_calibrated == 0:
        # 有标定文件但没有任何热点能用(输入不匹配/代理量无效): 不能说成"标定后估计"
        depth = "深度：标定不适用（按相对指数，仅本次扫描内比较）"
    else:
        parts = [cal.model]
        if cal.fit_r2 is not None and np.isfinite(float(cal.fit_r2)):
            parts.append(f"R²={float(cal.fit_r2):.2f}")
        if int(cal.n_samples) > 0:
            parts.append(f"样本 {int(cal.n_samples)}")
        depth = f"深度：标定后估计（{'，'.join(parts)}）"
        if n_relative > 0:
            depth += "；部分热点标定不适用"
        if n_extrapolated > 0:
            depth += f"；{n_extrapolated} 个热点超出标定范围（外推）"

    size = "尺寸：信号等效 L×W（随 k/平滑/分辨率变化）"
    if r.hotspots:
        geo = r.geometry.get(r.hotspots[0].id)
        if geo is not None and np.isfinite(geo.length_mm) and np.isfinite(geo.width_mm):
            size += f"，最强 #{geo.id} ≈ {geo.length_mm:.1f}×{geo.width_mm:.1f}mm"
    return [depth, size]


def format_conclusion(r: FusionResult) -> list[str]:
    g, f, p = r.grid, r.features, r.params
    unit = _score_unit(r.mode)
    lines: list[str] = []
    lines.append(
        f"数据：{len(g.y)}×{len(g.x)} 网格 · 覆盖率 BZ {g.coverage_bz * 100:.1f}% / "
        f"BX {g.coverage_bx * 100:.1f}% · 分辨率 {g.dx_mm:g}×{g.dy_mm:g}mm")
    mode_label = MODE_LABELS.get(r.mode, r.mode)
    if r.hotspots:
        lines.append(
            f"融合：{mode_label} · 灵敏度 k={p.threshold_k:g}"
            f"（阈值 T={r.threshold:.3g}{unit}）· 异常热点 {len(r.hotspots)} 处")
        h = r.hotspots[0]
        lines.append(
            f"最强：#1 ({h.x_mm:.1f}, {h.y_mm:.1f})mm · 峰值 score {h.peak_score:.3g}{unit} · "
            f"异常区 {h.area_mm2:.1f}mm² · 能量 {_contrib_text(h)}")
    else:
        lines.append(
            f"融合：{mode_label} · 灵敏度 k={p.threshold_k:g} · 未发现超过阈值的异常区")
        finite = r.score[np.isfinite(r.score)]
        if finite.size:
            if np.isfinite(r.threshold):
                lines.append(
                    f"当前最大值 score={float(finite.max()):.3g}{unit}，"
                    f"阈值 T={r.threshold:.3g}{unit}")
            else:
                lines.append(
                    f"当前最大值 score={float(finite.max()):.3g}{unit}，"
                    "数据几乎无变化（无有效阈值）")
        else:
            lines.append("当前没有可用的融合分数")
    lines.extend(_depth_size_lines(r))
    lines.append("提示：结果为本次扫描内的相对异常检测，异常区面积不等同于缺陷的实际尺寸。")
    for w in r.warnings:
        if any(k in w for k in ("BX 无有效", "BZ 无有效", "去背景跳过", "覆盖率仅", "分箱", "基线可能吸收")):
            lines.append(f"注意：{w}")
    return lines


# ==================== 主入口 ====================

def analyze(g: GridData, p: FusionParams, features: Features | None = None) -> FusionResult:
    import time
    t0 = time.perf_counter()
    f = features if features is not None else prepare_features(g, p)
    mode = p.mode if p.mode in (MODE_JOINT, MODE_MAG) else MODE_JOINT
    score_raw = score_map(f, mode)
    valid = np.isfinite(score_raw) & f.valid_any
    score = smooth_nan_mean_3x3(score_raw, valid) if p.smooth else score_raw
    hotspots, thr, scale = detect_hotspots(score, f, g, p)
    warnings = list(f.warnings)
    if not hotspots:
        if np.isfinite(thr):
            finite = score[np.isfinite(score)]
            mx = float(finite.max()) if finite.size else float("nan")
            warnings.append(
                f"未发现超过阈值的异常区；最大 score={mx:.3g}，阈值 T={thr:.3g}；"
                "可降低灵敏度 k 或检查数据质量")
        else:
            warnings.append("数据几乎无变化，无法区分噪声与异常")
    res = FusionResult(
        grid=g, features=f, params=p, mode=mode,
        score=score, threshold=thr, threshold_scale=scale,
        hotspots=hotspots, warnings=warnings,
        elapsed_s=time.perf_counter() - t0,
    )
    res.geometry = compute_geometry(res, p.depth_calibration)
    res.warnings.extend(large_area_warnings(
        res.geometry, _scan_area_mm2(g), baseline_order=p.baseline_order))
    res.conclusion = format_conclusion(res)
    return res


# ==================== 导出 ====================

def _fmt(v: float, nd: int = 4) -> str:
    if v is None or not np.isfinite(v):
        return "nan"
    return f"{float(v):.{nd}g}"


# 热点 CSV 追加的几何/深度列(只能追加在旧列之后, 不改旧列顺序)
HOTSPOT_GEOMETRY_COLUMNS = (
    "cx_mm", "cy_mm", "angle_deg", "length_mm", "width_mm", "aspect",
    "fwhm_long_mm", "fwhm_short_mm", "area_ratio", "depth_index",
    "depth_mm_est", "depth_basis", "depth_source", "extrapolated",
)


def _geometry_columns(geo: HotspotGeometry | None) -> list:
    """一个热点的几何列; 无 geometry 时数值列写 nan, 文本列留空。"""
    if geo is None:
        return ["nan"] * 11 + ["", "", ""]
    return [
        _fmt(geo.cx_mm), _fmt(geo.cy_mm), _fmt(geo.angle_deg),
        _fmt(geo.length_mm), _fmt(geo.width_mm), _fmt(geo.aspect),
        _fmt(geo.fwhm_long_mm), _fmt(geo.fwhm_short_mm),
        _fmt(geo.area_ratio), _fmt(geo.depth_index),
        _fmt(geo.depth_mm_est),
        geo.depth_basis, geo.depth_source, int(geo.extrapolated),
    ]


def export_grid_csv(path: str, r: FusionResult) -> int:
    g = r.grid
    id_grid = np.zeros(g.shape, dtype=np.int64)
    for h in r.hotspots:
        for rr, cc in h.cells:
            id_grid[rr, cc] = h.id
    z_grid = g.z if g.z is not None else np.zeros(g.shape)
    n = 0
    with open(path, "w", newline="", encoding="utf-8") as fp:
        w = csv.writer(fp)
        w.writerow(["X(mm)", "Y(mm)", "Z(mm)", "BZ_raw(Gs)", "BX_raw(Gs)",
                    "BZ_corr(Gs)", "BX_corr(Gs)", "|B|(Gs)", "score", "hotspot_id"])
        for ri in range(len(g.y)):
            for ci in range(len(g.x)):
                w.writerow([
                    _fmt(g.x[ci]), _fmt(g.y[ri]), _fmt(z_grid[ri, ci]),
                    _fmt(g.bz[ri, ci]), _fmt(g.bx[ri, ci]),
                    _fmt(r.features.bz_corr[ri, ci]), _fmt(r.features.bx_corr[ri, ci]),
                    _fmt(r.features.mag[ri, ci]), _fmt(r.score[ri, ci]),
                    int(id_grid[ri, ci]),
                ])
                n += 1
    return n


def export_hotspots_csv(path: str, r: FusionResult) -> int:
    p = r.params
    with open(path, "w", newline="", encoding="utf-8") as fp:
        w = csv.writer(fp)
        w.writerow([
            "id", "x_mm", "y_mm", "peak_score", "area_mm2",
            "bbox_x0", "bbox_y0", "bbox_w", "bbox_h",
            "bz_peak_Gs", "bx_peak_Gs", "z_bz", "z_bx",
            "contrib_bz", "contrib_bx", "channel_hint", "available",
            "theta_deg", "n_cells", "merged_count",
            "mode", "k", "threshold", "baseline", "order", "smooth", "min_area_mm2", "edge_mm",
        ] + list(HOTSPOT_GEOMETRY_COLUMNS))
        for h in r.hotspots:
            x0, y0, bw, bh = h.bbox_mm
            w.writerow([
                h.id, _fmt(h.x_mm), _fmt(h.y_mm), _fmt(h.peak_score), _fmt(h.area_mm2),
                _fmt(x0), _fmt(y0), _fmt(bw), _fmt(bh),
                _fmt(h.bz_peak), _fmt(h.bx_peak), _fmt(h.z_bz), _fmt(h.z_bx),
                _fmt(h.contrib_bz) if h.contrib_bz is not None else "",
                _fmt(h.contrib_bx) if h.contrib_bx is not None else "",
                h.channel_hint, h.available,
                _fmt(h.theta_deg) if h.theta_deg is not None else "",
                h.n_cells, h.merged_count,
                r.mode, p.threshold_k, _fmt(r.threshold),
                int(p.baseline_enabled), p.baseline_order, int(p.smooth),
                p.min_area_mm2, p.edge_mm,
            ] + _geometry_columns(r.geometry.get(h.id)))
    return len(r.hotspots)


# ==================== 自检 ====================

def _synthetic_grid(nx: int = 80, ny: int = 60) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    xs = np.arange(nx, dtype=np.float64) * 1.0
    ys = np.arange(ny, dtype=np.float64) * 1.0
    xx, yy = np.meshgrid(xs, ys)
    bz = 100.0 + 0.05 * xx - 0.02 * yy
    bx = 10.0 - 0.01 * xx + 0.03 * yy
    # 缺陷 A: BZ 主导
    bz -= 8.0 * np.exp(-((xx - 25.0) ** 2 + (yy - 20.0) ** 2) / (2 * 1.5 ** 2))
    bx += 4.0 * np.exp(-((xx - 25.0) ** 2 + (yy - 20.0) ** 2) / (2 * 2.0 ** 2))
    # 缺陷 B: BX 主导
    bz -= 2.0 * np.exp(-((xx - 55.0) ** 2 + (yy - 35.0) ** 2) / (2 * 2.0 ** 2))
    bx -= 7.0 * np.exp(-((xx - 55.0) ** 2 + (yy - 35.0) ** 2) / (2 * 1.2 ** 2))
    # 真实探头噪声(没有噪声时 MAD 只剩数值残差, z 会爆炸)
    rng = np.random.default_rng(1)
    bz += rng.normal(0.0, 0.05, bz.shape)
    bx += rng.normal(0.0, 0.05, bx.shape)
    # NaN 洞
    bz[48:51, 68:71] = np.nan
    bx[48:51, 68:71] = np.nan
    return xs, ys, bz, bx


def _self_check() -> None:
    from app.utils.csv_io import read_csv_columns, resolve_field_columns
    from app.utils.grid_utils import points_to_grid

    xs, ys, bz, bx = _synthetic_grid()
    xx, yy = np.meshgrid(xs, ys)
    x = xx.ravel()
    y = yy.ravel()
    z = np.zeros_like(x)
    bzf = bz.ravel()
    bxf = bx.ravel()

    # 打乱 + 重复点 + 一个 inf 坐标
    rng = np.random.default_rng(0)
    order = rng.permutation(len(x))
    x, y, z, bzf, bxf = x[order], y[order], z[order], bzf[order], bxf[order]
    x = np.concatenate([x, x[:10], [np.inf]])
    y = np.concatenate([y, y[:10], [0.0]])
    z = np.concatenate([z, z[:10], [0.0]])
    bzf = np.concatenate([bzf, bzf[:10], [1.0]])
    bxf = np.concatenate([bxf, bxf[:10], [1.0]])

    g = points_to_grid(x, y, bzf, bxf, z=z, source="synthetic")
    assert g.shape == (60, 80), g.shape
    assert g.n_duplicate == 10
    assert g.n_invalid == 1
    # 重复点均值: 抽一格核对
    assert abs(g.bz[20, 25] - (-8.0 + 100.0 + 0.05 * 25 - 0.02 * 20 + 4.0 * 0.0)) < 0.8
    # 洞保持 NaN
    assert np.isnan(g.bz[49, 69]) and np.isnan(g.bx[49, 69])

    p = FusionParams()
    r = analyze(g, p)
    assert len(r.hotspots) >= 2, [h.peak_score for h in r.hotspots]
    hs = sorted(r.hotspots, key=lambda h: (h.x_mm - 25) ** 2 + (h.y_mm - 20) ** 2)
    a = hs[0]
    assert np.hypot(a.x_mm - 25, a.y_mm - 20) < 2.5, (a.x_mm, a.y_mm)
    assert a.contrib_bz is not None and a.contrib_bz > 0.55, a.contrib_bz
    hs2 = sorted(r.hotspots, key=lambda h: (h.x_mm - 55) ** 2 + (h.y_mm - 35) ** 2)
    b = hs2[0]
    assert np.hypot(b.x_mm - 55, b.y_mm - 35) < 2.5, (b.x_mm, b.y_mm)
    assert b.contrib_bx is not None and b.contrib_bx > 0.55, b.contrib_bx
    assert r.threshold_scale > 0
    assert any("未发现" not in line for line in r.conclusion)
    text = "\n".join(r.conclusion)
    for bad in ("3.5σ", "缺陷强度", "置信度", "p 值"):
        assert bad not in text, bad

    # 单通道退化
    bx_nan = np.full_like(g.bx, np.nan)
    g2 = type(g)(x=g.x, y=g.y, bz=g.bz, bx=bx_nan,
                 valid_bz=g.valid_bz, valid_bx=np.isfinite(bx_nan),
                 z=g.z, source="bz-only", dx_mm=g.dx_mm, dy_mm=g.dy_mm,
                 n_input=g.n_input)
    r2 = analyze(g2, p)
    assert r2.hotspots, "仅 BZ 也应能检出异常"
    assert any("BX" in w for w in r2.warnings)
    assert all(h.contrib_bx is None for h in r2.hotspots)

    # 常量: 无热点
    g3 = type(g)(x=g.x, y=g.y, bz=np.zeros_like(g.bz), bx=np.zeros_like(g.bx),
                 valid_bz=np.ones_like(g.valid_bz), valid_bx=np.ones_like(g.valid_bx),
                 z=g.z, source="const", dx_mm=g.dx_mm, dy_mm=g.dy_mm, n_input=g.n_input)
    r3 = analyze(g3, p)
    assert not r3.hotspots
    assert any("未发现" in line for line in r3.conclusion)

    # Y 向 CSV 行序(x 外层/y 内层) + CSV 往返
    with tempfile.TemporaryDirectory() as td:
        pth = Path(td) / "y_scan.csv"
        with open(pth, "w", newline="", encoding="utf-8-sig") as fp:
            w = csv.writer(fp)
            w.writerow(["X(mm)", "Y(mm)", "Z(mm)", "BZ(Gs)", "BX(Gs)"])
            for xi in xs:
                for yi in ys:
                    w.writerow([xi, yi, 0.0, 100.0 + 0.05 * xi - 0.02 * yi,
                                10.0 - 0.01 * xi + 0.03 * yi])
        d = read_csv_columns(str(pth))
        cols = resolve_field_columns(d.columns)
        assert cols["bx"] == "BX(Gs)" and not cols["bx_missing"]
        g4 = points_to_grid(
            d.columns[cols["x"]], d.columns[cols["y"]],
            d.columns[cols["bz"]], d.columns[cols["bx"]],
            d.columns[cols["z"]])
        assert g4.shape == (60, 80)
        assert np.allclose(g4.bz, 100.0 + 0.05 * np.meshgrid(xs, ys)[0] - 0.02 * np.meshgrid(xs, ys)[1])

        out_grid = Path(td) / "fused.csv"
        out_hot = Path(td) / "hot.csv"
        n = export_grid_csv(str(out_grid), r)
        assert n == 60 * 80
        nh = export_hotspots_csv(str(out_hot), r)
        assert nh == len(r.hotspots)
        back = read_csv_columns(str(out_grid))
        assert back.n_rows == n and "score" in back.columns
        hot_back = read_csv_columns(str(out_hot))
        assert hot_back.n_rows == nh

    print("fusion self-check OK — hotspots:", len(r.hotspots),
          "threshold:", round(r.threshold, 3),
          "conclusion:", " | ".join(r.conclusion[:2]))


if __name__ == "__main__":
    _self_check()
