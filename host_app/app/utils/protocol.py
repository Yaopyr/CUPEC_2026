import re
import json
from dataclasses import dataclass, field
from typing import Optional


# ── 固件数据格式 ──
# 空闲: B1=3.507 B2=-0.476 B3=-0.003 F=1 T=0s L=0.0mm R=0.0deg
# 扫描: angle,b1,b2,b3,screw_mm  (e.g. 10.0,0.523,0.340,0.055,20.0)
# 状态: Status: Idle|Running|Done L=... R=... Scan=...%
# 完成: SCAN,DONE
# 启动: === CUPEC 2026... / BOOT:... / System ready.

RE_IDLE = re.compile(
    r"B1=([-\s]?[\d.]+)\s+B2=([-\s]?[\d.]+)\s+B3=([-\s]?[\d.]+)"
    r"\s+F=([01])\s+T=(\d+)s\s+L=([\d.]+)mm\s+R=([\d.]+)deg"
)
RE_SCAN_LINE = re.compile(
    r"^([\d.]+),([-\s]?[\d.]+),([-\s]?[\d.]+),([-\s]?[\d.]+),([\d.]+)$"
)
RE_STATUS = re.compile(
    r"^Status:\s+(Idle|Running|Done)\s+L=([\d.]+)\s+R=([\d.]+)\s+Scan=([\d.]+)%"
)


@dataclass
class ScanPoint:
    """螺旋扫描数据点"""
    angle: float       # 旋转角度 (°)
    b1: float          # SEN1 磁场 (Gs)
    b2: float          # SEN2 磁场 (Gs)
    b3: float          # SEN3 磁场 (Gs)
    screw_mm: float    # 丝杆位置 (mm)


@dataclass
class IdleData:
    """空闲状态数据"""
    b1: float = 0.0
    b2: float = 0.0
    b3: float = 0.0
    filter_on: bool = True
    uptime_s: int = 0
    screw_mm: float = 0.0
    rotary_deg: float = 0.0


@dataclass
class DeviceStatus:
    """设备状态"""
    state: str = "Idle"       # Idle | Running | Done
    screw_mm: float = 0.0
    rotary_deg: float = 0.0
    scan_progress: float = 0.0  # 0-100


@dataclass
class PlatformConfig:
    """平台配置"""
    x_mm: float = 180.0  # 丝杆最大行程


@dataclass
class ScanConfig:
    """扫描参数"""
    step_mm: float = 10.0       # 丝杆步距
    speed_hz: float = 400.0     # 旋转速度
    home_first: bool = False    # 是否先归零


class CommandBuilder:
    """JSON 命令构建器"""

    @staticmethod
    def home() -> str:
        return '{"cmd":"home"}'

    @staticmethod
    def stop() -> str:
        return '{"cmd":"stop"}'

    @staticmethod
    def move(x: float) -> str:
        """丝杆相对位移 (mm)"""
        return f'{{"cmd":"move","x":{_fmt(x)}}}'

    @staticmethod
    def move_to(x: float) -> str:
        """丝杆绝对定位 (mm)"""
        return f'{{"cmd":"move_to","x":{_fmt(x)}}}'

    @staticmethod
    def rotate(angle: float) -> str:
        """旋转相对角度 (°)"""
        return f'{{"cmd":"rotate","deg":{_fmt(angle)}}}'

    @staticmethod
    def rotate_to(angle: float) -> str:
        """旋转绝对角度 (°)"""
        return f'{{"cmd":"rotate_to","deg":{_fmt(angle)}}}'

    @staticmethod
    def scan(cfg: ScanConfig) -> str:
        cmd = "scan_home" if cfg.home_first else "scan"
        return (
            f'{{"cmd":"{cmd}",'
            f'"step":{_fmt(cfg.step_mm)},'
            f'"speed":{_fmt(cfg.speed_hz)}'
            f'}}'
        )

    @staticmethod
    def config(platform: PlatformConfig) -> str:
        return f'{{"cmd":"config","x":{_fmt(platform.x_mm)}}}'

    @staticmethod
    def speed(linear_hz: float, rotary_hz: float) -> str:
        return f'{{"cmd":"speed","linear":{_fmt(linear_hz)},"rotary":{_fmt(rotary_hz)}}}'

    @staticmethod
    def wifi(ssid: str, password: str) -> str:
        return json.dumps({"cmd": "wifi", "ssid": ssid, "password": password})

    @staticmethod
    def filter_enable(enable: bool) -> str:
        return f'{{"cmd":"filter","val":"{"1" if enable else "0"}"}}'


def _fmt(v: float) -> str:
    if v == int(v):
        return str(int(v))
    return f"{v:.1f}"


class DataParser:
    """串口数据解析器"""

    @staticmethod
    def parse_line(line: str):
        """解析一行数据，返回 ScanPoint | IdleData | DeviceStatus | None"""
        line = line.strip()
        if not line:
            return None

        # 扫描完成
        if line == "SCAN,DONE":
            return DeviceStatus(state="Done")

        # 空闲数据
        m = RE_IDLE.search(line)
        if m:
            return IdleData(
                b1=float(m.group(1).strip()) if m.group(1).strip() else 0.0,
                b2=float(m.group(2).strip()) if m.group(2).strip() else 0.0,
                b3=float(m.group(3).strip()) if m.group(3).strip() else 0.0,
                filter_on=m.group(4) == "1",
                uptime_s=int(m.group(5)),
                screw_mm=float(m.group(6)),
                rotary_deg=float(m.group(7)),
            )

        # 扫描数据行
        m = RE_SCAN_LINE.match(line)
        if m:
            return ScanPoint(
                angle=float(m.group(1)),
                b1=float(m.group(2).strip()) if m.group(2).strip() else 0.0,
                b2=float(m.group(3).strip()) if m.group(3).strip() else 0.0,
                b3=float(m.group(4).strip()) if m.group(4).strip() else 0.0,
                screw_mm=float(m.group(5)),
            )

        # 状态行
        m = RE_STATUS.match(line)
        if m:
            return DeviceStatus(
                state=m.group(1),
                screw_mm=float(m.group(2)),
                rotary_deg=float(m.group(3)),
                scan_progress=float(m.group(4)),
            )

        return None

    @staticmethod
    def is_scan_done(line: str) -> bool:
        return line.strip() == "SCAN,DONE"

    @staticmethod
    def is_boot_line(line: str) -> bool:
        """过滤启动横幅"""
        s = line.strip()
        return any(s.startswith(p) for p in (
            "BOOT:", "===", "System ready", "ESP-ROM:", "Build:",
            "rst:", "SPIWP:", "mode:", "load:", "entry", "Serial OK",
        ))
