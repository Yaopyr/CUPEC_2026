"""串口/WiFi 文本协议 — 数据行解析、命令构造与扫描点数/耗时估算。"""

from __future__ import annotations
import math
import re
from dataclasses import dataclass
from typing import Optional, Union

# B 与 BX 字段都接受 nan/-nan:固件在对应传感器异常时输出 nan,不应静默丢弃该点。
# BX 为行尾可选组(旧固件无此字段 → nan);不加 $ 尾锚,未来固件追加字段时旧 host 仍能解析前段
RE_SCAN_DATA = re.compile(
    r"SCAN,X=(-?[\d.]+),Y=(-?[\d.]+),Z=(-?[\d.]+),B=(-?[\d.]+|-?nan)"
    r"(?:,BX=(-?[\d.]+|-?nan))?"
)
# BX 追加在行尾(不在中间):组 1-4 含义不变,且旧 host 的此正则仍能匹配新固件的行(前向兼容)
RE_IDLE_DATA = re.compile(
    r"B=(-?[\d.]+|ERR)Gs?\s+F=([01]) W=(\d+) T=([\d]+)s(?:\s+BX=(-?[\d.]+|ERR)Gs?)?"
)
RE_FW_MESSAGE = re.compile(r"^(ERROR|WARNING):\s*(.+)$")
RE_OVERFLOW = re.compile(r"^SCAN,OVERFLOW=(\d+)$")

@dataclass
class ScanPoint:
    x: float
    y: float
    z: float
    b: float                        # 主传感器(BZ)
    bx: float = float("nan")        # 新传感器(BX);旧固件无此字段 → nan


@dataclass
class IdleData:
    field_gs: float                 # 主传感器(BZ)
    filter_on: bool
    window_size: int
    uptime_s: int
    bx_gs: float = float("nan")     # 新传感器(BX);旧固件无此字段 → nan


@dataclass
class FirmwareMessage:
    level: str   # "ERROR" | "WARNING"
    text: str


@dataclass
class OverflowWarning:
    count: int


@dataclass
class PlatformConfig:
    x_mm: float = 150.0      # X: 行程(0 ~ x)
    y_min_mm: float = 0.0    # Y: 负端软限位(=归零堵转点)
    y_max_mm: float = 130.0  # Y: 正端软限位(硬件限位固定 0~130)
    z_mm: float = 100.0      # Z: 行程(顶部止点=0,向下为负)


@dataclass
class ScanConfig:
    cmd: str = "scan_line"
    x0_mm: float = 0.0
    x1_mm: float = 150.0
    y0_mm: float = 0.0
    y1_mm: float = 130.0
    z_mm: float = 1.0        # 提离：对刀接触样品后正向退回的距离(mm)
    res_x_mm: float = 0.1    # 默认 0.1mm
    res_y_mm: float = 0.5    # 默认 0.5mm；150×130 满幅约 39 万点，超过上限时需缩小范围
    speed_mmps: float = 15.0
    dir: str = "x"  # 扫描方向："x"=沿X轴（默认），"y"=沿Y轴
    repeat: int = 1  # 扫描次数：同一组参数连续扫描的轮数（不在下发命令中，仅上位机使用）


# 上位机内存/刷新能力的硬上限。超过该值不再启动扫描（避免跑到一半静默丢数据）。
# 200k 点约占几十 MB 内存，且刷新已做节流；更大规模请降低分辨率或缩小扫描区域。
MAX_SCAN_POINTS = 200_000


def scan_estimate(cfg: ScanConfig) -> tuple[int, float]:
    """估算扫描点数与耗时（秒）。仅用于启动前提示/拦截，偏保守。

    固件现在为单向采样：每行只在前向 0→终点 采样，行末返回 0 的整段不采样，
    所以耗时 = 前向扫描 + 返回行程（返回不产生数据点）。点数仍按前向网格点计。
    """
    nx = int(max(0.0, cfg.x1_mm - cfg.x0_mm) / max(cfg.res_x_mm, 1e-6)) + 1
    ny = int(max(0.0, cfg.y1_mm - cfg.y0_mm) / max(cfg.res_y_mm, 1e-6)) + 1
    points = max(1, nx * ny)
    speed = max(cfg.speed_mmps, 1e-3)
    if cfg.dir == "y":
        length, rows, step = max(0.0, cfg.y1_mm - cfg.y0_mm), nx, cfg.res_y_mm
    else:
        length, rows, step = max(0.0, cfg.x1_mm - cfg.x0_mm), ny, cfg.res_x_mm
    if cfg.cmd == "scan_point":
        # 前向：每点驻留 0.2s + 移动 + 到位判定；返回：每行一次整行行程
        seconds = (points * (0.2 + max(step, 0.01) / speed + 0.45)
                   + rows * (length / speed + 0.4))
    else:
        # 线扫：前向 + 返回各走一趟，再加每行慢轴步进/稳定开销
        seconds = 2.0 * length * rows / speed + rows * 0.6 + 30.0
    return int(points), float(seconds)


class CommandBuilder:
    @staticmethod
    def home(speed: Optional[float] = None) -> str:
        """归零。speed 省略时固件用缺省归零速度(MOTOR_HOME_SPEED_MMPS,20 mm/s)。"""
        if speed is None:
            return '{"cmd":"home"}'
        return '{"cmd":"home","speed":' + _format_float(speed) + "}"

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
            f'"ymin":{_format_float(platform.y_min_mm)},'
            f'"ymax":{_format_float(platform.y_max_mm)},'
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
                    bx=float(m.group(5)) if m.group(5) is not None else float("nan"),
                )
            except ValueError:
                return None

        m = RE_IDLE_DATA.match(line)
        if m:
            def _field(s) -> float:
                # ERR(固件上报异常) / 缺省(旧固件) → nan
                if s is None or s == "ERR":
                    return float("nan")
                try:
                    return float(s)
                except ValueError:
                    return float("nan")

            return IdleData(
                field_gs=_field(m.group(1)),
                filter_on=m.group(2) == "1",
                window_size=int(m.group(3)),
                uptime_s=int(m.group(4)),
                bx_gs=_field(m.group(5)),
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

    @staticmethod
    def is_home_done(line: str) -> bool:
        """归零完成行。旧固件仅从串口输出,新固件同时经 WiFi 输出。"""
        return line.strip().startswith("HOME,DONE")


if __name__ == "__main__":
    # 自检:新旧两种行格式的解析(新固件带 BX / 旧固件无 BX)
    import math as _m

    p = DataParser.parse_line("SCAN,X=10.000,Y=-5.000,Z=0.000,B=12.345,BX=-2.310")
    assert isinstance(p, ScanPoint) and p.b == 12.345 and abs(p.bx + 2.310) < 1e-9, p

    p = DataParser.parse_line("SCAN,X=10.000,Y=5.000,Z=0.000,B=12.345")
    assert isinstance(p, ScanPoint) and p.b == 12.345 and _m.isnan(p.bx), p

    p = DataParser.parse_line("SCAN,X=1.000,Y=2.000,Z=3.000,B=nan,BX=4.500")
    assert isinstance(p, ScanPoint) and _m.isnan(p.b) and p.bx == 4.5, p

    d = DataParser.parse_line("B=12.345Gs F=1 W=8 T=123s BX=-2.310Gs")
    assert isinstance(d, IdleData) and d.filter_on and d.window_size == 8 and d.uptime_s == 123
    assert d.field_gs == 12.345 and abs(d.bx_gs + 2.310) < 1e-9, d

    d = DataParser.parse_line("B=12.345Gs F=1 W=8 T=123s")
    assert isinstance(d, IdleData) and _m.isnan(d.bx_gs), d

    d = DataParser.parse_line("B=ERRGs F=0 W=8 T=9s BX=ERRGs")
    assert isinstance(d, IdleData) and _m.isnan(d.field_gs) and _m.isnan(d.bx_gs), d

    # 平台配置:Y 为区间,命令用 ymin/ymax(负止点=归零零点);Y 硬件限位固定 0~130
    cfg = PlatformConfig()
    assert cfg.y_min_mm == 0.0 and cfg.y_max_mm == 130.0, cfg
    assert CommandBuilder.config(cfg) == '{"cmd":"config","x":150,"ymin":0,"ymax":130,"z":100}'
    assert ScanConfig().cmd == "scan_line"
    assert ScanConfig().z_mm == 1.0 and ScanConfig().res_x_mm == 0.1
    assert ScanConfig().y1_mm == 130.0
    assert ScanConfig().repeat == 1

    # 归零完成行(上位机多次扫描的握手信号)
    assert DataParser.is_home_done("HOME,DONE X=0 Y=0 Z=0")
    assert DataParser.is_home_done("  HOME,DONE X=0 Y=0 Z=0\r\n")
    assert not DataParser.is_home_done("SCAN,DONE")

    print("protocol self-check OK")
