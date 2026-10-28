"""网格化与稳健统计工具 — 融合分析页共用（纯 numpy，无 Qt）。

坐标约定:
    x: (nx,) mm, 升序; y: (ny,) mm, 升序
    grid: (ny, nx), 行=Y, 列=X, NaN 表示无效

BZ/BX 各自独立掩码: 一个通道缺失时不能丢掉另一个通道的有效数据。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import numpy as np

# 分析网格硬上限: 20 万点扫描留余量, 同时避免多张 float64 网格 + 基线 Vandermonde
# 把内存推到几百 MB。超过则按 histogram2d 分箱。
MAX_GRID_CELLS = 250_000
BIN_MAX = 200
# 稳健尺度的绝对下限(Gs): 低于此值视为去背景后的数值残差, 避免 z 分数爆炸。
# 实际探头噪声远高于 1e-4 Gs, 该下限只拦"完美平面"这类人工/仿真数据。
MIN_SCALE = 1e-4


@dataclass
class GridData:
    x: np.ndarray                    # (nx,) mm
    y: np.ndarray                    # (ny,) mm
    bz: np.ndarray                   # (ny, nx) Gs
    bx: np.ndarray                   # (ny, nx) Gs
    valid_bz: np.ndarray             # (ny, nx) bool
    valid_bx: np.ndarray             # (ny, nx) bool
    z: np.ndarray | None = None      # (ny, nx) 格内平均 Z, 可选
    source: str = ""
    binned: bool = False
    dx_mm: float = 1.0
    dy_mm: float = 1.0
    n_input: int = 0
    n_duplicate: int = 0
    n_invalid: int = 0
    warnings: list[str] = field(default_factory=list)

    @property
    def shape(self) -> tuple[int, int]:
        return self.bz.shape

    @property
    def valid_any(self) -> np.ndarray:
        return self.valid_bz | self.valid_bx

    @property
    def coverage_bz(self) -> float:
        return float(self.valid_bz.mean()) if self.valid_bz.size else 0.0

    @property
    def coverage_bx(self) -> float:
        return float(self.valid_bx.mean()) if self.valid_bx.size else 0.0

    @property
    def coverage_both(self) -> float:
        return float((self.valid_bz & self.valid_bx).mean()) if self.valid_bz.size else 0.0

    @property
    def has_bz(self) -> bool:
        return bool(self.valid_bz.any())

    @property
    def has_bx(self) -> bool:
        return bool(self.valid_bx.any())


def _step(a: np.ndarray) -> float:
    return float(np.median(np.diff(a))) if len(a) > 1 else 1.0


def grid_from_arrays(
    x: np.ndarray,
    y: np.ndarray,
    bz: np.ndarray,
    bx: np.ndarray,
    z: np.ndarray | None = None,
    *,
    source: str = "",
    warnings: list[str] | None = None,
) -> GridData:
    """从已经对齐的规则网格构造 GridData（当前扫描 / 网格化后的 CSV）。

    x/y 必须严格递增；bz/bx 形状必须为 (len(y), len(x))。
    """
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    bz = np.asarray(bz, dtype=np.float64)
    bx = np.asarray(bx, dtype=np.float64)
    if bz.shape != (len(y), len(x)) or bx.shape != bz.shape:
        raise ValueError(f"网格形状不匹配: x={x.shape}, y={y.shape}, bz={bz.shape}, bx={bx.shape}")
    if len(x) < 2 or len(y) < 2:
        raise ValueError("至少需要两行/两列有效数据（2D 融合）")
    if np.any(np.diff(x) <= 0) or np.any(np.diff(y) <= 0):
        raise ValueError("X/Y 坐标必须严格递增")

    bz = np.where(np.isfinite(bz), bz, np.nan)
    bx = np.where(np.isfinite(bx), bx, np.nan)
    if z is not None:
        z = np.asarray(z, dtype=np.float64)
        if z.shape != bz.shape:
            raise ValueError("Z 网格形状不匹配")
        z = np.where(np.isfinite(z), z, np.nan)
    return GridData(
        x=x, y=y, bz=bz, bx=bx,
        valid_bz=np.isfinite(bz), valid_bx=np.isfinite(bx),
        z=z, source=source,
        dx_mm=_step(x), dy_mm=_step(y),
        n_input=int(np.isfinite(bz).sum() + np.isfinite(bx).sum()),
        warnings=list(warnings or []),
    )


def points_to_grid(
    x: np.ndarray,
    y: np.ndarray,
    bz: np.ndarray,
    bx: np.ndarray,
    z: np.ndarray | None = None,
    *,
    source: str = "",
    max_cells: int = MAX_GRID_CELLS,
    bin_max: int = BIN_MAX,
) -> GridData:
    """散点/CSV 行 → 规则网格。

    规则网格按坐标 bincount 求和/计数取均值(重复点自然平均)；唯一轴乘积过大时
    用 histogram2d 分箱。绝不 reshape —— Y 向扫描导出的行序是 x 外层/y 内层。
    """
    x = np.asarray(x, dtype=np.float64).ravel()
    y = np.asarray(y, dtype=np.float64).ravel()
    bz = np.asarray(bz, dtype=np.float64).ravel()
    bx = np.asarray(bx, dtype=np.float64).ravel()
    z = None if z is None else np.asarray(z, dtype=np.float64).ravel()
    if not (len(x) == len(y) == len(bz) == len(bx)) or (z is not None and len(z) != len(x)):
        raise ValueError("列长度不一致")

    valid_xy = np.isfinite(x) & np.isfinite(y)
    n_input = int(len(x))
    n_invalid = int((~valid_xy).sum())
    if valid_xy.sum() < 4:
        raise ValueError("有效坐标点不足（至少 4 个点）")

    xr = np.round(x, 6)
    yr = np.round(y, 6)
    xu, x_inv = np.unique(xr[valid_xy], return_inverse=True)
    yu, y_inv = np.unique(yr[valid_xy], return_inverse=True)
    nx, ny = len(xu), len(yu)
    if nx < 2 or ny < 2:
        raise ValueError("至少需要两行/两列有效数据（2D 融合）")

    warnings: list[str] = []

    if nx * ny <= max_cells:
        n_cells = nx * ny
        # 全长度映射, 无效坐标填 -1; 与各字段的 finite 掩码对齐
        flat_full = np.full(len(x), -1, dtype=np.int64)
        flat_full[valid_xy] = y_inv.astype(np.int64) * nx + x_inv.astype(np.int64)
        cnt_any = np.bincount(flat_full[valid_xy], minlength=n_cells)
        n_duplicate = int(valid_xy.sum() - np.count_nonzero(cnt_any))

        def _mean_grid(values: np.ndarray) -> np.ndarray:
            ok = valid_xy & np.isfinite(values)
            idx = flat_full[ok]
            sums = np.bincount(idx, weights=values[ok], minlength=n_cells)
            cnts = np.bincount(idx, minlength=n_cells)
            out = np.full(n_cells, np.nan, dtype=np.float64)
            nz = cnts > 0
            out[nz] = sums[nz] / cnts[nz]
            return out.reshape(ny, nx)

        bz_grid = _mean_grid(bz)
        bx_grid = _mean_grid(bx)
        z_grid = _mean_grid(z) if z is not None else None
        binned = False
    else:
        # 分箱：用 0.1~99.9 分位避免离群坐标把范围拉爆
        def _range(v: np.ndarray) -> tuple[float, float]:
            vv = v[np.isfinite(v)]
            if vv.size == 0:
                return 0.0, 1.0
            lo, hi = np.percentile(vv, [0.1, 99.9])
            if not np.isfinite(lo) or not np.isfinite(hi) or hi - lo < 1e-12:
                lo, hi = float(vv.min()), float(vv.max())
                if hi - lo < 1e-12:
                    hi = lo + 1.0
            return float(lo), float(hi)

        x_lo, x_hi = _range(xr[valid_xy])
        y_lo, y_hi = _range(yr[valid_xy])
        bins_x = min(bin_max, max(20, int(np.sqrt(max_cells))))
        bins_y = min(bin_max, max(20, max_cells // bins_x))
        xe = np.linspace(x_lo, x_hi, bins_x + 1)
        ye = np.linspace(y_lo, y_hi, bins_y + 1)

        def _binned_mean(values: np.ndarray) -> np.ndarray:
            ok = valid_xy & np.isfinite(values)
            sums, _, _ = np.histogram2d(
                xr[ok], yr[ok], bins=[xe, ye], weights=values[ok])
            cnts, _, _ = np.histogram2d(
                xr[ok], yr[ok], bins=[xe, ye])
            out = np.full((bins_x, bins_y), np.nan, dtype=np.float64)
            nz = cnts > 0
            out[nz] = sums[nz] / cnts[nz]
            return out.T  # histogram2d 返回 (nx, ny)

        bz_grid = _binned_mean(bz)
        bx_grid = _binned_mean(bx)
        z_grid = _binned_mean(z) if z is not None else None
        xu = (xe[:-1] + xe[1:]) / 2.0
        yu = (ye[:-1] + ye[1:]) / 2.0
        nx, ny = len(xu), len(yu)
        n_duplicate = 0
        binned = True
        warnings.append(
            f"数据点/唯一坐标过多，已按 {nx}×{ny} 分箱；热点坐标为分箱中心，精度受分箱影响")

    bz_grid = np.where(np.isfinite(bz_grid), bz_grid, np.nan)
    bx_grid = np.where(np.isfinite(bx_grid), bx_grid, np.nan)
    if z_grid is not None:
        z_grid = np.where(np.isfinite(z_grid), z_grid, np.nan)

    return GridData(
        x=xu, y=yu, bz=bz_grid, bx=bx_grid,
        valid_bz=np.isfinite(bz_grid), valid_bx=np.isfinite(bx_grid),
        z=z_grid, source=source, binned=binned,
        dx_mm=_step(xu), dy_mm=_step(yu),
        n_input=n_input, n_duplicate=n_duplicate, n_invalid=n_invalid,
        warnings=warnings,
    )


def connected_components(mask: np.ndarray) -> list[list[tuple[int, int]]]:
    """8 连通域 BFS，返回每个分量的 (row, col) 列表。

    与 defect_detector 的同名实现等价；复制到公共模块，避免跨页 import 私有函数。
    """
    m = np.pad(np.asarray(mask, dtype=bool), 1)
    comps: list[list[tuple[int, int]]] = []
    for r, c in np.argwhere(m):
        r, c = int(r), int(c)
        if not m[r, c]:
            continue
        m[r, c] = False
        q = deque([(r, c)])
        cells: list[tuple[int, int]] = []
        while q:
            r0, c0 = q.popleft()
            cells.append((r0 - 1, c0 - 1))
            for dr in (-1, 0, 1):
                for dc in (-1, 0, 1):
                    rr, cc = r0 + dr, c0 + dc
                    if m[rr, cc]:
                        m[rr, cc] = False
                        q.append((rr, cc))
        comps.append(cells)
    return comps


def robust_z(values: np.ndarray, valid: np.ndarray) -> tuple[np.ndarray, float, float, bool]:
    """稳健标准化 z=(x-median)/(1.4826*MAD)。MAD=0 退回 std；仍为 0 则 z=0。"""
    values = np.asarray(values, dtype=np.float64)
    valid = np.asarray(valid, dtype=bool) & np.isfinite(values)
    z = np.full(values.shape, np.nan, dtype=np.float64)
    v = values[valid]
    if v.size == 0:
        return z, 0.0, 0.0, False
    med = float(np.median(v))
    scale = float(np.median(np.abs(v - med)) * 1.4826)
    if scale <= 1e-12:
        scale = float(np.std(v))
    if scale <= 1e-12:
        z[valid] = 0.0
        return z, med, 0.0, False
    scale = max(scale, MIN_SCALE)
    z[valid] = (v - med) / scale
    return z, med, scale, True


def robust_threshold(
    values: np.ndarray, valid: np.ndarray, k: float
) -> tuple[float, float, float, bool]:
    """返回 (median, scale, T, ok)。ok=False 表示数据几乎无变化，不应报热点。"""
    values = np.asarray(values, dtype=np.float64)
    valid = np.asarray(valid, dtype=bool) & np.isfinite(values)
    v = values[valid]
    if v.size == 0:
        return 0.0, 0.0, float("inf"), False
    med = float(np.median(v))
    scale = float(np.median(np.abs(v - med)) * 1.4826)
    if scale <= 1e-12:
        scale = float(np.std(v))
    if scale <= 1e-12:
        return med, 0.0, float("inf"), False
    scale = max(scale, MIN_SCALE)
    return med, scale, med + float(k) * scale, True


def smooth_nan_mean_3x3(arr: np.ndarray, valid: np.ndarray) -> np.ndarray:
    """NaN 感知 3×3 均值；无效格保持 NaN（不向空洞填值）。"""
    arr = np.asarray(arr, dtype=np.float64)
    ok = np.asarray(valid, dtype=bool) & np.isfinite(arr)
    a = np.where(ok, arr, 0.0)
    w = ok.astype(np.float64)
    a_p = np.pad(a, 1)
    w_p = np.pad(w, 1)
    h, wd = arr.shape
    s = np.zeros_like(arr)
    c = np.zeros_like(arr)
    for dr in (0, 1, 2):
        for dc in (0, 1, 2):
            s += a_p[dr:dr + h, dc:dc + wd]
            c += w_p[dr:dr + h, dc:dc + wd]
    out = np.full_like(arr, np.nan)
    nz = c > 0
    out[nz] = s[nz] / c[nz]
    out[~ok] = np.nan
    return out


def cell_areas(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """每个格点的局部面积 mm²，形状 (ny,nx)。"""
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    dx = np.gradient(x) if len(x) > 1 else np.ones(1)
    dy = np.gradient(y) if len(y) > 1 else np.ones(1)
    return np.abs(dy)[:, None] * np.abs(dx)[None, :]


def grid_rect(x: np.ndarray, y: np.ndarray) -> tuple[float, float, float, float]:
    """ImageItem 的 rect（半格外扩），沿用数据分析页的约定。"""
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    dx = _step(x)
    dy = _step(y)
    return (float(x[0]) - dx / 2.0, float(y[0]) - dy / 2.0,
            float(x[-1]) - float(x[0]) + dx,
            float(y[-1]) - float(y[0]) + dy)


def _is_uniform(a: np.ndarray, tol: float = 1e-6) -> bool:
    if len(a) < 3:
        return True
    d = np.diff(a)
    return bool(np.allclose(d, d[0], rtol=tol, atol=max(tol, abs(float(d[0])) * tol)))


def resample_for_display(
    x: np.ndarray, y: np.ndarray, grid: np.ndarray, max_n: int = 400
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """显示层物理坐标重采样到 ≤max_n×max_n 的均匀网格。

    分析始终用原始网格；只有 ImageItem 显示走这里。NaN 感知双线性：
    四个邻点里有效的按权重平均，避免把空洞抹成 0。
    """
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    g = np.asarray(grid, dtype=np.float64)
    nx, ny = len(x), len(y)
    if nx <= max_n and ny <= max_n and _is_uniform(x) and _is_uniform(y):
        return x, y, g

    nxo = min(max_n, max(2, nx))
    nyo = min(max_n, max(2, ny))
    xo = np.linspace(x[0], x[-1], nxo) if nx > 1 else x.copy()
    yo = np.linspace(y[0], y[-1], nyo) if ny > 1 else y.copy()

    xi = np.interp(xo, x, np.arange(nx, dtype=np.float64))
    yi = np.interp(yo, y, np.arange(ny, dtype=np.float64))
    x0 = np.floor(xi).astype(np.int64)
    y0 = np.floor(yi).astype(np.int64)
    x1 = np.minimum(x0 + 1, nx - 1)
    y1 = np.minimum(y0 + 1, ny - 1)
    wx = xi - x0
    wy = yi - y0

    g00 = g[np.ix_(y0, x0)]
    g01 = g[np.ix_(y0, x1)]
    g10 = g[np.ix_(y1, x0)]
    g11 = g[np.ix_(y1, x1)]
    w00 = (1.0 - wy)[:, None] * (1.0 - wx)[None, :]
    w01 = (1.0 - wy)[:, None] * wx[None, :]
    w10 = wy[:, None] * (1.0 - wx)[None, :]
    w11 = wy[:, None] * wx[None, :]

    num = np.zeros((nyo, nxo), dtype=np.float64)
    den = np.zeros((nyo, nxo), dtype=np.float64)
    for gv, wv in ((g00, w00), (g01, w01), (g10, w10), (g11, w11)):
        ok = np.isfinite(gv)
        num += np.where(ok, wv * gv, 0.0)
        den += np.where(ok, wv, 0.0)
    out = np.full((nyo, nxo), np.nan)
    nz = den > 0
    out[nz] = num[nz] / den[nz]
    return xo, yo, out


if __name__ == "__main__":
    # 自检: 重复点均值 / 行序无关 / 独立 NaN 掩码 / 分箱 / 3×3 / 重采样
    xs = np.array([0.0, 1.0, 2.0, 3.0])
    ys = np.array([0.0, 1.0, 2.0])
    xx, yy = np.meshgrid(xs, ys)
    vals = 10.0 + xx + 2.0 * yy
    x = xx.ravel()
    y = yy.ravel()
    bz = vals.ravel().copy()
    bx = vals.ravel() * 0.5
    # 重复点
    x2 = np.concatenate([x, x[:4]])
    y2 = np.concatenate([y, y[:4]])
    bz2 = np.concatenate([bz, bz[:4]])
    bx2 = np.concatenate([bx, bx[:4]])
    g = points_to_grid(x2, y2, bz2, bx2)
    assert g.shape == (3, 4)
    assert np.allclose(g.bz, vals, atol=1e-9)
    assert g.n_duplicate == 4

    # 独立掩码: 把一格 BX 置 NaN, BZ 仍有效
    bx3 = bx.copy()
    bx3[5] = np.nan
    g2 = points_to_grid(x, y, bz, bx3)
    assert g2.valid_bz.all() and not g2.valid_bx[5 // 4, 5 % 4]

    # 行序无关: 倒序输入
    g3 = points_to_grid(x[::-1], y[::-1], bz[::-1], bx[::-1])
    assert np.allclose(g3.bz, vals, atol=1e-9)

    # 3×3 平滑 / 稳健 z / 阈值
    sm = smooth_nan_mean_3x3(g.bz, g.valid_bz)
    assert sm.shape == g.bz.shape and np.isfinite(sm).all()
    z, med, scale, ok = robust_z(g.bz, g.valid_bz)
    assert ok and abs(med - np.median(vals)) < 1e-9
    expected = (vals - np.median(vals)) / (1.4826 * np.median(np.abs(vals - np.median(vals))))
    assert np.allclose(z[g.valid_bz].ravel(), expected.ravel(), atol=1e-9)

    # 显示重采样
    xo, yo, gr = resample_for_display(np.arange(1000.0), np.arange(800.0),
                                      np.zeros((800, 1000)), max_n=100)
    assert len(xo) <= 100 and len(yo) <= 100 and gr.shape == (len(yo), len(xo))

    print("grid_utils self-check OK")
