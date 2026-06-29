import re
from dataclasses import dataclass, field
from typing import Optional


# ── 固件数据格式 ──
# 空闲: B1=3.507 B2=-0.476 B3=-0.003 F=1 T=0s L=0.0mm R=0.0deg
# 扫描: angle,b1,b2,b3,screw_mm  (e.g. 10.0,0.523,0.340,0.055,20.0)
# 状态: Status: Idle|Running|Done L=... R=... Scan=...%
# 完成: SCAN,DONE
# 启动: === CUPEC 2026... / BOOT:... / System ready.

RE_IDLE = re.compile(
    r"B1=(-?\d+(?:\.\d+)?)\s+B2=(-?\d+(?:\.\d+)?)\s+B3=(-?\d+(?:\.\d+)?)"
    r"\s+F=([01])\s+T=(\d+)s\s+L=(\d+(?:\.\d+)?)mm\s+R=(\d+(?:\.\d+)?)deg"
)
RE_SCAN_LINE = re.compile(
    r"^(\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?),(\d+(?:\.\d+)?)"
    r"(?:,(\d),(\d),(\d))?$"  # 可选: S1,S2,S3 尖峰标志 (v2.5+)
)
RE_STATUS = re.compile(
    r"^Status:\s+(Idle|Running|Done)\s+L=(\d+(?:\.\d+)?)\s+R=(\d+(?:\.\d+)?)\s+Scan=(\d+(?:\.\d+)?)%"
)


@dataclass
class ScanPoint:
    """螺旋扫描数据点"""
    angle: float       # 旋转角度 (°)
    b1: float          # SEN1 磁场 (Gs)
    b2: float          # SEN2 磁场 (Gs)
    b3: float          # SEN3 磁场 (Gs)
    screw_mm: float    # 丝杆位置 (mm)
    s1_spike: bool = False   # SEN1 尖峰标志
    s2_spike: bool = False   # SEN2 尖峰标志
    s3_spike: bool = False   # SEN3 尖峰标志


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


@dataclass
class DefectRecord:
    """缺陷检测结果"""
    screw_mm: float = 0.0           # 缺陷中心丝杆位置 (mm)，用于排序
    angle_deg: float = 0.0           # 峰值点物理角度 (°)
    max_gs: float = 0.0              # 缺陷区域峰值磁场 (Gs)
    confirming: int = 0              # 确认传感器数 (1-3)
    confirming_sensors: list = field(default_factory=list)  # [1, 2, 3]
    confidence: str = "low"          # "high" | "medium" | "low"
    # ── 2D 区域合并新增字段 ──
    screw_start_mm: float = 0.0      # 伤痕起点 (mm)
    screw_end_mm: float = 0.0        # 伤痕终点 (mm)
    span_mm: float = 0.0             # 丝杆方向跨度 (mm)
    angle_start_deg: float = 0.0    # 伤痕角度起点 (°)
    angle_end_deg: float = 0.0      # 伤痕角度终点 (°)
    span_deg: float = 0.0            # 角度方向跨度 (°)
    shape: str = "point"             # 形态: "axial"|"patch"|"point"|"circumferential"
    sub_points: int = 1              # 组成该缺陷的原始候选点数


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
        return f'{{"cmd":"rotate","angle":{_fmt(angle)}}}'

    @staticmethod
    def rotate_to(angle: float) -> str:
        """旋转绝对角度 (°)"""
        return f'{{"cmd":"rotate_to","angle":{_fmt(angle)}}}'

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
    def filter_enable(enable: bool) -> str:
        return f'{{"cmd":"filter","val":"{"1" if enable else "0"}"}}'

    @staticmethod
    def filter_params(deadzone: float = -1, spike: float = -1, alpha: float = -1,
                      enabled: Optional[bool] = None) -> str:
        """设置滤波器参数。传 -1 表示不修改该参数"""
        parts = []
        if deadzone >= 0:
            parts.append(f'"deadzone":{_fmt(deadzone)}')
        if spike >= 0:
            parts.append(f'"spike":{_fmt(spike)}')
        if alpha >= 0:
            parts.append(f'"alpha":{_fmt(alpha)}')
        if enabled is not None:
            parts.append(f'"enabled":"{"1" if enabled else "0"}"')
        return '{' + f'"cmd":"filter",{",".join(parts)}' + '}'


def _fmt(v: float) -> str:
    if v == int(v):
        return str(int(v))
    return f"{v:.1f}"


class DataParser:
    """串口数据解析器"""

    @staticmethod
    def parse_line(line: str):
        """解析一行数据，返回 (type_str, data_obj) 或 None
        type_str: 'idle' | 'scan' | 'status' | 'scan_done' | 'boot_ready'
        """
        try:
            return DataParser._parse_line_impl(line)
        except (ValueError, AttributeError, IndexError) as e:
            from app.utils.logger import logger
            logger.warning(f"parse_line failed: {line!r}: {e}")
            return None

    @staticmethod
    def _parse_line_impl(line: str):
        line = line.strip()
        if not line:
            return None

        # 扫描完成
        if line == "SCAN,DONE":
            return ("scan_done", DeviceStatus(state="Done"))

        # 空闲数据
        m = RE_IDLE.search(line)
        if m:
            return ("idle", IdleData(
                b1=float(m.group(1).strip()) if m.group(1).strip() else 0.0,
                b2=float(m.group(2).strip()) if m.group(2).strip() else 0.0,
                b3=float(m.group(3).strip()) if m.group(3).strip() else 0.0,
                filter_on=m.group(4) == "1",
                uptime_s=int(m.group(5)),
                screw_mm=float(m.group(6)),
                rotary_deg=float(m.group(7)),
            ))

        # 扫描数据行
        m = RE_SCAN_LINE.match(line)
        if m:
            groups = m.groups()
            return ("scan", ScanPoint(
                angle=float(groups[0]),
                b1=float(groups[1].strip()) if groups[1].strip() else 0.0,
                b2=float(groups[2].strip()) if groups[2].strip() else 0.0,
                b3=float(groups[3].strip()) if groups[3].strip() else 0.0,
                screw_mm=float(groups[4]),
                s1_spike=(len(groups) > 5 and groups[5] == "1"),
                s2_spike=(len(groups) > 6 and groups[6] == "1"),
                s3_spike=(len(groups) > 7 and groups[7] == "1"),
            ))

        # 状态行
        m = RE_STATUS.match(line)
        if m:
            return ("status", DeviceStatus(
                state=m.group(1),
                screw_mm=float(m.group(2)),
                rotary_deg=float(m.group(3)),
                scan_progress=float(m.group(4)),
            ))

        # 启动就绪检测
        if line == "System ready.":
            return ("boot_ready", None)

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
