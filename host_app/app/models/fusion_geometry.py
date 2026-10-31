"""热点几何 / 相对深度 / 深度标定（纯 numpy + stdlib，无 Qt）。

口径（不要过度解读）:
  - 等效长/宽与半峰宽都由阈值分割后的 score 分布估计, 是"信号等效尺寸",
    随灵敏度 k/平滑/分辨率变化, 不等同缺陷真实几何尺寸。
  - depth_index 是本次扫描内的相对指数: 最强热点为 1.0, 其余按峰值比例,
    只有一个热点时它必然是 1.0; 该口径只用于同一扫描内比较。
  - 只有套用标定文件后才给出 depth_mm_est(估计值), 超出标定范围标记为外推。
  - 不提供绝对深度, 不要把它当成实测坑深。

模块自检: PYTHONPATH=host_app python -c "import app.models.fusion_geometry"
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

CAL_MODELS = ("linear", "log", "power")
CAL_INPUTS = ("bz_peak_abs_gs", "mag_peak_gs", "score_peak")
# 深度代理量 → 标定文件里的 input 名称
BASIS_TO_INPUT = {"bz": "bz_peak_abs_gs", "mag": "mag_peak_gs"}

DEPTH_RELATIVE = "relative"
DEPTH_CALIBRATED = "calibrated"
# 分母保护: p_ref-p50 小于此值视为信号无动态范围
MIN_DYNAMIC_RANGE = 1e-9
# 半峰宽采样: 每侧点数上限(总点数 ≤200)
MAX_FWHM_SIDE = 99


# ==================== 深度标定 ====================

@dataclass
class DepthCalibration:
    """深度标定模型(预留接口): d = a·p+b(linear) / a·ln(p)+b(log) / a·p^c+b(power)。

    p 是热点深度代理量(Gs), d 是估计深度(mm)。系数与范围来自标定文件,
    超出 range 的结果只标注外推, 不改变数值。
    """

    model: str
    input: str
    a: float
    b: float = 0.0
    c: float = 1.0
    depth_unit: str = "mm"
    fit_r2: float | None = None
    n_samples: int = 0
    range: tuple[float, float] | None = None
    source: str = ""
    date: str = ""

    def apply(self, x: float) -> float:
        """套用模型; 定义域外(如 ln 的 p<=0)记 0, 结果截断到 >=0。"""
        if self.model not in CAL_MODELS:
            raise ValueError(f"未知标定模型 {self.model!r}")
        p = float(x)
        if not math.isfinite(p):
            return 0.0
        try:
            if self.model == "linear":
                d = self.a * p + self.b
            elif self.model == "log":
                d = self.a * math.log(p) + self.b
            else:  # power
                d = self.a * math.pow(p, self.c) + self.b
        except (ValueError, OverflowError):
            return 0.0
        if not math.isfinite(d):
            return 0.0
        return float(max(0.0, d))

    def in_range(self, x: float) -> bool:
        """输入是否落在标定范围内; 未声明 range 时视为不构成外推。"""
        p = float(x)
        if not math.isfinite(p):
            return False
        if self.range is None:
            return True
        lo, hi = float(self.range[0]), float(self.range[1])
        return bool(lo <= p <= hi)

    def describe(self) -> str:
        """一行标定摘要, 供界面信息条/表格显示。"""
        parts = [self.model]
        if self.fit_r2 is not None and math.isfinite(float(self.fit_r2)):
            parts.append(f"R²={float(self.fit_r2):.2f}")
        if self.n_samples > 0:
            parts.append(f"样本 {int(self.n_samples)}")
        if self.range is not None:
            parts.append(
                f"范围 {float(self.range[0]):g}–{float(self.range[1]):g} {self.depth_unit}")
        return " · ".join(parts)

    @classmethod
    def from_json(cls, path: str | Path) -> "DepthCalibration":
        """读取标定 JSON; 版本/模型/输入/系数非法时抛 ValueError(调用方保持相对模式)。"""
        try:
            text = Path(path).read_text(encoding="utf-8")
        except OSError as e:
            raise ValueError(f"标定文件读取失败: {e}") from e
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as e:
            raise ValueError(f"标定文件不是合法 JSON: {e}") from e
        if not isinstance(raw, dict):
            raise ValueError("标定文件顶层必须是 JSON 对象")

        version = raw.get("version")
        if (isinstance(version, bool) or not isinstance(version, (int, float))
                or float(version) != 1.0):
            raise ValueError(f"标定文件 version 必须为 1, 实际为 {version!r}")

        model = raw.get("model")
        if model not in CAL_MODELS:
            raise ValueError(f"未知标定模型 {model!r}; 支持 {', '.join(CAL_MODELS)}")
        cal_input = raw.get("input")
        if cal_input not in CAL_INPUTS:
            raise ValueError(f"未知标定输入 {cal_input!r}; 支持 {', '.join(CAL_INPUTS)}")

        coef = raw.get("coefficients")
        if not isinstance(coef, dict):
            raise ValueError("标定文件缺少 coefficients 对象")
        a = _finite_coef(coef, "a")
        b = _finite_coef(coef, "b", 0.0)
        c = _finite_coef(coef, "c", 1.0)

        rng = raw.get("range")
        if rng is None:
            range_v: tuple[float, float] | None = None
        else:
            if not isinstance(rng, (list, tuple)) or len(rng) != 2:
                raise ValueError("range 必须是 [下限, 上限]")
            lo = _finite_number(rng[0], "range[0]")
            hi = _finite_number(rng[1], "range[1]")
            if lo > hi:
                raise ValueError("range 下限大于上限")
            range_v = (lo, hi)

        fit_r2 = None
        if raw.get("fit_r2") is not None:
            fit_r2 = _finite_number(raw["fit_r2"], "fit_r2")

        n_samples = raw.get("n_samples", 0)
        if isinstance(n_samples, bool) or not isinstance(n_samples, (int, float)) \
                or not math.isfinite(float(n_samples)) or float(n_samples) < 0:
            raise ValueError("n_samples 必须是非负数")
        n_samples = int(n_samples)

        depth_unit = raw.get("depth_unit", "mm")
        source = raw.get("source", "")
        date = raw.get("date", "")
        for name, value in (("depth_unit", depth_unit), ("source", source), ("date", date)):
            if not isinstance(value, str):
                raise ValueError(f"{name} 必须是字符串")
        if depth_unit != "mm":
            raise ValueError("depth_unit 必须为 mm")

        return cls(
            model=str(model), input=str(cal_input), a=a, b=b, c=c,
            depth_unit=depth_unit, fit_r2=fit_r2, n_samples=n_samples,
            range=range_v, source=source, date=date,
        )


def _finite_number(value, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"标定字段 {name} 必须是数值")
    v = float(value)
    if not math.isfinite(v):
        raise ValueError(f"标定字段 {name} 必须是有限值")
    return v


def _finite_coef(coef: dict, key: str, default: float | None = None) -> float:
    if key not in coef:
        if default is None:
            raise ValueError(f"标定文件缺少 coefficients.{key}")
        return float(default)
    return _finite_number(coef[key], f"coefficients.{key}")


# ==================== 热点几何 ====================

@dataclass
class HotspotGeometry:
    """单个热点的信号等效几何与深度(相对指数/标定估计, 不是实测尺寸)。"""

    id: int
    cx_mm: float
    cy_mm: float
    angle_deg: float
    length_mm: float
    width_mm: float
    aspect: float
    equiv_diam_mm: float
    fwhm_long_mm: float | None
    fwhm_short_mm: float | None
    area_ratio: float
    depth_index: float
    depth_basis: str
    peak_proxy_gs: float
    depth_mm_est: float | None = None
    depth_source: str = DEPTH_RELATIVE
    extrapolated: bool = False
    note: str = ""


def compute_geometry(
    result, calibration: DepthCalibration | None = None
) -> dict[int, HotspotGeometry]:
    """按热点 cells 计算等效几何与深度, 返回 {hotspot_id: HotspotGeometry}。

    result 只需具备 grid/score/threshold/hotspots/features 属性
    (GridData.x/y/dx_mm/dy_mm, features.bz_corr/mag/valid_bz,
    剖面另需 features.bx_corr), 因此不反向依赖 fusion.py, 也不会循环导入。
    """
    g = result.grid
    f = result.features
    score = np.asarray(result.score, dtype=np.float64)
    x = np.asarray(g.x, dtype=np.float64)
    y = np.asarray(g.y, dtype=np.float64)
    dx = float(g.dx_mm)
    dy = float(g.dy_mm)
    hotspots = list(getattr(result, "hotspots", None) or [])
    if not hotspots or score.shape != (len(y), len(x)):
        return {}

    threshold = _float_or_nan(getattr(result, "threshold", float("nan")))
    # 权重基线: 阈值非有限(无动态范围)时退回全图中位数, 否则权重会全为 0
    w_base = threshold if math.isfinite(threshold) else _median(score)
    # 半峰宽基线: 阈值非有限时退回 0
    fwhm_base = threshold if math.isfinite(threshold) else 0.0

    bz_corr = np.asarray(f.bz_corr, dtype=np.float64)
    valid_bz = np.asarray(f.valid_bz, dtype=bool)
    mag = np.asarray(getattr(f, "mag", np.abs(bz_corr)), dtype=np.float64)
    valid_mag = np.isfinite(mag)

    area_total = float(x[-1] - x[0] + dx) * float(y[-1] - y[0] + dy)
    step = min(dx, dy) / 2.0

    items: list[dict] = []
    for h in hotspots:
        rows_cols = list(getattr(h, "cells", None) or [])
        if not rows_cols:
            continue
        rows = np.array([c[0] for c in rows_cols], dtype=np.int64)
        cols = np.array([c[1] for c in rows_cols], dtype=np.int64)
        px = x[cols]
        py = y[rows]
        sv = score[rows, cols]

        w = np.where(np.isfinite(sv), np.maximum(sv - w_base, 0.0), 0.0)
        total = float(w.sum())
        if total <= 0.0:
            # 权重全零(阈值≥峰值/常量图): 退回 cells 均值
            w = np.ones(rows.size, dtype=np.float64)
            total = float(w.sum())
        wn = w / total

        cx = float(np.sum(wn * px))
        cy = float(np.sum(wn * py))

        ddx = px - cx
        ddy = py - cy
        sxx = float(np.sum(wn * ddx * ddx))
        syy = float(np.sum(wn * ddy * ddy))
        sxy = float(np.sum(wn * ddx * ddy))
        _evals, evecs = np.linalg.eigh(np.array([[sxx, sxy], [sxy, syy]]))
        # eigh 按特征值升序排列, 第 2 列对应较大特征值 = 主轴方向
        vx = float(evecs[0, 1])
        vy = float(evecs[1, 1])
        if vx == 0.0 and vy == 0.0:
            vx, vy = 1.0, 0.0
        angle = _normalize_angle(math.degrees(math.atan2(vy, vx)))
        ct = math.cos(math.radians(angle))
        st = math.sin(math.radians(angle))

        # 单元中心在主/次轴上的投影范围, 再加一个格距修正
        tl = ddx * ct + ddy * st
        ts = -ddx * st + ddy * ct
        cell_long = dx * abs(ct) + dy * abs(st)
        cell_short = dx * abs(st) + dy * abs(ct)
        min_cell = min(dx, dy)
        length = max(float(tl.max() - tl.min()) + cell_long, min_cell)
        width = max(float(ts.max() - ts.min()) + cell_short, min_cell)
        aspect = float(length / width) if width > 0 else float("nan")

        area = float(h.area_mm2)
        equiv_diam = 2.0 * math.sqrt(area / math.pi) if area > 0 else float("nan")
        area_ratio = float(area / area_total) if area_total > 0 else 0.0

        # 深度代理: 热点内 |BZ_corr| 峰值; BZ 无效时退回两分量合成幅值
        vb = valid_bz[rows, cols] & np.isfinite(bz_corr[rows, cols])
        if bool(vb.any()):
            basis = "bz"
            proxy = float(np.max(np.abs(bz_corr[rows, cols][vb])))
        else:
            vm = valid_mag[rows, cols] & np.isfinite(mag[rows, cols])
            if bool(vm.any()):
                basis = "mag"
                proxy = float(np.max(mag[rows, cols][vm]))
            else:
                basis = "none"
                proxy = float("nan")

        items.append({
            "id": int(h.id), "cx_mm": cx, "cy_mm": cy, "angle_deg": angle,
            "length_mm": length, "width_mm": width, "aspect": aspect,
            "equiv_diam_mm": equiv_diam,
            "fwhm_long_mm": _fwhm(score, x, y, cx, cy, angle, fwhm_base, step),
            "fwhm_short_mm": _fwhm(score, x, y, cx, cy, angle + 90.0, fwhm_base, step),
            "area_ratio": area_ratio,
            "depth_basis": basis, "peak_proxy_gs": proxy,
        })

    # 全图基线: 按代理通道取 |值| 的中位数
    p50_basis = {
        "bz": _median_abs(bz_corr, valid_bz),
        "mag": _median_abs(mag, valid_mag),
    }
    proxies = [it["peak_proxy_gs"] for it in items if math.isfinite(it["peak_proxy_gs"])]
    p_ref = max(proxies) if proxies else float("nan")

    out: dict[int, HotspotGeometry] = {}
    for it in items:
        basis = it["depth_basis"]
        p = it["peak_proxy_gs"]
        p50 = p50_basis.get(basis, float("nan"))
        denom = p_ref - p50
        notes: list[str] = []
        if not math.isfinite(p):
            index = 0.0
            notes.append("无有效深度代理")
        elif not math.isfinite(p_ref) or not math.isfinite(p50) \
                or denom < MIN_DYNAMIC_RANGE:
            index = 0.0
            notes.append("信号动态范围不足")
        else:
            index = float(np.clip((p - p50) / denom, 0.0, 1.0))

        depth_mm: float | None = None
        source = DEPTH_RELATIVE
        extrapolated = False
        if calibration is not None:
            expected = BASIS_TO_INPUT.get(basis)
            if expected is None or calibration.input != expected:
                notes.append("标定输入不匹配")
            elif not math.isfinite(p):
                notes.append("深度代理无效")
            else:
                depth_mm = calibration.apply(p)
                source = DEPTH_CALIBRATED
                extrapolated = not calibration.in_range(p)
                if extrapolated:
                    notes.append("超出标定范围, 结果外推不可信")

        out[it["id"]] = HotspotGeometry(
            id=it["id"], cx_mm=it["cx_mm"], cy_mm=it["cy_mm"],
            angle_deg=it["angle_deg"], length_mm=it["length_mm"],
            width_mm=it["width_mm"], aspect=it["aspect"],
            equiv_diam_mm=it["equiv_diam_mm"],
            fwhm_long_mm=it["fwhm_long_mm"], fwhm_short_mm=it["fwhm_short_mm"],
            area_ratio=it["area_ratio"],
            depth_index=index, depth_basis=basis, peak_proxy_gs=p,
            depth_mm_est=depth_mm, depth_source=source,
            extrapolated=extrapolated, note="；".join(notes),
        )
    return out


def _float_or_nan(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("nan")


def _median(values: np.ndarray) -> float:
    vals = np.asarray(values, dtype=np.float64)
    vals = vals[np.isfinite(vals)]
    return float(np.median(vals)) if vals.size else 0.0


def _median_abs(values: np.ndarray, valid: np.ndarray) -> float:
    vals = np.abs(np.asarray(values, dtype=np.float64)[valid])
    vals = vals[np.isfinite(vals)]
    return float(np.median(vals)) if vals.size else float("nan")


def _normalize_angle(deg: float) -> float:
    """主轴角度归一到 (-90, 90]: 主轴是直线, ±180° 等价。"""
    a = (float(deg) + 90.0) % 180.0 - 90.0
    if a <= -90.0:
        a += 180.0
    return a


def _bilinear(score: np.ndarray, x: np.ndarray, y: np.ndarray,
              px: np.ndarray, py: np.ndarray) -> np.ndarray:
    """按 mm 坐标双线性采样 score; 超出网格的位置返回 NaN。"""
    nx, ny = len(x), len(y)
    fx = np.interp(px, x, np.arange(nx, dtype=np.float64))
    fy = np.interp(py, y, np.arange(ny, dtype=np.float64))
    inside = ((px >= x[0]) & (px <= x[-1]) & (py >= y[0]) & (py <= y[-1]))
    i0 = np.clip(np.floor(fx).astype(np.int64), 0, nx - 2)
    j0 = np.clip(np.floor(fy).astype(np.int64), 0, ny - 2)
    tx = np.clip(fx - i0, 0.0, 1.0)
    ty = np.clip(fy - j0, 0.0, 1.0)
    v00 = score[j0, i0]
    v01 = score[j0, i0 + 1]
    v10 = score[j0 + 1, i0]
    v11 = score[j0 + 1, i0 + 1]
    val = (v00 * (1.0 - tx) * (1.0 - ty) + v01 * tx * (1.0 - ty)
           + v10 * (1.0 - tx) * ty + v11 * tx * ty)
    val = np.where(inside, val, np.nan)
    return val


def _fwhm(score: np.ndarray, x: np.ndarray, y: np.ndarray,
          cx: float, cy: float, angle_deg: float, base: float,
          step: float) -> float | None:
    """过质心沿给定方向的双线性半峰宽; 找不到两侧交点时返回 None(不猜)。"""
    if not (math.isfinite(cx) and math.isfinite(cy) and math.isfinite(base)) \
            or step <= 0.0 or len(x) < 2 or len(y) < 2:
        return None
    span = max(float(x[-1] - x[0]), float(y[-1] - y[0]))
    n_side = int(min(MAX_FWHM_SIDE, max(1, math.floor(span / (2.0 * step)))))
    t = np.arange(-n_side, n_side + 1, dtype=np.float64) * step
    th = math.radians(float(angle_deg))
    vals = _bilinear(score, x, y, cx + t * math.cos(th), cy + t * math.sin(th))
    if not np.isfinite(vals).any():
        return None
    i0 = n_side  # t 升序, 质心在中间下标
    if not np.isfinite(vals[i0]):
        return None
    # 半峰基准必须用质心处的值: 同一行若还有更强的邻居热点,
    # 取整条线 nanmax 会把半峰抬高到邻居峰值, 弱热点就永远测不出宽度。
    peak = float(vals[i0])
    half = 0.5 * (peak + float(base))
    if vals[i0] < half:
        return None

    def crossing(direction: int) -> float | None:
        k = i0
        v = float(vals[k])
        while True:
            k2 = k + direction
            if k2 < 0 or k2 >= len(t):
                return None
            v2 = float(vals[k2])
            if not np.isfinite(v2):
                return None
            if v2 < half:
                frac = (v - half) / (v - v2) if (v - v2) > 0 else 0.0
                return float(t[k] + frac * (t[k2] - t[k]))
            k, v = k2, v2

    left = crossing(-1)
    right = crossing(1)
    if left is None or right is None:
        return None
    width = abs(right - left)
    return width if width > 0 else None


# ==================== 剖面 ====================

def profiles_at(
    result, along_x: bool, fixed_mm: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """按固定 Y(along_x=True)或固定 X 取一条剖面, 返回 (坐标, BZ, BX, score)。

    bz/bx/score 的形状是 (len(y), len(x)), 所以“坐标轴”和“索引轴”不是同一根:
      - along_x=True：固定 Y → 行索引取自 y, 返回坐标是 x;
      - along_x=False：固定 X → 列索引取自 x, 返回坐标是 y。
    两根轴的步长/长度不同时（如 x 步长 0.5、y 步长 1.0）混用会越界或取错行列。

    返回副本, 调用方修改绘图数据不会影响融合结果。
    """
    g = result.grid
    f = result.features
    coord = np.asarray(g.x if along_x else g.y, dtype=np.float64)
    index_axis = np.asarray(g.y if along_x else g.x, dtype=np.float64)
    fixed = _float_or_nan(fixed_mm)
    if math.isfinite(fixed):
        idx = int(np.argmin(np.abs(index_axis - fixed)))
    else:
        idx = len(index_axis) // 2
    bz = np.asarray(f.bz_corr, dtype=np.float64)
    bx = np.asarray(f.bx_corr, dtype=np.float64)
    score = np.asarray(result.score, dtype=np.float64)
    if along_x:
        return (coord.copy(), bz[idx, :].copy(), bx[idx, :].copy(),
                score[idx, :].copy())
    return (coord.copy(), bz[:, idx].copy(), bx[:, idx].copy(), score[:, idx].copy())
