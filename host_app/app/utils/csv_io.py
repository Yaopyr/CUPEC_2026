"""CSV 列读取与磁场列解析（纯 numpy，无 Qt）。

兼容本应用的导出格式 X(mm),Y(mm),Z(mm),BZ(Gs),BX(Gs)，以及旧 CSV 的 B(Gs)
和 Excel 另存的 GBK/UTF-8 BOM。融合分析页单独使用，不改现有数据分析页的导入逻辑。
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

_ENCODINGS = ("utf-8-sig", "gb18030", "utf-8")
_DELIMITERS = (",", "\t", ";")


@dataclass
class CsvData:
    columns: dict[str, np.ndarray]
    path: str
    n_rows: int
    n_cols: int
    encoding: str
    delimiter: str
    warnings: list[str] = field(default_factory=list)


def _read_text(path: str) -> tuple[str, str]:
    raw = Path(path).read_bytes()
    last_err: Exception | None = None
    for enc in _ENCODINGS:
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError as e:
            last_err = e
    raise ValueError(f"无法识别文件编码（已尝试 UTF-8/GB18030）: {last_err}")


def _detect_delimiter(text: str) -> str:
    # 取第一行非空内容，选字段数最多的分隔符
    first = ""
    for line in text.splitlines():
        if line.strip():
            first = line
            break
    if not first:
        return ","
    best = ","
    best_n = 0
    for delim in _DELIMITERS:
        try:
            n = len(next(csv.reader([first], delimiter=delim)))
        except Exception:
            n = 0
        if n > best_n:
            best, best_n = delim, n
    return best


def read_csv_columns(path: str) -> CsvData:
    """读取 CSV 为 {列名: float ndarray}；非数字/空单元格 → NaN。

    编码回退 utf-8-sig → gb18030 → utf-8；分隔符回退逗号/制表符/分号。
    重复表头会去重并 warning；短行补 NaN。
    """
    text, encoding = _read_text(path)
    delimiter = _detect_delimiter(text)

    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delimiter)
            if any(str(c).strip() for c in r)]
    if not rows:
        raise ValueError("CSV 文件为空")
    raw_headers = [str(h).lstrip("﻿").strip() for h in rows[0]]
    if not raw_headers:
        raise ValueError("CSV 没有表头")

    warnings: list[str] = []
    headers: list[str] = []
    seen: dict[str, int] = {}
    for i, h in enumerate(raw_headers):
        name = h if h else f"col{i + 1}"
        if name in seen:
            seen[name] += 1
            name = f"{name}_{seen[name]}"
            warnings.append(f"重复表头已重命名: {h} → {name}")
        else:
            seen[name] = 1
        headers.append(name)

    data_rows = rows[1:]
    n_rows = len(data_rows)
    n_cols = len(headers)
    columns: dict[str, np.ndarray] = {}
    short_rows = 0
    for ci, h in enumerate(headers):
        vals = np.empty(n_rows, dtype=np.float64)
        for ri, row in enumerate(data_rows):
            if ci >= len(row):
                vals[ri] = np.nan
                continue
            cell = str(row[ci]).strip()
            if not cell:
                vals[ri] = np.nan
                continue
            try:
                vals[ri] = float(cell)
            except ValueError:
                vals[ri] = np.nan
        columns[h] = vals
    if n_rows and any(len(r) < n_cols for r in data_rows):
        short_rows = sum(1 for r in data_rows if len(r) < n_cols)
        warnings.append(f"{short_rows} 行短于表头，缺列按 NaN 处理")

    return CsvData(
        columns=columns, path=str(path), n_rows=n_rows, n_cols=n_cols,
        encoding=encoding, delimiter=delimiter, warnings=warnings,
    )


def _base(name: str) -> str:
    return name.split("(")[0].strip()


def find_column(columns: dict[str, np.ndarray], candidates: tuple[str, ...]) -> str | None:
    """精确名优先，其次大小写不敏感，再按去单位基础名匹配。"""
    for cand in candidates:
        if cand in columns:
            return cand
    for cand in candidates:
        for name in columns:
            if name.upper() == cand.upper():
                return name
    for cand in candidates:
        for name in columns:
            if _base(name).upper() == cand.upper():
                return name
    return None


def resolve_field_columns(columns: dict[str, np.ndarray]) -> dict:
    """解析 X/Y/Z/BZ/BX；BZ 旧名 B；raw 优先，*_corrected 仅回退。

    关键: BX 缺失必须是 None，绝不能回退成 BZ 冒充。
    """
    x = find_column(columns, ("X",))
    y = find_column(columns, ("Y",))
    z = find_column(columns, ("Z",))
    bz_raw = find_column(columns, ("BZ", "B"))
    bx_raw = find_column(columns, ("BX",))
    bz_corr = find_column(columns, ("BZ_corrected", "B_corrected"))
    bx_corr = find_column(columns, ("BX_corrected",))

    bz = bz_raw
    bz_is_corrected = False
    if bz is None and bz_corr is not None:
        bz, bz_is_corrected = bz_corr, True

    bx = bx_raw
    bx_is_corrected = False
    if bx is None and bx_corr is not None:
        bx, bx_is_corrected = bx_corr, True

    return {
        "x": x, "y": y, "z": z,
        "bz": bz, "bx": bx,
        "bz_is_corrected": bz_is_corrected,
        "bx_is_corrected": bx_is_corrected,
        "bz_missing": bz is None,
        "bx_missing": bx is None,
    }


if __name__ == "__main__":
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "ok.csv"
        p.write_text(
            "X(mm),Y(mm),Z(mm),BZ(Gs),BX(Gs)\n"
            "0,0,0,1.5,0.5\n1,0,0,2.5,1.5\n0,1,0,3.5,2.5\n1,1,0,4.5,3.5\n",
            encoding="utf-8-sig",
        )
        d = read_csv_columns(str(p))
        assert d.n_rows == 4 and d.n_cols == 5
        r = resolve_field_columns(d.columns)
        assert r["x"] == "X(mm)" and r["bz"] == "BZ(Gs)" and r["bx"] == "BX(Gs)"
        assert not r["bx_missing"] and not r["bz_missing"]
        assert np.allclose(d.columns["BZ(Gs)"], [1.5, 2.5, 3.5, 4.5])

        # 旧 CSV: B(Gs), 无 BX
        p2 = Path(td) / "old.csv"
        p2.write_text("X,Y,B\n0,0,1\n1,0,2\n0,1,3\n1,1,4\n", encoding="utf-8")
        d2 = read_csv_columns(str(p2))
        r2 = resolve_field_columns(d2.columns)
        assert r2["bz"] == "B" and r2["bx"] is None and r2["bx_missing"]

        # GBK + 分号 + 中文列名文本
        p3 = Path(td) / "gbk.csv"
        p3.write_bytes("X;Y;BZ;BX;备注\n0;0;1;2;测试\n1;0;2;3;正常\n".encode("gb18030"))
        d3 = read_csv_columns(str(p3))
        assert d3.encoding == "gb18030" and d3.delimiter == ";"
        assert np.isnan(d3.columns["备注"][0])  # 非数字文本 → NaN

        # 只有 BZ_corrected 时回退, 但不能冒充 raw
        p4 = Path(td) / "corr.csv"
        p4.write_text("X,Y,BZ_corrected,BX_corrected\n0,0,1,2\n1,0,2,3\n",
                      encoding="utf-8")
        d4 = read_csv_columns(str(p4))
        r4 = resolve_field_columns(d4.columns)
        assert r4["bz"] == "BZ_corrected" and r4["bz_is_corrected"]
        assert r4["bx"] == "BX_corrected" and r4["bx_is_corrected"]

        # 空文件/只有表头
        p5 = Path(td) / "empty.csv"
        p5.write_text("", encoding="utf-8")
        try:
            read_csv_columns(str(p5))
            raise AssertionError("空文件应报错")
        except ValueError:
            pass

    print("csv_io self-check OK")
