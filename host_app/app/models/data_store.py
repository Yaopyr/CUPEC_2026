from typing import Optional
import numpy as np

from PyQt6.QtCore import QObject, pyqtSignal

from app.utils.protocol import ScanPoint, IdleData, PlatformConfig
from app.utils.logger import logger


class DataStore(QObject):
    scan_data_added = pyqtSignal(ScanPoint)
    scan_cleared = pyqtSignal()
    scan_completed = pyqtSignal()
    idle_data_updated = pyqtSignal(IdleData)

    MAX_SCAN_POINTS = 100000

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._scan_points: list[ScanPoint] = []
        self._idle_data: Optional[IdleData] = None
        self._is_scanning: bool = False
        self._platform_config = PlatformConfig()
        self._scan_count: int = 0

    @property
    def _scan_data(self) -> list[ScanPoint]:
        """main_window 使用的别名"""
        return self._scan_points

    @property
    def is_scanning(self) -> bool:
        return self._is_scanning

    @property
    def scan_points(self) -> list[ScanPoint]:
        return self._scan_points

    @property
    def scan_count(self) -> int:
        return self._scan_count

    @property
    def idle_data(self) -> Optional[IdleData]:
        return self._idle_data

    @property
    def platform_config(self) -> PlatformConfig:
        return self._platform_config

    def start_scan(self) -> None:
        self.clear()

    def add_scan_point(self, point: ScanPoint) -> None:
        if self._scan_count >= self.MAX_SCAN_POINTS:
            return
        self._scan_points.append(point)
        self._scan_count += 1
        self.scan_data_added.emit(point)

    def add_idle(self, data: IdleData) -> None:
        self.update_idle_data(data)

    def complete_scan(self) -> None:
        self._is_scanning = False
        logger.info(f"Scan completed: {self._scan_count} points")
        self.scan_completed.emit()

    def stop_scan(self) -> None:
        self._is_scanning = False
        logger.info(f"Scan stopped: {self._scan_count} points")

    def update_idle_data(self, data: IdleData) -> None:
        self._idle_data = data
        self.idle_data_updated.emit(data)

    def update_platform_config(self, config: PlatformConfig) -> None:
        self._platform_config = config

    def clear_scan(self) -> None:
        self.clear()

    def clear(self) -> None:
        self._scan_points.clear()
        self._scan_count = 0
        self._is_scanning = False
        self.scan_cleared.emit()

    # ── 热力图网格 (3通道) ──

    def get_heatmap_grid(self, sensor_idx: int) -> tuple:
        """返回 (b_mean, b1, b2, b3, anomalies, sections) 或 None"""
        pts = self._scan_points
        if not pts:
            return None, None, None, None, None

        # 按丝杆位置分组
        screw_set = sorted(set(p.screw_mm for p in pts))
        angle_set = sorted(set(p.angle for p in pts))
        if not screw_set or not angle_set:
            return None, None, None, None, None

        na = len(angle_set)
        ns = len(screw_set)
        grid_b1 = np.full((na, ns), np.nan)
        grid_b2 = np.full((na, ns), np.nan)
        grid_b3 = np.full((na, ns), np.nan)

        a_to_idx = {a: i for i, a in enumerate(angle_set)}
        s_to_idx = {s: i for i, s in enumerate(screw_set)}

        for p in pts:
            ai = a_to_idx.get(p.angle)
            si = s_to_idx.get(p.screw_mm)
            if ai is not None and si is not None:
                grid_b1[ai, si] = p.b1
                grid_b2[ai, si] = p.b2
                grid_b3[ai, si] = p.b3

        b1, b2, b3 = grid_b1, grid_b2, grid_b3
        if sensor_idx == 1:
            b_mean = grid_b1
        elif sensor_idx == 2:
            b_mean = grid_b2
        else:
            b_mean = grid_b3

        return (
            np.array(b_mean),
            np.array(angle_set),
            np.array(screw_set),
            None,
            None,
        )

    def compute_stats(self, sensor_idx: int) -> dict:
        """计算指定传感器的统计指标"""
        pts = self._scan_points
        if not pts:
            return {"count": 0, "min": 0, "max": 0, "mean": 0, "std": 0, "p2p": 0}
        vals = np.array([getattr(p, f'b{sensor_idx}') for p in pts])
        vals = vals[~np.isnan(vals)]
        if len(vals) == 0:
            return {"count": 0, "min": 0, "max": 0, "mean": 0, "std": 0, "p2p": 0}
        return {
            "count": len(vals),
            "min": float(np.min(vals)),
            "max": float(np.max(vals)),
            "mean": float(np.mean(vals)),
            "std": float(np.std(vals)),
            "p2p": float(np.max(vals) - np.min(vals)),
        }

    def get_scan_numpy(self) -> np.ndarray:
        """导出为 numpy 数组 (n,5) — angle, b1, b2, b3, screw_mm"""
        if not self._scan_points:
            return np.array([])
        return np.array([
            [p.angle, p.b1, p.b2, p.b3, p.screw_mm]
            for p in self._scan_points
        ])
