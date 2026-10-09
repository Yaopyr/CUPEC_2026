"""2D 网格缺陷检测 — feng37.m / kong53.m 算法移植（漏磁负峰 + 边界等高线形状分析）。

参考: CUPEC_2026/feng37.m（缝, 37% 边界）与 kong53.m（孔, 53% 边界）。
检测原理: 伤信号为磁场负峰。最强 Y 线上 1D 负峰检测（显著度 ≥5%·|线最小值| +
贪心 ~12mm 间距选取），每峰按负电平 B_peak·边界 的等高线做惯性矩形状分析，
长宽比分类: ≤1.6 → 圆形孔（直径 = 2×轮廓点到质心平均距离），>2.3 → 裂缝，
其余 → 椭圆形（尺寸 = 长轴×短轴 = 2√(λ/N)）。边界"自动"= 圆形孔用 53%、其余 37%。

纯 numpy + stdlib，无 Qt 依赖。运行自检: python host_app/app/models/defect_detector.py
"""

import warnings
from collections import deque
from dataclasses import dataclass

import numpy as np

TARGET_SPACING = 12.0      # 贪心选峰间距 (mm) — 赛题伤位排布
PROM_FRAC = 0.05           # 局部极小显著度 = 5%·|线最小值|
ASPECT_CIRCLE = 1.6        # 长宽比 ≤1.6 → 圆形孔（放宽以覆盖真实圆孔的测量长宽比波动）
ASPECT_CRACK = 2.3         # 长宽比 >2.3 → 裂缝
EDGE_MARGIN_MM = 2.0       # X 边缘候选排除 — 避开插值/校正边缘伪峰
Y_EDGE_MM = 5.0            # Y 下缘带排除下限 (.m 缝/孔均滤 y<5mm: 磁铁进样边缘伪影)
Y_EDGE_FRAC = 0.15         # Y 上缘带 = max(EDGE_MARGIN_MM, 15%·Y范围)
MIN_CONTOUR_CELLS = 4      # 等高线分量最小单元数

BOUNDARIES = {"37%": 0.37, "53%": 0.53}
BOUNDARY_AUTO = "自动"


@dataclass
class Defect:
    id: int
    kind: str                  # "圆形孔" | "裂缝" | "椭圆形"
    x_mm: float                # 峰位置 X (mm)
    y_mm: float                # Y 中心 (|B|≥边界·|列峰值| 中位数法)
    b_peak: float              # 峰值 B (Gs)
    fwhm_mm: float             # 50% 半峰宽
    w10_mm: float              # 10% 宽
    size_mm: tuple[float, float]   # 圆形孔: (直径, 0); 其余: (长轴, 短轴)
    aspect: float
    bbox_mm: tuple[float, float, float, float]  # 轮廓 bbox (x0, y0, w, h)
    shape: str                 # "circle" | "rect" | "polygon"
    shape_params: tuple        # circle:(cx,cy,r) rect:(x0,y0,w,h) polygon:(xs,ys)


def _axis(origin: float, span: float, n: int) -> np.ndarray:
    """网格单元中心坐标 (mm)。"""
    return origin + (np.arange(n, dtype=float) + 0.5) * span / n


def _connected_components(mask: np.ndarray) -> list[list[tuple[int, int]]]:
    """8 连通域 BFS。返回每个连通域的 (行, 列) 列表（相对原网格，pad 已扣除）。

    np.pad 1 圈 0 使边界检查自动截断；访问即置 0 就地消费，无需 visited 数组。
    """
    m = np.pad(mask, 1)
    comps: list[list[tuple[int, int]]] = []
    for r, c in np.argwhere(m):
        if not m[r, c]:
            continue
        m[r, c] = False
        q = deque([(int(r), int(c))])
        cells: list[tuple[int, int]] = []
        while q:
            r0, c0 = q.popleft()
            cells.append((r0 - 1, c0 - 1))  # 扣除 pad 偏移
            for dr in (-1, 0, 1):
                for dc in (-1, 0, 1):
                    if m[r0 + dr, c0 + dc]:
                        m[r0 + dr, c0 + dc] = False
                        q.append((r0 + dr, c0 + dc))
        comps.append(cells)
    return comps


def _prominence(v: np.ndarray, i: int) -> float:
    """v[i] 作为局部极大的显著度：向两侧走到更高点（或走到底），取途中最小值，
    取两侧较高的鞍点做差。与 MATLAB islocalmin(prominence) 同义（简化版）。"""
    n = len(v)
    mleft = mright = np.inf
    j = i - 1
    while j >= 0:
        mleft = min(mleft, float(v[j]))
        if v[j] > v[i]:
            break
        j -= 1
    j = i + 1
    while j < n:
        mright = min(mright, float(v[j]))
        if v[j] > v[i]:
            break
        j += 1
    return float(v[i]) - max(mleft, mright)


def _local_minima_candidates(b: np.ndarray) -> list[int]:
    """负化信号上严格局部极大 + 显著度过滤，返回 b 中负局部极小索引（已按 X 升序）。"""
    n = len(b)
    idxs = [i for i in range(1, n - 1)
            if b[i] < b[i - 1] and b[i] < b[i + 1] and b[i] < 0]
    bmin = float(np.nanmin(b))
    thr = PROM_FRAC * abs(bmin)
    neg = -b
    idxs = [i for i in idxs if _prominence(neg, i) >= thr]
    if not idxs:  # 回退 1: 无显著度限制的负局部极小
        idxs = [i for i in range(1, n - 1)
                if b[i] < b[i - 1] and b[i] < b[i + 1] and b[i] < 0]
    if not idxs and np.isfinite(bmin):  # 回退 2: 全局最小
        idxs = [int(np.nanargmin(b))]
    return sorted(set(idxs))


def _greedy_select(x_c: np.ndarray, b_c: np.ndarray) -> np.ndarray:
    """贪心选峰：锚点 = |B| 最大候选，向两侧取距当前峰 ≈ TARGET_SPACING 的最近候选。"""
    n = len(x_c)
    if n == 0:
        return np.array([], dtype=int)
    anchor = int(np.argmax(np.abs(b_c)))
    selected = {anchor}

    tol_low, tol_high = TARGET_SPACING * 0.6, TARGET_SPACING * 1.4
    loose_low, loose_high = TARGET_SPACING * 0.4, TARGET_SPACING * 2.0

    def expand(start: int, step: int) -> None:
        current_x = x_c[start]
        while True:
            dx = (x_c - current_x) * step
            valid = np.where((dx > tol_low) & (dx < tol_high))[0]
            if valid.size == 0:
                valid = np.where((dx > loose_low) & (dx < loose_high))[0]
            if valid.size == 0:
                break
            best = valid[np.argmin(np.abs(dx[valid] - TARGET_SPACING))]
            if best in selected:
                break
            selected.add(int(best))
            current_x = x_c[best]

    expand(anchor, 1)    # 向右
    expand(anchor, -1)   # 向左
    return np.sort(np.array(sorted(selected)))


def _contour_points(g: np.ndarray, x_axis: np.ndarray, y_axis: np.ndarray,
                    level: float, x_peak: float, y_peak: float,
                    x_lo: float, x_hi: float
                    ) -> tuple[np.ndarray, np.ndarray]:
    """负电平 level 等高线：取距峰点最近连通分量的边界单元中心坐标（已按 X 范围裁剪）。

    用掩码边界单元中心近似 contourc 的插值轮廓线（误差 ≤ 半单元）。
    """
    mask = (~np.isnan(g)) & (g <= level)
    comps = _connected_components(mask)
    if not comps:
        return np.array([]), np.array([])

    # 距峰点最近的分量（任一单元中心与峰点距离最小）
    best_comp, best_d = None, np.inf
    for cells in comps:
        cs = np.array(cells)
        ds = (x_axis[cs[:, 1]] - x_peak) ** 2 + (y_axis[cs[:, 0]] - y_peak) ** 2
        if ds.min() < best_d:
            best_d, best_comp = ds.min(), cells
    if best_comp is None or len(best_comp) < MIN_CONTOUR_CELLS:
        return np.array([]), np.array([])

    # X 范围裁剪：相邻峰中点（feng37 4f 法）
    cxs = x_axis[[c[1] for c in best_comp]]
    keep = (cxs >= x_lo) & (cxs <= x_hi)
    cells = [c for c, k in zip(best_comp, keep) if k]
    if len(cells) < 3:
        return np.array([]), np.array([])

    # 边界单元（4 邻域有组件外邻居或出界者）
    member = set(cells)
    ny, nx = g.shape
    boundary = []
    for r, c in cells:
        for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nr, nc = r + dr, c + dc
            if nr < 0 or nr >= ny or nc < 0 or nc >= nx or (nr, nc) not in member:
                boundary.append((r, c))
                break
    if len(boundary) < 3:
        return np.array([]), np.array([])
    bs = np.array(boundary)
    return x_axis[bs[:, 1]], y_axis[bs[:, 0]]


def _shape_analysis(xs: np.ndarray, ys: np.ndarray
                    ) -> dict:
    """轮廓点惯性矩 → 质心/长短轴/长宽比/旋转角。"""
    n = len(xs)
    xc, yc = float(xs.mean()), float(ys.mean())
    dx, dy = xs - xc, ys - yc
    ixx, iyy, ixy = float((dy ** 2).sum()), float((dx ** 2).sum()), float((dx * dy).sum())
    d = np.sqrt(((ixx - iyy) / 2) ** 2 + ixy ** 2)
    lam1 = (ixx + iyy) / 2 + d
    lam2 = max((ixx + iyy) / 2 - d, 0.0)
    major = 2.0 * np.sqrt(lam1 / n)
    minor = 2.0 * np.sqrt(lam2 / n)
    theta = 0.5 * np.arctan2(2.0 * ixy, ixx - iyy)  # 弧度，与 kong53 一致
    return {"xc": xc, "yc": yc, "major": major, "minor": minor,
            "aspect": major / max(minor, 1e-9), "theta": theta,
            "i": (ixx, iyy, ixy)}


def detect_defects(
    grid: np.ndarray,
    rect: tuple[float, float, float, float],
    nan_mask: np.ndarray | None = None,
    boundary: str = BOUNDARY_AUTO,
) -> list[Defect]:
    """检测 2D 网格中的缺陷（feng37/kong53 算法）。空/无负峰 → []（永不返回 None）。

    grid: 2D float 数组 (ny, nx)，NaN 无效；rect: (x0, y0, w, h) mm。
    boundary: "37%" | "53%" | "自动"（圆形孔用 53%，其余 37%）。
    """
    g = np.asarray(grid, dtype=float)
    if g.size == 0 or min(g.shape) < 1:
        return []
    g = g.copy()
    if nan_mask is not None:
        g[np.asarray(nan_mask, dtype=bool)] = np.nan
    if not np.isfinite(g).any():
        return []
    ny, nx = g.shape
    x_axis = _axis(rect[0], rect[2], nx)
    y_axis = _axis(rect[1], rect[3], ny)

    # Y 边缘带排除（.m 缝 5-25mm / 孔 5-15mm 的泛化）：磁铁进样边缘伪影。
    # 下缘伪影强（.m 两文件均滤 y<5mm），上缘弱（按范围比例）
    band_lo = max(Y_EDGE_MM, Y_EDGE_FRAC * rect[3])
    band_hi = max(EDGE_MARGIN_MM, Y_EDGE_FRAC * rect[3])
    if rect[3] > band_lo + band_hi:
        g[y_axis < rect[1] + band_lo, :] = np.nan
        g[y_axis > rect[1] + rect[3] - band_hi, :] = np.nan

    # 1. 最强 Y 线（逐行最小值，全 NaN 行忽略 — 边缘带裁剪产生，警告静音）
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", "All-NaN slice")
        row_min = np.nanmin(g, axis=1)
    if not np.isfinite(row_min).any():
        return []
    best_row = int(np.nanargmin(row_min))
    b_line = g[best_row, :]
    valid_line = np.isfinite(b_line)
    if valid_line.sum() < 3 or np.nanmin(b_line) >= 0:
        return []  # 无负峰

    # 2. 负局部极小 + 显著度 + 边缘排除 + 贪心间距选取
    cand_idx = _local_minima_candidates(b_line)
    edge_lo = rect[0] + EDGE_MARGIN_MM
    edge_hi = rect[0] + rect[2] - EDGE_MARGIN_MM
    cand_idx = [i for i in cand_idx if edge_lo <= x_axis[i] <= edge_hi]
    if not cand_idx:
        return []
    x_c = x_axis[np.array(cand_idx)]
    b_c = b_line[np.array(cand_idx)]
    sel = _greedy_select(x_c, b_c)
    if sel.size == 0:
        return []
    x_peaks, _ = x_c[sel], b_c[sel]
    n_peaks = len(x_peaks)

    # 3. 每峰分析
    x_min, x_max = rect[0], rect[0] + rect[2]
    defects: list[Defect] = []
    for i, x_peak in enumerate(x_peaks):
        col = int(np.argmin(np.abs(x_axis - x_peak)))
        col_vals = g[:, col]
        b_col_peak = float(np.nanmin(col_vals))

        # Y 中心: |B| ≥ 边界·|列峰值| 的中位数（回退列最小值行）
        f = BOUNDARIES.get(boundary, 0.37)
        thr = f * abs(b_col_peak)
        mask_y = np.isfinite(col_vals) & (np.abs(col_vals) >= thr)
        if mask_y.any():
            y_center = float(np.nanmedian(y_axis[mask_y]))
        else:
            y_center = float(y_axis[int(np.nanargmin(col_vals))])
        row = int(np.argmin(np.abs(y_axis - y_center)))
        b_peak = float(g[row, col])
        if not np.isfinite(b_peak) or b_peak >= 0:
            continue

        # FWHM: 经 Y 中心的 X 行扫描 50%/10%
        line = g[row, :]
        x_lo = x_hi = x_peak
        for thr_frac in (0.5, 0.1):
            t = thr_frac * abs(b_peak)
            left = col
            while left - 1 >= 0 and np.isfinite(line[left - 1]) and abs(line[left - 1]) >= t:
                left -= 1
            right = col
            while right + 1 < nx and np.isfinite(line[right + 1]) and abs(line[right + 1]) >= t:
                right += 1
            w = x_axis[right] - x_axis[left]
            if thr_frac == 0.5:
                fwhm = w
            else:
                w10 = w

        # X 裁剪边界（相邻峰中点）
        x_left_b = (x_peak + x_peaks[i - 1]) / 2 if i > 0 else x_min
        x_right_b = (x_peak + x_peaks[i + 1]) / 2 if i < n_peaks - 1 else x_max

        def contour_at(frac: float) -> dict:
            """某边界下轮廓点的形状分析结果（含原始点列）。"""
            xs, ys = _contour_points(g, x_axis, y_axis, b_peak * frac,
                                     x_peak, y_center, x_left_b, x_right_b)
            if len(xs) < 3:
                return {"pts": None}
            return {"pts": (xs, ys), **_shape_analysis(xs, ys)}

        m1 = contour_at(f)  # 第一遍: 37%（自动）或所选边界
        if m1["pts"] is None:
            continue
        kind = ("圆形孔" if m1["aspect"] <= ASPECT_CIRCLE else
                "裂缝" if m1["aspect"] > ASPECT_CRACK else "椭圆形")
        m = m1
        # 自动模式: 圆形孔保持 37% 的判定，尺寸几何改用 53% 边界（kong53 约定）
        if boundary == BOUNDARY_AUTO and kind == "圆形孔":
            m53 = contour_at(BOUNDARIES["53%"])
            if m53["pts"] is not None:
                m = m53

        xs, ys = m["pts"]
        # 尺寸与绘制参数
        if kind == "圆形孔":
            dists = np.hypot(xs - m["xc"], ys - m["yc"])
            diam = 2.0 * float(dists.mean())
            size_mm = (diam, 0.0)
            shape, shape_params = "circle", (m["xc"], m["yc"], float(dists.max()))
        elif kind == "裂缝":
            size_mm = (m["major"], m["minor"])
            x0, y0 = float(xs.min()), float(ys.min())
            shape = "rect"
            shape_params = (x0, y0, float(xs.max()) - x0, float(ys.max()) - y0)
        else:  # 椭圆形: kong53 式旋转椭圆采样点列
            size_mm = (m["major"], m["minor"])
            phi = np.linspace(0, 2 * np.pi, 64)
            ct, st = np.cos(m["theta"]), np.sin(m["theta"])
            ex = m["xc"] + m["major"] / 2 * np.cos(phi) * ct - m["minor"] / 2 * np.sin(phi) * st
            ey = m["yc"] + m["major"] / 2 * np.cos(phi) * st + m["minor"] / 2 * np.sin(phi) * ct
            shape, shape_params = "polygon", (ex, ey)

        defects.append(Defect(
            id=0, kind=kind, x_mm=float(x_peak), y_mm=y_center,
            b_peak=b_peak, fwhm_mm=fwhm, w10_mm=w10,
            size_mm=size_mm, aspect=float(m["aspect"]),
            bbox_mm=(float(xs.min()), float(ys.min()),
                     float(xs.max()) - float(xs.min()),
                     float(ys.max()) - float(ys.min())),
            shape=shape, shape_params=shape_params,
        ))

    defects.sort(key=lambda d: d.x_mm)  # 按 X 升序编号，与 .m 输出一致
    for i, d in enumerate(defects):
        d.id = i + 1
    return defects


if __name__ == "__main__":
    # 自检: 100×30mm 网格, 3 个负高斯凹陷于 X≈12/24/36mm（两圆一长条）+ 小噪声
    rng = np.random.default_rng(0)
    ny, nx = 60, 200
    rect = (0.0, 0.0, 100.0, 30.0)  # 0.5 mm/单元
    yy, xx = np.mgrid[0:ny, 0:nx]
    xm = (xx + 0.5) * 0.5
    ym = (yy + 0.5) * 0.5
    grid = rng.normal(0.0, 0.002, (ny, nx))
    for cx, cy, sx, sy in ((12.0, 15.0, 1.5, 1.5), (24.0, 15.0, 1.5, 1.5),
                           (36.0, 15.0, 4.0, 1.0)):
        grid -= 0.5 * np.exp(-((xm - cx) ** 2 / (2 * sx ** 2)
                               + (ym - cy) ** 2 / (2 * sy ** 2)))

    for mode in ("37%", "53%", BOUNDARY_AUTO):
        defects = detect_defects(grid, rect, boundary=mode)
        assert len(defects) == 3, f"{mode}: 期望 3 处缺陷，实际 {len(defects)}"
        for d, ex in zip(defects, (12.0, 24.0, 36.0)):
            assert abs(d.x_mm - ex) < 2.0, f"{mode}: 峰 X={d.x_mm} 期望≈{ex}"
            assert abs(d.y_mm - 15.0) < 1.5, f"{mode}: Y 中心={d.y_mm}"
        assert [d.kind for d in defects] == ["圆形孔", "圆形孔", "裂缝"], \
            f"{mode}: 分类 {[d.kind for d in defects]}"
        for d in defects[:2]:
            assert 2.0 < d.size_mm[0] < 7.0, f"{mode}: 圆直径 {d.size_mm[0]}"
            assert d.shape == "circle"
        crack = defects[2]
        assert 5.0 < crack.size_mm[0] < 12.0 and 1.0 < crack.size_mm[1] < 4.0, \
            f"{mode}: 裂缝尺寸 {crack.size_mm}"
        assert crack.shape == "rect"

    # 53% 边界更贴近峰底 → 圆尺寸 ≤ 37%；自动模式圆尺寸 = 53% 尺寸
    d37 = detect_defects(grid, rect, boundary="37%")
    d53 = detect_defects(grid, rect, boundary="53%")
    dauto = detect_defects(grid, rect, boundary=BOUNDARY_AUTO)
    assert d53[0].size_mm[0] <= d37[0].size_mm[0]
    assert abs(dauto[0].size_mm[0] - d53[0].size_mm[0]) < 0.05
    assert abs(dauto[2].size_mm[0] - d37[2].size_mm[0]) < 0.05  # 裂缝自动用 37%

    # 退化输入
    assert detect_defects(np.zeros((10, 10)), (0, 0, 10, 10)) == []
    assert detect_defects(np.full((5, 5), np.nan), (0, 0, 5, 5)) == []
    assert detect_defects(np.empty((0, 0)), (0, 0, 0, 0)) == []
    assert detect_defects(np.ones((10, 10)), (0, 0, 10, 10)) == []  # 全正无负峰

    # 纯 ASCII 打印，兼容 GBK 控制台
    print("id  kind      x(mm)  y(mm)  size(mm)      FWHM   w10    B(Gs)")
    for d in dauto:
        size_s = (f"d{d.size_mm[0]:.1f}" if d.kind == "圆形孔"
                  else f"{d.size_mm[0]:.1f}x{d.size_mm[1]:.1f}")
        print(f" {d.id}  {d.kind:<5} {d.x_mm:5.1f}  {d.y_mm:5.1f}  {size_s:>10}   "
              f"{d.fwhm_mm:5.2f}  {d.w10_mm:5.2f}  {d.b_peak:+.3f}")
    print("ALL CHECKS PASSED")
