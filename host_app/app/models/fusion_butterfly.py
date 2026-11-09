"""蝶形轨迹数据构建（v2：单条中心线 + 按峰分段 + 每段局部基准）。

口径（不要过度解读）:
  - 只取一条中心扫描线（自动选基准噪声最小的一行，或按 Y 手动指定），
    不再把全部扫描行叠加到一张图里。
  - 按 |B| 相对局部基准的起伏峰把扫描线切成若干段；分段边界取相邻峰的
    中点, 不是缺陷边界, 段的起止也不代表裂纹范围。
  - 每段以段首 baseline_length_mm 内 BX/BZ 的均值作为该段局部基准
    (BX0/BZ0), 只消掉本段基线偏移, 不改幅值, 也不等同于零场标定。
  - 阈值圆半径 R = k × max(noise_bx, noise_bz), k 取自 result.params.threshold_k,
    噪声取 features 的全图噪声(1.4826×MAD); 圆只表示噪声尺度, 不是裂纹边界。
  - 环的形态/大小只能定性参考, 不得据此反演裂纹长度/深度; 沿 Y 扫描时
    BX 与扫描方向垂直, 环可能不闭合, 这是测量几何决定的, 不是缺陷特征。
  - 模型层不抛异常: 无有效数据 / 无显著峰 / 某段基准不足时返回空 segments
    并用 note 说明原因, 由视图层显示提示。

模块自检: PYTHONPATH=host_app python -c "import app.models.fusion_butterfly"
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

# 算法默认参数（与参考脚本 plot_butterfly_no_noise.m 一致）
DEFAULT_SMOOTHING_MM = 2.0
DEFAULT_BASELINE_WINDOW_MM = 25.0
DEFAULT_MIN_PEAK_DISTANCE_MM = 20.0
DEFAULT_MIN_PEAK_HEIGHT_SIGMA = 2.5
DEFAULT_MIN_PEAK_PROMINENCE_SIGMA = 1.5
DEFAULT_MAX_SEGMENTS = 6
DEFAULT_BASELINE_LENGTH_MM = 6.0

# 鲁棒标准差的数值下限, 避免平坦段除零
_MIN_SIGMA = 1e-12
# 自动选线时判定"基准点"的 score 阈值
_BASELINE_SCORE_THRESHOLD = 1.0
# 统一坐标范围/色标上限无有效值时的兜底
_FALLBACK_RANGE = 1.0

_COMMON_NOTE = (
    "分段边界取相邻峰中点，不是缺陷边界；"
    "环只能定性参考，不能反演裂纹长度/深度；"
    "沿 Y 扫描时环可能不闭合")


# ==================== 数据结构 ====================

@dataclass
class ButterflySegment:
    """一段扫描线的蝶形轨迹；各数组等长且同索引。"""

    index: int                 # 1-based
    start_mm: float
    end_mm: float
    x_mm: np.ndarray
    rel_bx: np.ndarray
    rel_bz: np.ndarray
    magnitude: np.ndarray      # hypot(rel_bx, rel_bz)
    origin_bx: float
    origin_bz: float
    peak_x_mm: float
    label: str                 # "伤1：X = 0.0-40.0 mm"


@dataclass
class ButterflyData:
    """蝶形图所需的全部数据与说明文案；视图层只读不改。"""

    segments: list[ButterflySegment]
    wave_y_mm: float
    wave_row: int              # -1 表示没有选中任何行
    auto_selected: bool        # 是否请求自动选线（自动选线失败时仍为 True）
    common_limit: float
    color_upper: float
    radius: float
    k: float
    note: str


# ==================== 构建入口 ====================

def build_butterfly(result, y_mm: float | None = None,
                    smoothing_mm: float = DEFAULT_SMOOTHING_MM,
                    baseline_window_mm: float = DEFAULT_BASELINE_WINDOW_MM,
                    min_peak_distance_mm: float = DEFAULT_MIN_PEAK_DISTANCE_MM,
                    min_peak_height_sigma: float = DEFAULT_MIN_PEAK_HEIGHT_SIGMA,
                    min_peak_prominence_sigma: float = (
                        DEFAULT_MIN_PEAK_PROMINENCE_SIGMA),
                    max_segments: int = DEFAULT_MAX_SEGMENTS,
                    baseline_length_mm: float = (
                        DEFAULT_BASELINE_LENGTH_MM)) -> ButterflyData:
    """按单条中心线构建分段蝶形轨迹。

    result 只需具备 grid.x/grid.y、features.bx_corr/bz_corr/noise_bx/noise_bz
    与 params.threshold_k, 因此不反向依赖融合页。
    y_mm 为 None/NaN 时自动选线, 否则取最近的一行。
    """
    g = result.grid
    f = result.features
    params = getattr(result, "params", None)
    x = np.asarray(getattr(g, "x", []), dtype=np.float64).ravel()
    y = np.asarray(getattr(g, "y", []), dtype=np.float64).ravel()
    bx_all = np.asarray(f.bx_corr, dtype=np.float64)
    bz_all = np.asarray(f.bz_corr, dtype=np.float64)

    noise_bx = _finite_or_zero(getattr(f, "noise_bx", 0.0))
    noise_bz = _finite_or_zero(getattr(f, "noise_bz", 0.0))
    k = _finite_or_zero(getattr(params, "threshold_k", 0.0))
    radius = max(0.0, k * max(noise_bx, noise_bz))
    # 字段语义是"是否请求自动选线": 自动选线失败时仍保留 True
    auto_selected = not _is_finite_number(y_mm)

    if bx_all.ndim == 1:
        bx_all = bx_all[None, :]
    if bz_all.ndim == 1:
        bz_all = bz_all[None, :]
    if bx_all.ndim != 2 or bx_all.shape != bz_all.shape:
        return _empty_data(
            radius, k, "无有效数据：BX/BZ 形状不一致",
            auto_selected=auto_selected)
    ny, nx = bx_all.shape
    if nx == 0 or ny == 0 or nx != x.size or ny != y.size:
        return _empty_data(
            radius, k, "无有效数据：网格坐标与场数据尺寸不一致",
            auto_selected=auto_selected)
    if nx < 3:
        return _empty_data(
            radius, k, "无有效数据：扫描点不足 3 个",
            auto_selected=auto_selected)

    valid_pairs = np.isfinite(bx_all) & np.isfinite(bz_all)
    if not bool(valid_pairs.any()):
        return _empty_data(
            radius, k, "无有效数据：BX/BZ 没有同时有效的格点",
            auto_selected=auto_selected)
    if int(valid_pairs.sum(axis=1).max()) < 3:
        return _empty_data(
            radius, k, "无有效数据：没有一条扫描线包含 3 个以上有效点",
            auto_selected=auto_selected)

    spacing = _grid_spacing(x)
    smooth_win = _odd_window(smoothing_mm, spacing)
    baseline_win = _odd_window(baseline_window_mm, spacing)
    min_distance = max(1, _round_half_up(min_peak_distance_mm / spacing))
    max_count = max(1, int(max_segments))

    if auto_selected:
        row = _select_centerline(
            x, bx_all, bz_all, spacing, smooth_win, baseline_win,
            min_distance, min_peak_height_sigma,
            min_peak_prominence_sigma, max_count)
        if row < 0:
            return _empty_data(
                radius, k,
                "未找到同时包含显著峰与稳定基准的扫描线（无显著峰或基准点不足）",
                auto_selected=auto_selected)
        wave_y = float(y[row])
    else:
        row = int(np.argmin(np.abs(y - float(y_mm))))
        wave_y = float(y[row])

    bx_row = bx_all[row]
    bz_row = bz_all[row]
    if int(np.count_nonzero(
            np.isfinite(bx_row) & np.isfinite(bz_row))) < 3:
        return _empty_data(
            radius, k, "无有效数据：所选扫描线有效点不足 3 个",
            wave_y=wave_y, wave_row=row, auto_selected=auto_selected)

    score = _fluctuation_score(bx_row, bz_row, smooth_win, baseline_win)
    peak_indices, _ = _find_peaks(
        score, min_distance, min_peak_height_sigma,
        min_peak_prominence_sigma, max_count)
    if peak_indices.size == 0:
        return _empty_data(
            radius, k, "未识别到显著磁场波动（无显著峰）",
            wave_y=wave_y, wave_row=row, auto_selected=auto_selected)

    segments, error = _build_segments(
        x, bx_row, bz_row, peak_indices, baseline_length_mm)
    if segments is None:
        return _empty_data(
            radius, k, error or "分段失败",
            wave_y=wave_y, wave_row=row, auto_selected=auto_selected)

    mode = "自动选择" if auto_selected else "手动指定"
    note = (
        f"中心线 Y = {wave_y:.1f} mm（{mode}）；"
        f"分段边界取相邻峰中点，不是缺陷边界；"
        f"每段基准取段首 {baseline_length_mm:.1f} mm 均值；"
        "环只能定性参考，不能反演裂纹长度/深度；"
        "沿 Y 扫描时环可能不闭合")
    return ButterflyData(
        segments=segments,
        wave_y_mm=wave_y,
        wave_row=row,
        auto_selected=auto_selected,
        common_limit=_common_limit(segments),
        color_upper=_color_upper(segments),
        radius=radius,
        k=k,
        note=note,
    )


# ==================== 内部工具 ====================

def _empty_data(radius: float, k: float, reason: str, *,
                wave_y: float = math.nan, wave_row: int = -1,
                auto_selected: bool = False) -> ButterflyData:
    """空结果：统一范围退到 1.0, note 附带固定口径。"""
    return ButterflyData(
        segments=[],
        wave_y_mm=wave_y,
        wave_row=wave_row,
        auto_selected=auto_selected,
        common_limit=_FALLBACK_RANGE,
        color_upper=_FALLBACK_RANGE,
        radius=radius,
        k=k,
        note=f"{reason}；{_COMMON_NOTE}",
    )


def _finite_or_zero(value) -> float:
    """非有限值(含 None/字符串)一律按 0 处理, 避免 NaN 传进半径与文案。"""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.0
    return v if math.isfinite(v) else 0.0


def _is_finite_number(value) -> bool:
    """None/NaN/非数值都视为"未指定"。"""
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _round_half_up(value: float) -> int:
    """MATLAB round 的半数远离零语义(避免 Python 银行家舍入)。"""
    if not math.isfinite(value):
        return 1
    return int(math.floor(value + 0.5))


def _grid_spacing(x: np.ndarray) -> float:
    """扫描步距: 相邻点间距的中位数; 无法确定时退回 1 mm。"""
    if x.size < 2:
        return 1.0
    diffs = np.diff(x)
    diffs = diffs[np.isfinite(diffs) & (diffs > 0)]
    if diffs.size == 0:
        return 1.0
    return float(np.median(diffs))


def _odd_window(length_mm: float, spacing_mm: float) -> int:
    """把长度(mm)换成奇数采样窗口, 至少 3。"""
    ratio = length_mm / spacing_mm if spacing_mm > 0 else 3.0
    samples = max(3, _round_half_up(ratio))
    if samples % 2 == 0:
        samples += 1
    return samples


def _movmean_nan(values: np.ndarray, window: int) -> np.ndarray:
    """NaN 感知的居中滑动平均(cumsum + 有效计数, 边界自动收缩)。"""
    v = np.asarray(values, dtype=np.float64).ravel()
    n = v.size
    out = np.full(n, np.nan, dtype=np.float64)
    if n == 0:
        return out
    win = max(3, int(window))
    if win % 2 == 0:
        win += 1
    valid = np.isfinite(v)
    filled = np.where(valid, v, 0.0)
    sums = np.concatenate(([0.0], np.cumsum(filled)))
    counts = np.concatenate(([0], np.cumsum(valid.astype(np.int64))))
    radius = (win - 1) // 2
    idx = np.arange(n)
    lo = np.maximum(0, idx - radius)
    hi = np.minimum(n, idx + radius + 1)
    total = sums[hi] - sums[lo]
    count = counts[hi] - counts[lo]
    np.divide(total, count, out=out, where=count > 0)
    return out


def _nanmedian(values: np.ndarray) -> float:
    """有限值中位数; 没有有限值时返回 NaN。"""
    vals = np.asarray(values, dtype=np.float64).ravel()
    vals = vals[np.isfinite(vals)]
    return float(np.median(vals)) if vals.size else math.nan


def _mad(values: np.ndarray) -> float:
    """有限值的中位绝对偏差; 没有有限值时返回 0。"""
    vals = np.asarray(values, dtype=np.float64).ravel()
    vals = vals[np.isfinite(vals)]
    if vals.size == 0:
        return 0.0
    center = np.median(vals)
    return float(np.median(np.abs(vals - center)))


def _fluctuation_score(bx: np.ndarray, bz: np.ndarray,
                       smooth_win: int, baseline_win: int) -> np.ndarray:
    """|B| 相对局部基准的鲁棒 z 分数, 用于找显著起伏峰。"""
    magnitude = np.hypot(bx, bz)
    smoothed = _movmean_nan(magnitude, smooth_win)
    baseline = _movmean_nan(smoothed, baseline_win)
    fluctuation = smoothed - baseline
    center = _nanmedian(fluctuation)
    sigma = 1.4826 * _mad(fluctuation)
    if not math.isfinite(sigma) or sigma < _MIN_SIGMA:
        sigma = _MIN_SIGMA
    return np.abs(fluctuation - center) / sigma


def _prominence(score: np.ndarray, index: int) -> float:
    """标准突出度: 左右各走到更高点或端点, 取两侧最低值中较大者。

    走查时跳过非有限值(NaN), 否则 NaN 会让比较提前停止、突出度被错误归零。
    """
    peak = score[index]
    left_min = peak
    j = index - 1
    while j >= 0:
        value = score[j]
        if not math.isfinite(value):
            j -= 1
            continue
        if value > peak:
            break
        left_min = min(left_min, float(value))
        j -= 1
    right_min = peak
    j = index + 1
    while j < score.size:
        value = score[j]
        if not math.isfinite(value):
            j += 1
            continue
        if value > peak:
            break
        right_min = min(right_min, float(value))
        j += 1
    return float(peak - max(left_min, right_min))


def _nearest_finite(score: np.ndarray, start: int, step: int) -> float | None:
    """从 start 沿 step 方向找最近的有限值; 越界或全是非有限值时返回 None。"""
    j = start
    while 0 <= j < score.size:
        value = score[j]
        if math.isfinite(value):
            return float(value)
        j += step
    return None


def _find_peaks(score: np.ndarray, min_dist: int, min_height: float,
                min_prom: float, max_count: int
                ) -> tuple[np.ndarray, np.ndarray]:
    """MATLAB findpeaks 语义的简化实现, 返回(索引升序, 对应高度)。

    - 候选: 内部局部极大且高度 >= min_height; 相邻点非有限(NaN)时跳过,
      改与最近的有限邻居比较, 避免 NaN 把峰误判掉;
    - 突出度: 标准定义, 且 >= min_prom;
    - 最小间距: 按高度降序贪心接受, 距离 < min_dist 的丢弃;
    - 数量: 只保留最高的 max_count 个, 最后按索引升序返回。
    """
    s = np.asarray(score, dtype=np.float64).ravel()
    n = s.size
    empty_idx = np.empty(0, dtype=np.int64)
    empty_val = np.empty(0, dtype=np.float64)
    if n < 3 or max_count <= 0:
        return empty_idx, empty_val

    distance = max(1, int(min_dist))
    candidates: list[int] = []
    for i in range(1, n - 1):
        if not math.isfinite(s[i]) or s[i] < min_height:
            continue
        left = _nearest_finite(s, i - 1, -1)
        right = _nearest_finite(s, i + 1, 1)
        if left is not None and s[i] < left:
            continue
        if right is not None and s[i] <= right:
            continue
        if _prominence(s, i) >= min_prom:
            candidates.append(i)
    if not candidates:
        return empty_idx, empty_val

    heights = s[np.asarray(candidates, dtype=np.int64)]
    order = np.argsort(-heights, kind="stable")
    accepted: list[int] = []
    for pos in order:
        idx = candidates[int(pos)]
        if all(abs(idx - other) >= distance for other in accepted):
            accepted.append(idx)
            if len(accepted) >= max_count:
                break
    accepted.sort()
    indices = np.asarray(accepted, dtype=np.int64)
    return indices, s[indices]


def _select_centerline(x: np.ndarray, bx_all: np.ndarray, bz_all: np.ndarray,
                       spacing: float, smooth_win: int, baseline_win: int,
                       min_distance: int, min_height: float, min_prom: float,
                       max_count: int) -> int:
    """逐行找峰并比较基准噪声, 返回基准噪声最小的行号; 无候选返回 -1。"""
    nx = x.size
    min_baseline_points = max(10, _round_half_up(0.10 * nx))
    best_row = -1
    best_noise = math.inf
    for row in range(bx_all.shape[0]):
        bx = bx_all[row]
        bz = bz_all[row]
        if int(np.count_nonzero(np.isfinite(bx) & np.isfinite(bz))) < 3:
            continue
        score = _fluctuation_score(bx, bz, smooth_win, baseline_win)
        peaks, _ = _find_peaks(
            score, min_distance, min_height, min_prom, max_count)
        if peaks.size == 0:
            continue
        baseline_mask = np.isfinite(score) & (score <= _BASELINE_SCORE_THRESHOLD)
        if int(np.count_nonzero(baseline_mask)) < min_baseline_points:
            continue
        baseline_bx = bx[baseline_mask]
        baseline_bz = bz[baseline_mask]
        baseline_bx = baseline_bx[np.isfinite(baseline_bx)]
        baseline_bz = baseline_bz[np.isfinite(baseline_bz)]
        if baseline_bx.size == 0 or baseline_bz.size == 0:
            continue
        noise = math.hypot(1.4826 * _mad(baseline_bx),
                           1.4826 * _mad(baseline_bz))
        if noise < best_noise:
            best_noise = noise
            best_row = row
    return best_row


def _build_segments(x: np.ndarray, bx: np.ndarray, bz: np.ndarray,
                    peak_indices: np.ndarray, baseline_length_mm: float
                    ) -> tuple[list[ButterflySegment] | None, str | None]:
    """按相邻峰中点切段, 每段用段首 baseline_length_mm 的均值做局部基准。

    返回 (segments, None) 或 (None, 失败原因); 不抛异常。
    """
    peak_x = x[peak_indices]
    count = int(peak_indices.size)
    x_min = float(np.min(x))
    x_max = float(np.max(x))
    segments: list[ButterflySegment] = []

    for order in range(count):
        start = x_min if order == 0 else 0.5 * (peak_x[order - 1] + peak_x[order])
        end = x_max if order == count - 1 else 0.5 * (peak_x[order] + peak_x[order + 1])
        if order < count - 1:
            mask = (x >= start) & (x < end)
        else:
            mask = (x >= start) & (x <= end)

        baseline_end = min(start + baseline_length_mm, end)
        baseline_mask = (x >= start) & (x < baseline_end)
        base_bx = bx[baseline_mask]
        base_bz = bz[baseline_mask]
        base_bx = base_bx[np.isfinite(base_bx)]
        base_bz = base_bz[np.isfinite(base_bz)]
        if base_bx.size < 2 or base_bz.size < 2:
            return None, (
                f"伤{order + 1} 的前 {baseline_length_mm:.1f} mm "
                "基准段数据不足（有效点少于 2 个）")

        origin_bx = float(np.mean(base_bx))
        origin_bz = float(np.mean(base_bz))
        seg_x = x[mask]
        if seg_x.size == 0:
            return None, f"伤{order + 1} 的扫描段为空，无法构建蝶形轨迹"
        rel_bx = bx[mask] - origin_bx
        rel_bz = bz[mask] - origin_bz
        segments.append(ButterflySegment(
            index=order + 1,
            start_mm=float(start),
            end_mm=float(end),
            x_mm=seg_x.copy(),
            rel_bx=rel_bx,
            rel_bz=rel_bz,
            magnitude=np.hypot(rel_bx, rel_bz),
            origin_bx=origin_bx,
            origin_bz=origin_bz,
            peak_x_mm=float(peak_x[order]),
            label=f"伤{order + 1}：X = {start:.1f}-{end:.1f} mm",
        ))
    return segments, None


def _common_limit(segments: list[ButterflySegment]) -> float:
    """统一坐标范围: 1.1 × 全段 |rel_bx|/|rel_bz| 的最大有限值。"""
    arrays = []
    for segment in segments:
        arrays.append(np.abs(segment.rel_bx))
        arrays.append(np.abs(segment.rel_bz))
    if not arrays:
        return _FALLBACK_RANGE
    values = np.concatenate(arrays)
    values = values[np.isfinite(values)]
    if values.size == 0 or float(values.max()) <= 0.0:
        return _FALLBACK_RANGE
    return float(1.1 * values.max())


def _color_upper(segments: list[ButterflySegment]) -> float:
    """色标上限: 全段 |B| 的最大有限值。"""
    if not segments:
        return _FALLBACK_RANGE
    values = np.concatenate([segment.magnitude for segment in segments])
    values = values[np.isfinite(values)]
    if values.size == 0 or float(values.max()) <= 0.0:
        return _FALLBACK_RANGE
    return float(values.max())
