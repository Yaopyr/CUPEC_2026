from typing import Optional
import numpy as np

from PyQt6.QtCore import QObject, pyqtSignal

from app.utils.protocol import ScanPoint, IdleData, PlatformConfig
from app.utils.logger import logger
from app.models.baseline import BaselineCorrector


# 场字段名(ScanPoint 属性):主传感器 BZ 沿用 "b",新传感器 BX 用 "bx"。
# 全部取值方法用 field 参数化,默认 "b" 保证旧调用方零改动
FIELD_B = "b"
FIELD_BX = "bx"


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
        self._baseline_quality: dict[str, Optional[dict]] = {}  # 按字段存(B/BX 各自拟合)
        # 校正结果缓存:按字段存 {field: (version, (x,y,corrected))},数据/参数不变时复用
        self._data_version: int = 0
        self._corrected_cache: dict[str, tuple[int, tuple]] = {}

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
        """主字段(B)的拟合质量(保留旧属性供 ai_manager 等零改动使用)。"""
        return self._baseline_quality.get(FIELD_B)

    def baseline_quality_for(self, field: str) -> Optional[dict]:
        return self._baseline_quality.get(field)

    def start_scan(self) -> None:
        self._scan_points.clear()
        self._scan_count = 0
        self._is_scanning = True
        self._data_version += 1
        self._baseline_quality.clear()  # 清除上次拟合残留的 R² 标注(两字段)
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

    def get_heatmap_data(self, field: str = FIELD_B) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        return self._build_heatmap_data(self._scan_points, field)

    @staticmethod
    def _build_heatmap_data(
        points: list[ScanPoint], field: str
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        if not points:
            return np.array([]), np.array([]), np.array([])

        xs = np.array([p.x for p in points])
        ys = np.array([p.y for p in points])
        vs = np.array([getattr(p, field) for p in points])

        x_unique = np.unique(xs)
        y_unique = np.unique(ys)
        nx, ny = len(x_unique), len(y_unique)

        # 使用累加器+计数器处理重复坐标（同一网格单元多个扫描点取均值）
        grid_sum = np.zeros((ny, nx))
        grid_count = np.zeros((ny, nx), dtype=np.int32)
        x_to_idx = {x: i for i, x in enumerate(x_unique)}
        y_to_idx = {y: i for i, y in enumerate(y_unique)}

        for x, y, v in zip(xs, ys, vs):
            col = x_to_idx.get(x)
            row = y_to_idx.get(y)
            if col is not None and row is not None:
                if not np.isnan(v):
                    grid_sum[row, col] += v
                    grid_count[row, col] += 1

        grid = np.full((ny, nx), np.nan)
        mask = grid_count > 0
        grid[mask] = grid_sum[mask] / grid_count[mask]

        return x_unique, y_unique, grid

    def get_statistics(self, field: str = FIELD_B) -> dict:
        empty = {
            "count": 0, "min": None, "max": None, "mean": None,
            "std": None, "p2p": None, "median": None,
            "r_squared": None, "rms_residual": None,
            "downweighted": None, "fit_iterations": None,
        }
        if not self._scan_points:
            return empty
        vs = np.array([getattr(p, field) for p in self._scan_points])
        finite = vs[~np.isnan(vs)]
        if finite.size == 0:
            # 该通道整列无效(BX 未接/旧固件):返回 None 而非触发全 nan 警告
            return empty
        return {
            "count": int(finite.size),
            "min": float(np.nanmin(finite)),
            "max": float(np.nanmax(finite)),
            "mean": float(np.nanmean(finite)),
            "std": float(np.nanstd(finite)),
            "p2p": float(np.nanmax(finite) - np.nanmin(finite)),
            "median": float(np.nanmedian(finite)),
            "r_squared": None,
            "rms_residual": None,
            "downweighted": None,
            "fit_iterations": None,
        }

    def get_corrected_heatmap_data(self, field: str = FIELD_B) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """获取 2D 多项式曲面基线校正后的热力图数据（按字段独立拟合）。

        对整幅网格拟合 poly(X,Y) 曲面，一次消除 X、Y 两个方向的基准漂移。
        默认为 Tukey Biweight 鲁棒迭代加权模式，防止伤信号拉偏基线。

        Parameters
        ----------
        field : 场字段名("b" 主 / "bx" 新)，两字段各自独立拟合与缓存。

        Returns
        -------
        (x, y, grid_corrected) : 坐标和校正后的网格。
        """
        x, y, grid = self.get_heatmap_data(field)
        if grid.size == 0:
            self._baseline_quality.pop(field, None)
            return x, y, grid
        # 数据与拟合参数未变时直接复用缓存(按字段),同一次刷新内多处调用只拟合一次
        cached = self._corrected_cache.get(field)
        if cached is not None and cached[0] == self._data_version:
            return cached[1]
        corrected, _baseline, metrics = self._baseline_corrector.correct_grid_2d_with_metrics(x, y, grid)
        self._baseline_quality[field] = metrics
        result = (x, y, corrected)
        self._corrected_cache[field] = (self._data_version, result)
        return result

    def get_corrected_statistics(self, field: str = FIELD_B) -> dict:
        """获取校正后数据的统计指标（按字段）。"""
        _, _, grid = self.get_corrected_heatmap_data(field)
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
        quality = self._baseline_quality.get(field)
        if quality:
            stats.update({
                "r_squared": quality["r_squared"],
                "rms_residual": quality["rms_residual"],
                "downweighted": quality["downweighted_ratio"],
                "fit_iterations": quality["actual_iterations"],
            })
        else:
            stats.update({
                "r_squared": None, "rms_residual": None,
                "downweighted": None, "fit_iterations": None,
            })
        return stats

    def get_corrected_point_values(self, field: str = FIELD_B) -> list[float]:
        """获取每个扫描点经 2D 基线校正后的场值（按字段）。

        将原始点映射到校正后网格的对应单元，始终运行校正，
        不受 UI 中 baseline_enabled 开关影响。
        """
        if not self._scan_points:
            return []

        x, y, grid_raw = self.get_heatmap_data(field)
        if grid_raw.size == 0:
            return [getattr(p, field) for p in self._scan_points]

        # 复用校正缓存(数据未变时不再重复拟合)
        corrected = self.get_corrected_heatmap_data(field)[2]
        metrics = self._baseline_quality.get(field) or {}
        self._log_correction(field, grid_raw, corrected, metrics)
        return self._map_corrected_to_points(
            self._scan_points, x, y, corrected, field)

    def get_corrected_point_values_for(
        self, points: list[ScanPoint], field: str = FIELD_B
    ) -> list[float]:
        """对任意一组扫描点计算基线校正值（多次扫描按轮导出用）。

        与 get_corrected_point_values 的区别：不读写当前扫描的校正缓存/质量指标，
        始终按传入的这一组点独立拟合并映射。
        """
        if not points:
            return []

        x, y, grid_raw = self._build_heatmap_data(points, field)
        if grid_raw.size == 0:
            return [getattr(p, field) for p in points]

        corrected, _baseline, metrics = (
            self._baseline_corrector.correct_grid_2d_with_metrics(x, y, grid_raw)
        )
        self._log_correction(field, grid_raw, corrected, metrics)
        return self._map_corrected_to_points(points, x, y, corrected, field)

    @staticmethod
    def _log_correction(
        field: str, grid_raw: np.ndarray, corrected: np.ndarray, metrics: dict
    ) -> None:
        # 诊断：对比原始值与校正值
        raw_vals = grid_raw[~np.isnan(grid_raw)]
        corr_vals = corrected[~np.isnan(grid_raw)]
        if len(raw_vals) > 0 and len(corr_vals) > 0:
            max_diff = float(np.nanmax(np.abs(raw_vals - corr_vals)))
            logger.info(
                f"CSV基线校正[{field}]: metrics={ {k: v for k, v in metrics.items() if k != 'n_valid'} }, "
                f"raw=[{float(np.nanmin(raw_vals)):.4f}, {float(np.nanmax(raw_vals)):.4f}], "
                f"corr=[{float(np.nanmin(corr_vals)):.4f}, {float(np.nanmax(corr_vals)):.4f}], "
                f"max_diff={max_diff:.4f}"
            )

    @staticmethod
    def _map_corrected_to_points(
        points: list[ScanPoint],
        x: np.ndarray,
        y: np.ndarray,
        corrected: np.ndarray,
        field: str,
    ) -> list[float]:
        x_to_idx = {float(xv): i for i, xv in enumerate(x)}
        y_to_idx = {float(yv): i for i, yv in enumerate(y)}

        result: list[float] = []
        miss_count = 0
        for p in points:
            raw = getattr(p, field)
            col = x_to_idx.get(float(p.x))
            row = y_to_idx.get(float(p.y))
            if col is not None and row is not None:
                val = corrected[row, col]
                result.append(float(val) if not np.isnan(val) else raw)
            else:
                miss_count += 1
                result.append(raw)

        if miss_count > 0:
            logger.warning(
                f"CSV导出[{field}]: {miss_count}/{len(points)} "
                f"个点无法映射到校正网格"
            )

        return result

    def clear(self) -> None:
        self._scan_points.clear()
        self._scan_count = 0
        self._is_scanning = False
        self._data_version += 1
        self.scan_cleared.emit()
