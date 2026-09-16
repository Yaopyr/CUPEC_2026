from typing import Optional
import numpy as np

from PyQt6.QtCore import QObject, pyqtSignal

from app.utils.protocol import ScanPoint, IdleData, PlatformConfig
from app.utils.logger import logger
from app.models.baseline import BaselineCorrector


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
        self._baseline_corrector = BaselineCorrector(order=3)
        self._baseline_enabled: bool = False
        self._baseline_quality: Optional[dict] = None
        # 校正结果缓存:数据/参数不变时复用,避免每轮刷新重复做多次完整拟合
        self._data_version: int = 0
        self._corrected_cache: Optional[tuple[np.ndarray, np.ndarray, np.ndarray]] = None
        self._corrected_cache_version: int = -1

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

    @property
    def baseline_enabled(self) -> bool:
        return self._baseline_enabled

    @baseline_enabled.setter
    def baseline_enabled(self, value: bool) -> None:
        self._baseline_enabled = value

    @property
    def baseline_order(self) -> int:
        return self._baseline_corrector.order

    @baseline_order.setter
    def baseline_order(self, value: int) -> None:
        self._baseline_corrector.order = value
        self._data_version += 1

    @property
    def baseline_robust(self) -> bool:
        return self._baseline_corrector.robust

    @baseline_robust.setter
    def baseline_robust(self, value: bool) -> None:
        self._baseline_corrector.robust = value
        self._data_version += 1

    @property
    def baseline_quality(self) -> Optional[dict]:
        return self._baseline_quality

    def start_scan(self) -> None:
        self._scan_points.clear()
        self._scan_count = 0
        self._is_scanning = True
        self._data_version += 1
        self._baseline_quality = None  # 清除上次拟合残留的 R² 标注
        self.scan_cleared.emit()
        logger.info("Scan started, data buffer cleared")

    def add_scan_point(self, point: ScanPoint) -> None:
        if len(self._scan_points) >= self.MAX_SCAN_POINTS:
            logger.warning(f"Reached max scan points ({self.MAX_SCAN_POINTS}), dropping point")
            return
        self._scan_points.append(point)
        self._scan_count += 1
        self._data_version += 1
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

        # 使用累加器+计数器处理重复坐标（同一网格单元多个扫描点取均值）
        grid_sum = np.zeros((ny, nx))
        grid_count = np.zeros((ny, nx), dtype=np.int32)
        x_to_idx = {x: i for i, x in enumerate(x_unique)}
        y_to_idx = {y: i for i, y in enumerate(y_unique)}

        for x, y, b in zip(xs, ys, bs):
            col = x_to_idx.get(x)
            row = y_to_idx.get(y)
            if col is not None and row is not None:
                if not np.isnan(b):
                    grid_sum[row, col] += b
                    grid_count[row, col] += 1

        grid = np.full((ny, nx), np.nan)
        mask = grid_count > 0
        grid[mask] = grid_sum[mask] / grid_count[mask]

        return x_unique, y_unique, grid

    def get_statistics(self) -> dict:
        if not self._scan_points:
            return {
                "count": 0, "min": None, "max": None, "mean": None,
                "std": None, "p2p": None, "median": None,
                "r_squared": None, "rms_residual": None,
                "downweighted": None, "fit_iterations": None,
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
            "r_squared": None,
            "rms_residual": None,
            "downweighted": None,
            "fit_iterations": None,
        }

    def get_corrected_heatmap_data(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """获取 2D 多项式曲面基线校正后的热力图数据。

        对整幅网格拟合 poly(X,Y) 曲面，一次消除 X、Y 两个方向的基准漂移。
        默认为 Tukey Biweight 鲁棒迭代加权模式，防止伤信号拉偏基线。

        Returns
        -------
        (x, y, grid_corrected) : 坐标和校正后的网格。
        """
        x, y, grid = self.get_heatmap_data()
        if grid.size == 0:
            self._baseline_quality = None
            return x, y, grid
        # 数据与拟合参数未变时直接复用缓存,同一次刷新内多处调用只拟合一次
        if (
            self._corrected_cache is not None
            and self._corrected_cache_version == self._data_version
        ):
            return self._corrected_cache
        corrected, _baseline, metrics = self._baseline_corrector.correct_grid_2d_with_metrics(x, y, grid)
        self._baseline_quality = metrics
        self._corrected_cache = (x, y, corrected)
        self._corrected_cache_version = self._data_version
        return self._corrected_cache

    def get_corrected_statistics(self) -> dict:
        """获取校正后数据的统计指标。"""
        _, _, grid = self.get_corrected_heatmap_data()
        if grid.size == 0:
            return {
                "count": 0, "min": 0, "max": 0, "mean": 0,
                "std": 0, "p2p": 0, "median": 0,
            }
        valid = grid[~np.isnan(grid)]
        if valid.size == 0:
            return {
                "count": 0, "min": 0, "max": 0, "mean": 0,
                "std": 0, "p2p": 0, "median": 0,
            }
        stats = {
            "count": len(valid),
            "min": float(np.nanmin(valid)),
            "max": float(np.nanmax(valid)),
            "mean": float(np.nanmean(valid)),
            "std": float(np.nanstd(valid)),
            "p2p": float(np.nanmax(valid) - np.nanmin(valid)),
            "median": float(np.nanmedian(valid)),
        }
        if self._baseline_quality:
            stats.update({
                "r_squared": self._baseline_quality["r_squared"],
                "rms_residual": self._baseline_quality["rms_residual"],
                "downweighted": self._baseline_quality["downweighted_ratio"],
                "fit_iterations": self._baseline_quality["actual_iterations"],
            })
        else:
            stats.update({
                "r_squared": None, "rms_residual": None,
                "downweighted": None, "fit_iterations": None,
            })
        return stats

    def get_corrected_point_values(self) -> list[float]:
        """获取每个扫描点经 2D 基线校正后的 B 值。

        将原始点映射到校正后网格的对应单元，始终运行校正，
        不受 UI 中 baseline_enabled 开关影响。
        """
        if not self._scan_points:
            return []

        x, y, grid_raw = self.get_heatmap_data()
        if grid_raw.size == 0:
            return [p.b for p in self._scan_points]

        # 复用校正缓存(数据未变时不再重复拟合)
        corrected = self.get_corrected_heatmap_data()[2]
        metrics = self._baseline_quality or {}

        # 诊断：对比原始值与校正值
        raw_vals = grid_raw[~np.isnan(grid_raw)]
        corr_vals = corrected[~np.isnan(grid_raw)]
        if len(raw_vals) > 0 and len(corr_vals) > 0:
            max_diff = float(np.nanmax(np.abs(raw_vals - corr_vals)))
            logger.info(
                f"CSV基线校正: metrics={ {k: v for k, v in metrics.items() if k != 'n_valid'} }, "
                f"raw=[{float(np.nanmin(raw_vals)):.4f}, {float(np.nanmax(raw_vals)):.4f}], "
                f"corr=[{float(np.nanmin(corr_vals)):.4f}, {float(np.nanmax(corr_vals)):.4f}], "
                f"max_diff={max_diff:.4f}"
            )

        x_to_idx = {float(xv): i for i, xv in enumerate(x)}
        y_to_idx = {float(yv): i for i, yv in enumerate(y)}

        result: list[float] = []
        miss_count = 0
        for p in self._scan_points:
            col = x_to_idx.get(float(p.x))
            row = y_to_idx.get(float(p.y))
            if col is not None and row is not None:
                val = corrected[row, col]
                result.append(float(val) if not np.isnan(val) else p.b)
            else:
                miss_count += 1
                result.append(p.b)

        if miss_count > 0:
            logger.warning(
                f"CSV导出: {miss_count}/{len(self._scan_points)} "
                f"个点无法映射到校正网格"
            )

        return result

    def clear(self) -> None:
        self._scan_points.clear()
        self._scan_count = 0
        self._is_scanning = False
        self._data_version += 1
        self.scan_cleared.emit()
