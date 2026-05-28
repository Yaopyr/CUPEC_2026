from collections import deque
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
        self._scan_points.clear()
        self._scan_count = 0
        self._is_scanning = True
        self.scan_cleared.emit()
        logger.info("Scan started, data buffer cleared")

    def add_scan_point(self, point: ScanPoint) -> None:
        self._scan_points.append(point)
        self._scan_count += 1
        self.scan_data_added.emit(point)
        if self._scan_count % 50 == 0:
            logger.debug(f"Scan progress: {self._scan_count} points")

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

    def get_heatmap_data(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        points = self._scan_points
        if not points:
            return np.array([]), np.array([]), np.array([])

        xs = np.array([p.x for p in points])
        ys = np.array([p.y for p in points])
        bs = np.array([p.b for p in points])

        x_unique = np.unique(xs)
        y_unique = np.unique(ys)
        nx, ny = len(x_unique), len(y_unique)

        grid = np.full((ny, nx), np.nan)
        x_to_idx = {x: i for i, x in enumerate(x_unique)}
        y_to_idx = {y: i for i, y in enumerate(y_unique)}

        for x, y, b in zip(xs, ys, bs):
            col = x_to_idx.get(x)
            row = y_to_idx.get(y)
            if col is not None and row is not None:
                grid[row, col] = b

        return x_unique, y_unique, grid

    def get_statistics(self) -> dict:
        if not self._scan_points:
            return {
                "count": 0, "min": 0, "max": 0, "mean": 0,
                "std": 0, "p2p": 0, "median": 0,
            }
        bs = np.array([p.b for p in self._scan_points])
        return {
            "count": len(bs),
            "min": float(np.nanmin(bs)),
            "max": float(np.nanmax(bs)),
            "mean": float(np.nanmean(bs)),
            "std": float(np.nanstd(bs)),
            "p2p": float(np.nanmax(bs) - np.nanmin(bs)),
            "median": float(np.nanmedian(bs)),
        }

    def clear(self) -> None:
        self._scan_points.clear()
        self._scan_count = 0
        self._is_scanning = False
        self.scan_cleared.emit()
