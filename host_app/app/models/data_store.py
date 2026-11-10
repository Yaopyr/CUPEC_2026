"""扫描数据仓库 — 增量网格/统计缓存、2D 基线校正与按轮导出取值。"""

from typing import Optional
import math
import numpy as np

from PyQt6.QtCore import QObject, pyqtSignal

from app.utils.protocol import ScanPoint, IdleData, PlatformConfig, MAX_SCAN_POINTS as _MAX_SCAN_POINTS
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

    MAX_SCAN_POINTS = _MAX_SCAN_POINTS

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._scan_points: list[ScanPoint] = []
        self._idle_data: Optional[IdleData] = None
        self._is_scanning: bool = False
        self._truncated: bool = False
        self._platform_config = PlatformConfig()
        self._scan_count: int = 0
        self._baseline_corrector = BaselineCorrector(order=3)
        self._baseline_enabled: bool = False
        self._baseline_quality: dict[str, Optional[dict]] = {}  # 按字段存(B/BX 各自拟合)
        # 校正结果缓存:按字段存 {field: (version, (x,y,corrected))},数据/参数不变时复用
        self._data_version: int = 0
        self._corrected_cache: dict[str, tuple[int, tuple]] = {}
        # 扫描中的增量网格/统计缓存：每个点到来时 O(1) 累加，刷新时只做一次
        # O(网格) 的除法。历史实现（已移除）曾每 800ms 对全部点重做
        # unique+bincount，20 万点时单次约 50ms，扫描中会周期性卡顿。
        self._reset_live_cache()

    @property
    def is_scanning(self) -> bool:
        return self._is_scanning

    @property
    def truncated(self) -> bool:
        """本轮扫描是否因超过 MAX_SCAN_POINTS 被截断。"""
        return self._truncated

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
        self._reset_live_cache()
        self._scan_count = 0
        self._is_scanning = True
        self._truncated = False
        self._data_version += 1
        self._baseline_quality.clear()  # 清除上次拟合残留的 R² 标注(两字段)
        self.scan_cleared.emit()
        logger.info("Scan started, data buffer cleared")

    def add_scan_point(self, point: ScanPoint) -> None:
        if len(self._scan_points) >= self.MAX_SCAN_POINTS:
            # 只告警一次：早期实现每个丢弃点都同步写日志，长扫描会把 GUI 线程拖死
            if not self._truncated:
                self._truncated = True
                logger.warning(
                    f"Reached max scan points ({self.MAX_SCAN_POINTS}); "
                    "后续数据将被丢弃（请降低分辨率或缩小扫描区域）")
            return
        self._scan_points.append(point)
        self._accumulate_point(point)
        self._scan_count += 1
        self._data_version += 1
        self.scan_data_added.emit(point)
        if self._scan_count % 500 == 0:
            logger.debug(f"Scan progress: {self._scan_count} points")

    # ── 扫描中的增量缓存 ──

    def _reset_live_cache(self) -> None:
        self._live_point_count: int = 0
        self._grid_xs = np.empty(0, dtype=np.float64)
        self._grid_ys = np.empty(0, dtype=np.float64)
        # 每个网格单元分别累计 B/BX 的有限值之和与个数（两通道 NaN 位置可能不同）
        self._grid_sum_b = np.zeros((0, 0), dtype=np.float64)
        self._grid_sum_bx = np.zeros((0, 0), dtype=np.float64)
        self._grid_cnt_b = np.zeros((0, 0), dtype=np.int64)
        self._grid_cnt_bx = np.zeros((0, 0), dtype=np.int64)
        # 只保存有限值，统计时不再逐点做 getattr（Python 循环在 20 万点时约 25ms）
        self._vals_b: list[float] = []
        self._vals_bx: list[float] = []
        self._grid_cache_version = -1
        self._grid_cache: Optional[tuple] = None

    def _accumulate_point(self, point: ScanPoint) -> None:
        """把一个点并入增量网格（同一坐标取均值，与 _build_heatmap_pair 一致）。"""
        self._live_point_count += 1
        b, bx = point.b, point.bx
        if math.isfinite(b):
            self._vals_b.append(float(b))
        if math.isfinite(bx):
            self._vals_bx.append(float(bx))
        x, y = point.x, point.y
        if not (math.isfinite(x) and math.isfinite(y)):
            return  # 与整体重建一致：坐标无效的点不进入网格
        col = self._axis_index(1, float(x))
        row = self._axis_index(0, float(y))
        if math.isfinite(b):
            self._grid_sum_b[row, col] += b
            self._grid_cnt_b[row, col] += 1
        if math.isfinite(bx):
            self._grid_sum_bx[row, col] += bx
            self._grid_cnt_bx[row, col] += 1

    def _axis_index(self, axis: int, value: float) -> int:
        """返回坐标在网格轴上的下标；新坐标则插入行/列（正常扫描只在首行出现）。"""
        if axis == 1:
            coords = self._grid_xs
            idx = int(np.searchsorted(coords, value))
            if idx < coords.size and coords[idx] == value:
                return idx
            self._grid_xs = np.insert(coords, idx, value)
            self._grid_sum_b = np.insert(self._grid_sum_b, idx, 0.0, axis=1)
            self._grid_sum_bx = np.insert(self._grid_sum_bx, idx, 0.0, axis=1)
            self._grid_cnt_b = np.insert(self._grid_cnt_b, idx, 0, axis=1)
            self._grid_cnt_bx = np.insert(self._grid_cnt_bx, idx, 0, axis=1)
        else:
            coords = self._grid_ys
            idx = int(np.searchsorted(coords, value))
            if idx < coords.size and coords[idx] == value:
                return idx
            self._grid_ys = np.insert(coords, idx, value)
            self._grid_sum_b = np.insert(self._grid_sum_b, idx, 0.0, axis=0)
            self._grid_sum_bx = np.insert(self._grid_sum_bx, idx, 0.0, axis=0)
            self._grid_cnt_b = np.insert(self._grid_cnt_b, idx, 0, axis=0)
            self._grid_cnt_bx = np.insert(self._grid_cnt_bx, idx, 0, axis=0)
        return idx

    def _rebuild_live_cache(self) -> None:
        """兜底：缓存与 _scan_points 不一致时（外部直接改动列表）整体重建。"""
        points = self._scan_points
        self._reset_live_cache()
        for p in points:
            self._accumulate_point(p)

    def _materialize_grids(self) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        empty = (np.array([]), np.array([]), np.array([]), np.array([]))
        if self._grid_xs.size == 0 or self._grid_ys.size == 0:
            return empty

        def _mean(sums: np.ndarray, counts: np.ndarray) -> np.ndarray:
            grid = np.full(counts.shape, np.nan, dtype=np.float64)
            nz = counts > 0
            grid[nz] = sums[nz] / counts[nz]
            return grid

        return (self._grid_xs, self._grid_ys,
                _mean(self._grid_sum_b, self._grid_cnt_b),
                _mean(self._grid_sum_bx, self._grid_cnt_bx))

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
        x, y, grid_b, grid_bx = self.get_heatmap_data_pair()
        return x, y, (grid_b if field == FIELD_B else grid_bx)

    def get_heatmap_data_pair(
        self,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """返回 BZ/BX 两张网格。

        扫描中数据由 add_scan_point 增量累加；这里只把累加结果换算成均值网格
        （O(网格) 而非 O(点数)），并按 _data_version 缓存，热力图/统计/分析页
        同一拍重复取数不再重复计算。
        """
        if not self._scan_points:
            return np.array([]), np.array([]), np.array([]), np.array([])
        # 外部若绕过 add_scan_point 改了列表（测试/导入），回退到整体重建
        if self._live_point_count != len(self._scan_points):
            self._rebuild_live_cache()
        if self._grid_cache is None or self._grid_cache_version != self._data_version:
            self._grid_cache = self._materialize_grids()
            self._grid_cache_version = self._data_version
        return self._grid_cache

    @staticmethod
    def _build_heatmap_pair(
        points: list[ScanPoint],
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        empty = (np.array([]), np.array([]), np.array([]), np.array([]))
        if not points:
            return empty

        n = len(points)
        xs = np.fromiter((p.x for p in points), dtype=np.float64, count=n)
        ys = np.fromiter((p.y for p in points), dtype=np.float64, count=n)
        bs = np.fromiter((p.b for p in points), dtype=np.float64, count=n)
        bxs = np.fromiter((p.bx for p in points), dtype=np.float64, count=n)

        finite_xy = np.isfinite(xs) & np.isfinite(ys)
        if not finite_xy.any():
            return empty
        x_unique, x_idx = np.unique(xs[finite_xy], return_inverse=True)
        y_unique, y_idx = np.unique(ys[finite_xy], return_inverse=True)
        nx, ny = x_unique.size, y_unique.size
        if nx == 0 or ny == 0:
            return empty

        # 同一 (x,y) 多点的均值：bincount 求和/计数，O(n)，无 Python 循环
        flat = y_idx.astype(np.int64) * nx + x_idx.astype(np.int64)
        n_cells = nx * ny

        def _grid(values: np.ndarray) -> np.ndarray:
            v = values[finite_xy]
            ok = np.isfinite(v)
            sums = np.bincount(flat[ok], weights=v[ok], minlength=n_cells)
            counts = np.bincount(flat[ok], minlength=n_cells)
            grid = np.full(n_cells, np.nan)
            nz = counts > 0
            grid[nz] = sums[nz] / counts[nz]
            return grid.reshape(ny, nx)

        return x_unique, y_unique, _grid(bs), _grid(bxs)

    @staticmethod
    def _build_heatmap_data(
        points: list[ScanPoint], field: str
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        x, y, grid_b, grid_bx = DataStore._build_heatmap_pair(points)
        return x, y, (grid_b if field == FIELD_B else grid_bx)

    def get_statistics(self, field: str = FIELD_B) -> dict:
        empty = {
            "count": 0, "min": None, "max": None, "mean": None,
            "std": None, "p2p": None, "median": None,
            "r_squared": None, "rms_residual": None,
            "downweighted": None, "fit_iterations": None,
        }
        if not self._scan_points:
            return empty
        if self._live_point_count != len(self._scan_points):
            self._rebuild_live_cache()
        if field == FIELD_B:
            values = self._vals_b
        elif field == FIELD_BX:
            values = self._vals_bx
        else:
            values = [v for v in (getattr(p, field) for p in self._scan_points)
                      if math.isfinite(v)]
        # 扫描中每 1s 取一次统计：逐点 getattr 的 Python 循环在 20 万点时约 25ms，
        # 改成对已过滤的浮点列表做 C 层 fromiter。
        if not values:
            # 该通道整列无效(BX 未接/旧固件):返回 None 而非触发全 nan 警告
            return empty
        finite = np.fromiter(values, dtype=np.float64, count=len(values))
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
        self._reset_live_cache()
        self._scan_count = 0
        self._is_scanning = False
        self._truncated = False
        self._data_version += 1
        self.scan_cleared.emit()
