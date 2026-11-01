"""AI 助手管理器 — 配置读写 / 数据统计摘要 / 流式 API 调用。

大文件策略：扫描数据可达 10 万+行（1000×1000 网格），无法直接送入 AI 上下文。
本模块在本地将数据压缩为结构化统计摘要（约几 KB JSON），只把摘要发给 AI：
各列统计量、≤20×20 均值降采样网格、中心截面（≤40 点）、直方图（10 箱）、
梯度与均匀度、峰/谷位置。AI 提示词明确告知其只见摘要、不见原始数据。
"""

import json
import math
import os
import sys
import threading
import warnings
from pathlib import Path
from typing import Iterator, Optional

import numpy as np
import requests

from app.utils.logger import logger


# ── 默认配置与提示词 ────────────────────────────────────

DEFAULT_SYSTEM_PROMPT = (
    "你是一名资深的磁场测量与电磁工程分析助手，服务于 CUPEC 2026 磁场扫描测量系统。\n"
    "回答要求：\n"
    "1. 专业、简洁、结论先行，面向工程问题给出可执行建议。\n"
    "2. 涉及数值时注明单位（Gs、mm 等）并保留合理有效位数。\n"
    "3. 当用户提供扫描数据摘要时，记住你看到的只是统计摘要"
    "（极值、均值、标准差、分位数、降采样网格、截面与直方图），"
    "不是原始逐点数据；基于摘要做出判断，并明确说明结论的局限性与不确定性，"
    "不要编造摘要中没有的细节。\n"
    "4. 系统有两路磁场：BZ 为主传感器（法向），BX 为新传感器（切向，敏感轴沿平台 X 轴）；"
    "摘要中的主字段默认指 BZ，引用数值时请注明 BZ/BX。"
)

DEFAULT_ANALYSIS_PROMPT = (
    "请分析以下磁场扫描数据的统计摘要（JSON 格式）。\n\n"
    "重要前提：这是对原始逐点数据的统计压缩，不包含完整原始数据。"
    "你对局部微小特征、噪点细节的判断可能不完整，请基于摘要给出结论并说明局限。\n\n"
    "请依次输出：\n"
    "【磁场状态】一句话总评。\n"
    "【分布特点】均匀性、梯度、峰值/谷值位置与量级。\n"
    "【异常判断】是否存在疑似缺陷/异常区域及其位置（引用摘要数值佐证）；"
    "无异常则明确说明。\n"
    "【建议】最多 3 条工程建议。\n\n"
    "要求：总字数不超过 400 字；不要复述数据；不要输出思考过程。\n\n"
    "数据摘要：\n"
    "{data_summary}"
)

DEFAULT_CONFIG: dict = {
    "api_key": "",
    "api_url": "",
    "model": "",
    "system_prompt": DEFAULT_SYSTEM_PROMPT,
    "analysis_prompt": DEFAULT_ANALYSIS_PROMPT,
}


# ── 配置读写 ────────────────────────────────────────────

def _get_config_paths() -> list[Path]:
    """返回候选 config.json 路径列表（按优先级排序）。"""
    candidates: list[Path] = []

    # 1) exe 同目录的 config.json（用户可修改，最高优先级）
    if getattr(sys, 'frozen', False):
        candidates.append(Path(sys.executable).parent / "config.json")

    # 2) PyInstaller 打包内嵌的 config.json（_MEIPASS 为解压临时目录）
    meipass = getattr(sys, '_MEIPASS', None)
    if meipass:
        candidates.append(Path(meipass) / "config.json")

    # 3) 开发环境：host_app/config.json
    candidates.append(Path(__file__).parent.parent / "config.json")

    return candidates


def _get_save_path() -> Path:
    """返回 config.json 写入路径：frozen 时 exe 同目录，否则 host_app/。"""
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).parent / "config.json"
    return Path(__file__).parent.parent / "config.json"


_config_cache: Optional[dict] = None


def load_config() -> dict:
    """加载配置（模块级缓存）。缺省字段与空提示词回落到内置默认值。"""
    global _config_cache
    if _config_cache is not None:
        return _config_cache

    config: dict = {}
    for path in _get_config_paths():
        if path.exists():
            try:
                with open(path, "r", encoding="utf-8") as f:
                    config = json.load(f)
            except (json.JSONDecodeError, OSError) as e:
                # 配置文件损坏(如上次写入中断)不应导致应用无法启动
                logger.warning(f"Config corrupted ({path}): {e} — using defaults")
                config = {}
                continue
            key = config.get("api_key", "")
            # 日志不落任何 key 片段,只记录是否已配置
            logger.info(
                f"Config loaded from: {path} | key={'(set)' if key else '(empty)'}"
            )
            break
    if not config:
        logger.warning("No config.json found — using defaults")

    _config_cache = {**DEFAULT_CONFIG, **config}
    _config_cache["system_prompt"] = (
        config.get("system_prompt") or DEFAULT_SYSTEM_PROMPT
    )
    _config_cache["analysis_prompt"] = (
        config.get("analysis_prompt") or DEFAULT_ANALYSIS_PROMPT
    )
    return _config_cache


def save_config(cfg: dict) -> None:
    """保存配置并更新缓存。空提示词回落默认值。写失败向上抛出。"""
    global _config_cache
    merged = {**DEFAULT_CONFIG, **cfg}
    merged["system_prompt"] = cfg.get("system_prompt") or DEFAULT_SYSTEM_PROMPT
    merged["analysis_prompt"] = cfg.get("analysis_prompt") or DEFAULT_ANALYSIS_PROMPT

    path = _get_save_path()
    # 原子写:先写临时文件再同目录替换,写入中断不会产生截断的 config.json
    tmp_path = path.with_name(path.name + ".tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)
    _config_cache = merged
    key = merged.get("api_key", "")
    logger.info(
        f"Config saved to: {path} | key={'(set)' if key else '(empty)'}"
    )


def resource_path(name: str) -> str:
    """资源文件路径：frozen → exe 目录/_MEIPASS；dev → host_app/。"""
    if getattr(sys, 'frozen', False):
        for base in (Path(sys.executable).parent, Path(getattr(sys, '_MEIPASS', ''))):
            p = base / name
            if p.exists():
                return str(p)
    return str(Path(__file__).parent.parent / name)


# ── 数值工具 ────────────────────────────────────────────

def _r4(v: float) -> float:
    """四舍五入到 4 位小数（摘要体积控制）。"""
    return round(float(v), 4)


def _calc_uniformity(grid: np.ndarray) -> float:
    """计算磁场均匀性: (max-min)/|mean| * 100%"""
    valid = grid[~np.isnan(grid)]
    if valid.size == 0:
        return 0.0
    vmin, vmax = float(np.nanmin(valid)), float(np.nanmax(valid))
    mean_val = float(np.nanmean(valid))
    if abs(mean_val) < 1e-9:
        return 0.0
    return (vmax - vmin) / abs(mean_val) * 100.0


def _find_peak_position(grid: np.ndarray, x: np.ndarray, y: np.ndarray) -> dict:
    """寻找最大值坐标（x/y 轴坐标）。"""
    if grid.size == 0:
        return {"value": None, "x": None, "y": None}
    idx = np.nanargmax(grid)
    row, col = divmod(int(idx), grid.shape[1])
    return {
        "value": _r4(grid[row, col]),
        "x": _r4(x[col]) if col < len(x) else None,
        "y": _r4(y[row]) if row < len(y) else None,
    }


def _find_valley_position(grid: np.ndarray, x: np.ndarray, y: np.ndarray) -> dict:
    """寻找最小值坐标（x/y 轴坐标）。"""
    if grid.size == 0:
        return {"value": None, "x": None, "y": None}
    idx = np.nanargmin(grid)
    row, col = divmod(int(idx), grid.shape[1])
    return {
        "value": _r4(grid[row, col]),
        "x": _r4(x[col]) if col < len(x) else None,
        "y": _r4(y[row]) if row < len(y) else None,
    }


def _column_stats(col: np.ndarray) -> dict:
    """单列统计：count / nan_ratio / 极值 / 均值 / 标准差 / 中位数 / 分位数。"""
    col = np.asarray(col, dtype=np.float64)
    valid = col[~np.isnan(col)]
    if valid.size == 0:
        return {
            "count": int(col.size), "nan_ratio": 1.0,
            "min": None, "max": None, "mean": None, "std": None,
            "median": None, "p5": None, "p95": None,
        }
    p5, p95 = np.nanpercentile(valid, [5, 95])
    return {
        "count": int(col.size),
        "nan_ratio": _r4(1.0 - valid.size / col.size),
        "min": _r4(valid.min()), "max": _r4(valid.max()),
        "mean": _r4(valid.mean()), "std": _r4(valid.std()),
        "median": _r4(np.nanmedian(valid)),
        "p5": _r4(p5), "p95": _r4(p95),
    }


def _block_mean(grid: np.ndarray, max_n: int = 20) -> np.ndarray:
    """分块均值降采样到 ≤ max_n×max_n。"""
    a = np.asarray(grid, dtype=np.float64)
    ny, nx = a.shape
    if ny <= max_n and nx <= max_n:
        return a
    by = max(1, math.ceil(ny / max_n))
    bx = max(1, math.ceil(nx / max_n))
    ny2, nx2 = (ny // by) * by, (nx // bx) * bx
    a = a[:ny2, :nx2].reshape(ny2 // by, by, nx2 // bx, bx)
    # nanmean 的全 NaN 块警告是 warnings.warn 发出的，errstate 压不住
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmean(a, axis=(1, 3))


def _downsample_1d(seq: np.ndarray, max_n: int = 40) -> np.ndarray:
    """等距抽样到 ≤ max_n 点。"""
    seq = np.asarray(seq, dtype=np.float64)
    n = len(seq)
    if n <= max_n:
        return seq
    idx = np.linspace(0, n - 1, max_n).round().astype(int)
    return seq[idx]


def _json_list(values: np.ndarray) -> list:
    """ndarray → JSON 列表，NaN 转 None，保留 2 位小数（摘要体积控制）。"""
    return [None if np.isnan(v) else round(float(v), 2) for v in values]


# ── 数据摘要构建 ────────────────────────────────────────

def build_grid_digest(x: np.ndarray, y: np.ndarray, grid: np.ndarray) -> Optional[dict]:
    """网格数据的结构化统计摘要（目标 ≤ 5KB）。

    退化网格（单行/单列或整幅 NaN）返回 None：np.gradient 要求每轴至少
    2 个元素，np.nanargmax 在全 NaN 时会抛 ValueError；异常若穿透 Qt 槽
    会直接终止进程。
    """
    grid = np.asarray(grid, dtype=np.float64)
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    if (grid.ndim != 2 or grid.size == 0 or min(grid.shape) < 2
            or x.size == 0 or y.size == 0 or not np.isfinite(grid).any()):
        return None
    ny, nx = grid.shape

    stats = _column_stats(grid.ravel())

    small = _block_mean(grid)
    with np.errstate(all="ignore"):
        gy, gx = np.gradient(small)
        mag = np.sqrt(gx ** 2 + gy ** 2)
    grad = {
        "min": _r4(np.nanmin(mag)), "max": _r4(np.nanmax(mag)),
        "mean": _r4(np.nanmean(mag)),
    }

    # 中心截面（行=沿X方向，列=沿Y方向）
    cross_x_vals = _downsample_1d(grid[ny // 2, :])
    cross_x_coords = _downsample_1d(x)
    cross_y_vals = _downsample_1d(grid[:, nx // 2])
    cross_y_coords = _downsample_1d(y)

    # 直方图（10 箱）
    valid = grid[~np.isnan(grid)]
    if valid.size > 0:
        counts, edges = np.histogram(valid, bins=10)
        hist = {"edges": [round(float(e), 2) for e in edges],
                "counts": [int(c) for c in counts]}
    else:
        hist = {"edges": [], "counts": []}

    return {
        "shape": [int(ny), int(nx)],
        "x_range": [_r4(x.min()), _r4(x.max())],
        "y_range": [_r4(y.min()), _r4(y.max())],
        "dx": _r4(np.mean(np.diff(x))) if len(x) > 1 else None,
        "dy": _r4(np.mean(np.diff(y))) if len(y) > 1 else None,
        "stats": stats,
        "uniformity_pct": _r4(_calc_uniformity(grid)),
        "peak": _find_peak_position(grid, x, y),
        "valley": _find_valley_position(grid, x, y),
        "coarse_grid": {
            "rows": int(small.shape[0]), "cols": int(small.shape[1]),
            "x0": _r4(x.min()), "x1": _r4(x.max()),
            "y0": _r4(y.min()), "y1": _r4(y.max()),
            "values": [_json_list(row) for row in small],
        },
        "cross_x": {"coords": _json_list(cross_x_coords),
                    "values": _json_list(cross_x_vals)},
        "cross_y": {"coords": _json_list(cross_y_coords),
                    "values": _json_list(cross_y_vals)},
        "histogram": hist,
        "gradient": grad,
    }


def _unit_strip(name: str) -> str:
    """去掉单位后缀："X(mm)" → "X"。"""
    return name.split("(")[0].strip()


def _find_column(columns: dict, targets: tuple[str, ...]) -> Optional[str]:
    """先精确匹配，再按单位剥离匹配。"""
    for t in targets:
        if t in columns:
            return t
    for t in targets:
        for name in columns:
            if _unit_strip(name) == t:
                return name
    return None


def build_csv_digest(columns: dict, file_path: str) -> dict:
    """CSV 列数据 → 统计摘要（自动识别 X/Y/BZ 并附网格摘要）。"""
    rows = len(next(iter(columns.values()))) if columns else 0
    digest = {
        "source": "csv",
        "file": Path(file_path).name,
        "rows": rows,
        "columns": {name: _column_stats(col) for name, col in columns.items()},
        "channel": "BZ",
        "value_column": _find_column(
            columns, ("BZ_corrected", "BZ", "B_corrected", "B")),
        "field": None,
    }

    x_key = _find_column(columns, ("X",))
    y_key = _find_column(columns, ("Y",))
    v_key = digest["value_column"]
    if not (x_key and y_key and v_key):
        return digest

    x = columns[x_key]
    y = columns[y_key]
    v = columns[v_key]
    valid = ~(np.isnan(x) | np.isnan(y) | np.isnan(v))

    xu = np.unique(x[valid])
    yu = np.unique(y[valid])
    if xu.size * yu.size == int(valid.sum()) and xu.size > 1 and yu.size > 1:
        # 网格点完整：唯一坐标直接整形
        grid = np.full((yu.size, xu.size), np.nan)
        col_idx = np.searchsorted(xu, x[valid])
        row_idx = np.searchsorted(yu, y[valid])
        grid[row_idx, col_idx] = v[valid]
        digest["field"] = build_grid_digest(xu, yu, grid)
    elif int(valid.sum()) > 0:
        # 散点数据：20×20 分块均值（histogram2d 求和 / 计数）
        with np.errstate(all="ignore"):
            s, xe, ye = np.histogram2d(x[valid], y[valid], bins=20, weights=v[valid])
            c, _, _ = np.histogram2d(x[valid], y[valid], bins=20)
        with np.errstate(all="ignore"):
            grid = np.where(c > 0, s / c, np.nan)
        xc = (xe[:-1] + xe[1:]) / 2
        yc = (ye[:-1] + ye[1:]) / 2
        digest["field"] = build_grid_digest(xc, yc, grid)

    return digest


def build_live_digest(data_store) -> Optional[dict]:
    """实时扫描数据（DataStore）→ 统计摘要；无数据/退化网格返回 None。"""
    x, y, grid = data_store.get_heatmap_data()
    if grid.size == 0:
        return None
    field = build_grid_digest(x, y, grid)
    if field is None:
        # 单行/单列扫描或整幅 NaN，摘要无意义
        return None

    digest = {
        "source": "live",
        "channel": "BZ",
        "points": data_store.scan_count,
        "z_height": _r4(data_store.platform_config.z_mm),
        "baseline_enabled": bool(data_store.baseline_enabled),
        "field": field,
    }

    if data_store.baseline_quality is not None:
        _, _, gc = data_store.get_corrected_heatmap_data()
        with np.errstate(all="ignore"):
            digest["baseline_corrected"] = {
                "min": _r4(np.nanmin(gc)), "max": _r4(np.nanmax(gc)),
                "mean": _r4(np.nanmean(gc)), "std": _r4(np.nanstd(gc)),
                "uniformity_pct": _r4(_calc_uniformity(gc)),
            }
    return digest


# ── 流式 API 调用 ───────────────────────────────────────

class AIError(Exception):
    """面向用户的 AI 调用错误（message 为中文提示）。"""


def build_analysis_message(template: str, digest_json: str) -> str:
    """分析提示词模板填充：{data_summary} 占位替换；模板无占位则追加。"""
    if "{data_summary}" in template:
        return template.replace("{data_summary}", digest_json)
    return f"{template}\n\n数据摘要：\n{digest_json}"


def stream_chat(messages: list[dict],
                stop_event: Optional[threading.Event] = None) -> Iterator[str]:
    """OpenAI 兼容 chat/completions 流式调用，逐段 yield 文本增量。"""
    config = load_config()
    api_key = config.get("api_key", "")
    api_url = config.get("api_url", "")
    model = config.get("model", "")

    if not api_key or not api_url:
        raise AIError("AI 配置不完整，请先在 设置 → AI 助手 中填写请求地址和 API Key")

    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0.7,
        "stream": True,
    }
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }

    try:
        resp = requests.post(
            api_url, headers=headers, json=payload,
            stream=True, timeout=(10, 120),
        )
    except requests.exceptions.Timeout:
        raise AIError("请求超时，请检查网络后重试")
    except requests.exceptions.ConnectionError:
        raise AIError("无法连接到 API 服务器，请检查请求地址与网络")
    except requests.exceptions.RequestException as e:
        raise AIError(f"AI 请求异常: {e}")

    try:
        if resp.status_code != 200:
            body = resp.text[:300]
            raise AIError(f"API 请求失败 (HTTP {resp.status_code}): {body}")

        for line in resp.iter_lines(decode_unicode=True):
            if stop_event is not None and stop_event.is_set():
                break
            if not line:
                continue
            line = line.strip()
            if not line.startswith("data:"):
                continue  # 心跳/注释行
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                obj = json.loads(data)
            except json.JSONDecodeError:
                continue
            delta = (obj.get("choices") or [{}])[0].get("delta") or {}
            # reasoning 不推给 UI（用户只看到"正在思考中"指示）
            text = delta.get("content")
            if text:
                yield text
    except requests.exceptions.Timeout:
        raise AIError("请求超时，请检查网络后重试")
    except requests.exceptions.ConnectionError:
        raise AIError("连接中断，请检查网络后重试")
    except requests.exceptions.RequestException as e:
        raise AIError(f"AI 请求异常: {e}")
    finally:
        resp.close()


if __name__ == "__main__":
    # 自检：合成高斯网格 + NaN 空洞，断言摘要体积与降采样上限
    ny, nx = 150, 200
    x = np.linspace(0, 60, nx)
    y = np.linspace(0, 50, ny)
    xx, yy = np.meshgrid(x, y)
    grid = 100 + 20 * np.exp(-((xx - 30) ** 2 + (yy - 25) ** 2) / 200)
    grid[yy > 45] = np.nan  # 模拟扫描缺失区域

    d = build_grid_digest(x, y, grid)
    assert d["coarse_grid"]["rows"] <= 20 and d["coarse_grid"]["cols"] <= 20
    assert len(d["cross_x"]["values"]) <= 40 and len(d["cross_y"]["values"]) <= 40
    assert len(d["histogram"]["counts"]) == 10
    assert d["stats"]["count"] > 0 and 0 < d["stats"]["nan_ratio"] < 1
    assert d["peak"]["value"] > d["valley"]["value"]

    cols = {
        "X(mm)": xx.ravel(), "Y(mm)": yy.ravel(), "BZ(Gs)": grid.ravel(),
    }
    c = build_csv_digest(cols, "测试.csv")
    assert c["value_column"] == "BZ(Gs)" and c["field"] is not None
    assert c["channel"] == "BZ"
    assert c["rows"] == nx * ny

    # 旧格式兼容:B(Gs) 仍能被识别
    c_old = build_csv_digest(
        {"X(mm)": xx.ravel(), "Y(mm)": yy.ravel(), "B(Gs)": grid.ravel()},
        "旧格式.csv")
    assert c_old["value_column"] == "B(Gs)"

    s = json.dumps(c, ensure_ascii=False)
    assert len(s) < 6000, f"digest too large: {len(s)}"
    print(f"ai_manager self-check OK — digest {len(s)} bytes")

    # 完整网格路径（无 NaN 空洞 → 唯一坐标直接整形）
    mask = (yy <= 45).ravel()
    c2 = build_csv_digest(
        {k: v[mask] for k, v in cols.items()}, "完整网格.csv",
    )
    assert c2["field"]["shape"] == [135, nx]
    s2 = json.dumps(c2, ensure_ascii=False)
    assert len(s2) < 6000, f"complete-grid digest too large: {len(s2)}"
    print(f"complete-grid path OK — digest {len(s2)} bytes")
