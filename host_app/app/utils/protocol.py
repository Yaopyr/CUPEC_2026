from __future__ import annotations
import math
import re
from dataclasses import dataclass
from typing import Optional, Union

RE_SCAN_DATA = re.compile(
    # B 字段接受 nan/-nan:固件在传感器异常时会输出 B=nan,不应静默丢弃该点
    r"SCAN,X=(-?[\d.]+),Y=(-?[\d.]+),Z=(-?[\d.]+),B=(-?[\d.]+|-?nan)"
)
RE_IDLE_DATA = re.compile(
    r"B=(-?[\d.]+|ERR)Gs?\s+F=([01]) W=(\d+) T=([\d]+)s"
)
RE_FW_MESSAGE = re.compile(r"^(ERROR|WARNING):\s*(.+)$")
RE_OVERFLOW = re.compile(r"^SCAN,OVERFLOW=(\d+)$")

@dataclass
class ScanPoint:
    x: float
    y: float
    z: float
    b: float


@dataclass
class IdleData:
    field_gs: float
    filter_on: bool
    window_size: int
    uptime_s: int


@dataclass
class FirmwareMessage:
    level: str   # "ERROR" | "WARNING"
    text: str


@dataclass
class OverflowWarning:
    count: int


@dataclass
class PlatformConfig:
    x_mm: float = 100.0   # X: 行程(0 ~ x)
    y_mm: float = 75.0    # Y: ±半程(-y ~ +y,归零后零点居中)
    z_mm: float = 186.0   # Z: 行程(顶部止点=0,向下为负)


@dataclass
class ScanConfig:
    cmd: str = "scan_point"
    x0_mm: float = 0.0
    x1_mm: float = 100.0
    y0_mm: float = 0.0
    y1_mm: float = 100.0
    z_mm: float = 0.0
    res_x_mm: float = 0.1
    res_y_mm: float = 0.1
    speed_mmps: float = 10.0
    dir: str = "x"  # 扫描方向："x"=沿X轴（默认），"y"=沿Y轴


class CommandBuilder:
    @staticmethod
    def home() -> str:
        return '{"cmd":"home"}'

    @staticmethod
    def stop() -> str:
        return '{"cmd":"stop"}'

    @staticmethod
    def move(
        x: Optional[float] = None,
        y: Optional[float] = None,
        z: Optional[float] = None,
        speed: Optional[float] = None,
    ) -> str:
        parts = []
        if x is not None:
            parts.append(f'"x":{_format_float(x)}')
        if y is not None:
            parts.append(f'"y":{_format_float(y)}')
        if z is not None:
            parts.append(f'"z":{_format_float(z)}')
        if speed is not None:
            parts.append(f'"speed":{_format_float(speed)}')
        return '{"cmd":"move",' + ",".join(parts) + "}"

    @staticmethod
    def scan(cfg: ScanConfig) -> str:
        parts = [
            f'"x0":{_format_float(cfg.x0_mm)}',
            f'"x1":{_format_float(cfg.x1_mm)}',
            f'"y0":{_format_float(cfg.y0_mm)}',
            f'"y1":{_format_float(cfg.y1_mm)}',
            f'"z":{_format_float(cfg.z_mm)}',
            f'"resx":{_format_float(cfg.res_x_mm)}',
            f'"resy":{_format_float(cfg.res_y_mm)}',
            f'"speed":{_format_float(cfg.speed_mmps)}',
            f'"dir":"{cfg.dir}"',
        ]
        return f'{{"cmd":"{cfg.cmd}",' + ",".join(parts) + "}"

    @staticmethod
    def config(platform: PlatformConfig) -> str:
        return (
            '{"cmd":"config",'
            f'"x":{_format_float(platform.x_mm)},'
            f'"y":{_format_float(platform.y_mm)},'
            f'"z":{_format_float(platform.z_mm)}'
            "}"
        )

    @staticmethod
    def defect_mode(enable: bool) -> str:
        return f'{{"cmd":"defect","enable":{1 if enable else 0}}}'

def _format_float(v: float) -> str:
    if not math.isfinite(v):
        v = 0.0
    if v == int(v):
        return str(int(v))
    return f"{v:.1f}"


class DataParser:
    @staticmethod
    def parse_line(line: str) -> Optional[Union[ScanPoint, IdleData, FirmwareMessage, OverflowWarning]]:
        line = line.strip()
        if not line:
            return None

        m = RE_SCAN_DATA.match(line)
        if m:
            # 串口/WiFi 误码可能产生 "." 或 "1.2.3" 等非法浮点,必须捕获
            # 否则异常穿透到 PyQt 槽函数会导致应用直接退出
            try:
                return ScanPoint(
                    x=float(m.group(1)),
                    y=float(m.group(2)),
                    z=float(m.group(3)),
                    b=float(m.group(4)),
                )
            except ValueError:
                return None

        m = RE_IDLE_DATA.match(line)
        if m:
            b_str = m.group(1).strip()
            try:
                b_val = float(b_str) if b_str else 0.0
            except ValueError:
                b_val = 0.0
            if m.group(1) == "ERR":
                return IdleData(
                    field_gs=float("nan"),
                    filter_on=m.group(2) == "1",
                    window_size=int(m.group(3)),
                    uptime_s=int(m.group(4)),
                )
            return IdleData(
                field_gs=b_val,
                filter_on=m.group(2) == "1",
                window_size=int(m.group(3)),
                uptime_s=int(m.group(4)),
            )

        m = RE_FW_MESSAGE.match(line)
        if m:
            return FirmwareMessage(
                level=m.group(1),
                text=m.group(2).strip(),
            )

        m = RE_OVERFLOW.match(line)
        if m:
            return OverflowWarning(
                count=int(m.group(1)),
            )

        return None

    @staticmethod
    def is_scan_done(line: str) -> bool:
        return line.strip() == "SCAN,DONE"
