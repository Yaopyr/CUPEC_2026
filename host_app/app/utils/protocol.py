import re
import json
import math
from dataclasses import dataclass, field
from typing import Optional

RE_SCAN_DATA = re.compile(
    r"SCAN,X=([\d.]+),Y=([\d.]+),Z=([\d.]+),B=([-\s]?[\d.]+)"
)
RE_IDLE_DATA = re.compile(
    r"B=([-\s]?[\d.]+)Gs F=([01]) T=([\d]+)s"
)
RE_NUMBER = re.compile(r"([-]?[\d.]+)")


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
    uptime_s: int


@dataclass
class PlatformConfig:
    x_mm: float = 100.0
    y_mm: float = 100.0
    z_mm: float = 186.0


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
    speed_hz: float = 1000
    return_speed_hz: float = 1000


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
            f'"speed":{_format_float(cfg.speed_hz)}',
            f'"returnspeed":{_format_float(cfg.return_speed_hz)}',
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
    def decel(on: bool) -> str:
        return '{"cmd":"decel","on":' + ("1}" if on else "0}")


def _format_float(v: float) -> str:
    if v == int(v):
        return str(int(v))
    return f"{v:.1f}"


class DataParser:
    @staticmethod
    def parse_line(line: str) -> Optional[ScanPoint | IdleData]:
        line = line.strip()
        if not line:
            return None

        m = RE_SCAN_DATA.match(line)
        if m:
            return ScanPoint(
                x=float(m.group(1)),
                y=float(m.group(2)),
                z=float(m.group(3)),
                b=float(m.group(4)),
            )

        m = RE_IDLE_DATA.match(line)
        if m:
            b_str = m.group(1).strip()
            return IdleData(
                field_gs=float(b_str) if b_str else 0.0,
                filter_on=m.group(2) == "1",
                uptime_s=int(m.group(3)),
            )

        return None

    @staticmethod
    def is_scan_done(line: str) -> bool:
        return line.strip() == "SCAN,DONE"
