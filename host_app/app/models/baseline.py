"""多项式基线校正 — 消除金属块残余磁性导致的基准值漂移。

使用最小二乘法对每一行（固定 Y）的磁场数据拟合低阶多项式曲线，
该曲线代表残余磁性产生的缓慢变化的"基准差"，
从原始数据中减去后，局部伤信号得以凸显。
"""

import numpy as np
from app.utils.logger import logger


class BaselineCorrector:
    """逐行多项式基线校正器。

    对每一行数据 (相同 Y 坐标)，用最小二乘法拟合 B ~ poly(X)，
    然后将原始值减去拟合值，得到残差即为校正后的信号。

    Parameters
    ----------
    order : int
        多项式阶数，默认 3（三阶：a₀ + a₁X + a₂X² + a₃X³）。
    """

    MIN_POINTS_PER_ROW: int = 5  # 每行最少需要的数据点数

    def __init__(self, order: int = 3) -> None:
        if order < 1 or order > 8:
            raise ValueError(f"多项式阶数应在 1~8 之间，收到: {order}")
        self._order = order

    @property
    def order(self) -> int:
        return self._order

    @order.setter
    def order(self, value: int) -> None:
        if value < 1 or value > 8:
            raise ValueError(f"多项式阶数应在 1~8 之间，收到: {value}")
        self._order = value

    def correct_grid(
        self, x: np.ndarray, y: np.ndarray, grid: np.ndarray
    ) -> np.ndarray:
        """对整个二维网格逐行执行多项式基线校正。

        Parameters
        ----------
        x : np.ndarray, shape (nx,)
            X 坐标数组。
        y : np.ndarray, shape (ny,)
            Y 坐标数组。
        grid : np.ndarray, shape (ny, nx)
            原始磁场值网格，NaN 表示无数据点。

        Returns
        -------
        corrected : np.ndarray, shape (ny, nx)
            校正后的网格，与输入 grid 形状相同。
            校正失败的行的值保持为原始值。
        """
        if grid.size == 0 or x.size == 0 or y.size == 0:
            return grid.copy()

        ny, nx = grid.shape
        if len(x) != nx or len(y) != ny:
            raise ValueError(
                f"坐标与网格形状不匹配: x={x.shape}, y={y.shape}, grid={grid.shape}"
            )

        corrected = grid.copy()
        skipped_rows = 0

        for row_idx in range(ny):
            row_data = grid[row_idx, :]
            valid_mask = ~np.isnan(row_data)

            if np.sum(valid_mask) < max(self._order + 2, self.MIN_POINTS_PER_ROW):
                skipped_rows += 1
                continue

            x_valid = x[valid_mask]
            b_valid = row_data[valid_mask]

            try:
                # 对坐标做中心化，提高数值稳定性
                x_center = np.mean(x_valid)
                x_scaled = x_valid - x_center

                coeffs = np.polyfit(x_scaled, b_valid, self._order)
                baseline = np.polyval(coeffs, x_scaled)
                corrected[row_idx, valid_mask] = b_valid - baseline
            except (np.linalg.LinAlgError, ValueError, RuntimeError):
                skipped_rows += 1
                continue

        if skipped_rows > 0:
            logger.debug(
                f"基线校正: {skipped_rows}/{ny} 行因数据不足或拟合失败而跳过 "
                f"(order={self._order})"
            )

        return corrected

    def correct_row(
        self, x: np.ndarray, b: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """对单行数据执行多项式基线校正。

        Parameters
        ----------
        x : np.ndarray
            X 坐标数组。
        b : np.ndarray
            原始磁场值数组。

        Returns
        -------
        (corrected, baseline) : tuple[np.ndarray, np.ndarray]
            corrected: 校正后的磁场值。
            baseline: 拟合的多项式基线曲线。
            若点数不足或拟合失败，返回 (b, zeros)。
        """
        valid = ~np.isnan(b)
        n_valid = np.sum(valid)

        if n_valid < max(self._order + 2, self.MIN_POINTS_PER_ROW):
            return b.copy(), np.zeros_like(b)

        x_valid = x[valid]
        b_valid = b[valid]

        try:
            x_center = np.mean(x_valid)
            x_scaled = x_valid - x_center

            coeffs = np.polyfit(x_scaled, b_valid, self._order)

            x_all_scaled = x - x_center
            baseline = np.polyval(coeffs, x_all_scaled)
            corrected = b - baseline
            return corrected, baseline
        except (np.linalg.LinAlgError, ValueError, RuntimeError):
            return b.copy(), np.zeros_like(b)
