"""多项式基线校正 — 消除金属块残余磁性导致的基准值漂移。

支持两种校正模式：
1. 逐行 1D 多项式拟合 (correct_grid / correct_row) — 仅消除 X 方向漂移
2. 2D 多项式曲面拟合 (correct_grid_2d) — 同时消除 X、Y 两个方向的漂移

2D 模式支持鲁棒迭代加权，防止大缺陷信号拉偏基线估计。
"""

import numpy as np
from app.utils.logger import logger


class BaselineCorrector:
    """2D 多项式曲面基线校正器。

    使用最小二乘法对整幅磁场热力图拟合低阶多项式曲面，
    同时消除 X 和 Y 两个方向的基准漂移。
    支持鲁棒迭代加权，降低伤信号对基线估计的污染。

    Parameters
    ----------
    order : int
        多项式阶数，默认 3。2D 模式下项数为 (order+1)*(order+2)/2:
        order=1 → 3项, order=2 → 6项, order=3 → 10项, order=4 → 15项。
    robust : bool
        是否开启鲁棒迭代加权（默认 True）。
    robust_iterations : int
        鲁棒拟合的最大迭代次数，默认 3。
    robust_threshold : float
        残差阈值倍数（sigma 的倍数），默认 2.0。
        超过此阈值的点被视为"疑似缺陷"，权重降至 0.01。
    """

    # 2D 模式下最少需要的有效点数 = 多项式项数 × 2
    _MIN_POINTS_FACTOR_2D: int = 2
    # 1D 逐行模式下每行最少需要的有效点数
    MIN_POINTS_PER_ROW: int = 5

    def __init__(
        self,
        order: int = 3,
        robust: bool = True,
        robust_iterations: int = 3,
        robust_threshold: float = 2.0,
    ) -> None:
        if order < 1 or order > 6:
            raise ValueError(f"多项式阶数应在 1~6 之间，收到: {order}")
        self._order = order
        self._robust = robust
        self._robust_iterations = max(1, min(robust_iterations, 5))
        self._robust_threshold = robust_threshold

    # ------------------------------------------------------------------
    # 属性
    # ------------------------------------------------------------------

    @property
    def order(self) -> int:
        return self._order

    @order.setter
    def order(self, value: int) -> None:
        if value < 1 or value > 6:
            raise ValueError(f"多项式阶数应在 1~6 之间，收到: {value}")
        self._order = value

    @property
    def robust(self) -> bool:
        return self._robust

    @robust.setter
    def robust(self, value: bool) -> None:
        self._robust = value

    @property
    def robust_iterations(self) -> int:
        return self._robust_iterations

    @robust_iterations.setter
    def robust_iterations(self, value: int) -> None:
        self._robust_iterations = max(1, min(value, 5))

    # ------------------------------------------------------------------
    # 2D 多项式曲面校正（推荐 — 同时消除 X、Y 漂移）
    # ------------------------------------------------------------------

    def correct_grid_2d(
        self, x: np.ndarray, y: np.ndarray, grid: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """对整个二维网格执行 2D 多项式曲面基线校正。

        同时拟合 B ~ poly(X, Y)，一次消除 X 和 Y 两个方向的漂移。
        避免逐行校正导致的纵向残余色阶和相邻行条纹噪声。

        Parameters
        ----------
        x : np.ndarray, shape (nx,)
        y : np.ndarray, shape (ny,)
        grid : np.ndarray, shape (ny, nx)
            原始磁场值网格，NaN 表示无数据点。

        Returns
        -------
        (corrected, baseline) : tuple[np.ndarray, np.ndarray]
            corrected: 校正后的网格，shape 同 grid。
            baseline: 拟合的 2D 多项式曲面，shape 同 grid。
        """
        if grid.size == 0 or x.size == 0 or y.size == 0:
            return grid.copy(), np.zeros_like(grid)

        ny, nx = grid.shape
        if len(x) != nx or len(y) != ny:
            raise ValueError(
                f"坐标与网格形状不匹配: x={x.shape}, y={y.shape}, grid={grid.shape}"
            )

        # 展平有效点
        xx, yy = np.meshgrid(x, y)
        xx_flat = xx.ravel()
        yy_flat = yy.ravel()
        bb_flat = grid.ravel()
        valid = ~np.isnan(bb_flat)

        n_valid = np.sum(valid)
        n_terms = (self._order + 1) * (self._order + 2) // 2
        min_points = n_terms * self._MIN_POINTS_FACTOR_2D

        if n_valid < min_points:
            logger.debug(
                f"2D 基线校正跳过: 有效点 {n_valid} < {min_points} "
                f"(order={self._order}, n_terms={n_terms})"
            )
            return grid.copy(), np.zeros_like(grid)

        xv = xx_flat[valid]
        yv = yy_flat[valid]
        bv = bb_flat[valid]

        try:
            x_center = np.mean(xv)
            y_center = np.mean(yv)
            xs = xv - x_center
            ys = yv - y_center

            # 构造 2D Vandermonde 矩阵 (n_valid × n_terms)
            V = self._build_vander2d(xs, ys, self._order)

            if self._robust:
                coeffs = self._robust_fit(V, bv)
            else:
                coeffs, _, _, _ = np.linalg.lstsq(V, bv, rcond=None)

            # 在全部点（含 NaN 位置）上评估基线曲面
            xs_all = xx_flat - x_center
            ys_all = yy_flat - y_center
            V_all = self._build_vander2d(xs_all, ys_all, self._order)
            baseline_flat = V_all @ coeffs

            baseline = baseline_flat.reshape(ny, nx)
            corrected = grid - baseline

            return corrected, baseline

        except (np.linalg.LinAlgError, ValueError, RuntimeError) as e:
            logger.warning(f"2D 基线校正失败: {e}，返回原始数据")
            return grid.copy(), np.zeros_like(grid)

    def _robust_fit(
        self, V: np.ndarray, y_data: np.ndarray
    ) -> np.ndarray:
        """鲁棒迭代加权最小二乘。

        1. 首轮普通 LS → 计算残差
        2. 残差超过 threshold*sigma 的点降权 (w=0.01)
        3. 加权 LS → 新残差 → 更新权重
        4. 迭代至收敛或达到最大次数
        """
        n_samples = len(y_data)

        coeffs, _, _, _ = np.linalg.lstsq(V, y_data, rcond=None)
        baseline = V @ coeffs

        for _ in range(self._robust_iterations - 1):
            residuals = y_data - baseline
            sigma = np.std(residuals)
            if sigma < 1e-12:
                break

            threshold = self._robust_threshold * sigma
            weights = np.where(
                np.abs(residuals) > threshold,
                0.01,   # 疑似缺陷点 → 几乎不参与拟合
                1.0,    # 正常基线点 → 全权重
            )

            w_sqrt = np.sqrt(weights)
            Vw = V * w_sqrt[:, np.newaxis]
            yw = y_data * w_sqrt
            coeffs_new, _, _, _ = np.linalg.lstsq(Vw, yw, rcond=None)

            delta = np.max(np.abs(coeffs - coeffs_new))
            coeffs = coeffs_new
            baseline = V @ coeffs

            if delta < 1e-6:
                break

        return coeffs

    @staticmethod
    def _build_vander2d(x: np.ndarray, y: np.ndarray, order: int) -> np.ndarray:
        """构造 2D Vandermonde 矩阵: 列 = x^p * y^q  (p+q ≤ order)。

        Returns
        -------
        V : shape (len(x), n_terms), n_terms = (order+1)*(order+2)/2。
        """
        cols = []
        for total in range(order + 1):
            for p in range(total + 1):
                q = total - p
                cols.append((x ** p) * (y ** q))
        return np.column_stack(cols)

    # ------------------------------------------------------------------
    # 1D 逐行校正（向后兼容）
    # ------------------------------------------------------------------

    def correct_grid(
        self, x: np.ndarray, y: np.ndarray, grid: np.ndarray
    ) -> np.ndarray:
        """逐行 1D 多项式校正（仅消除 X 方向漂移）。

        推荐优先使用 correct_grid_2d() 同时消除 X、Y 漂移。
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
                x_center = np.mean(x_valid)
                x_scaled = x_valid - x_center

                if self._robust:
                    V = np.polynomial.polynomial.polyvander(x_scaled, self._order)
                    coeffs = self._robust_fit(V, b_valid)
                else:
                    coeffs = np.polyfit(x_scaled, b_valid, self._order)

                x_all_scaled = x - x_center
                baseline = np.polyval(coeffs, x_all_scaled)
                corrected[row_idx, valid_mask] = b_valid - baseline[valid_mask]
            except (np.linalg.LinAlgError, ValueError, RuntimeError):
                skipped_rows += 1
                continue

        if skipped_rows > 0:
            logger.debug(
                f"基线校正(1D): {skipped_rows}/{ny} 行跳过 (order={self._order})"
            )

        return corrected

    def correct_row(
        self, x: np.ndarray, b: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """对单行数据执行多项式基线校正（用于独立测试和调试）。

        Returns (corrected, baseline).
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

            if self._robust:
                V = np.polynomial.polynomial.polyvander(x_scaled, self._order)
                coeffs = self._robust_fit(V, b_valid)
            else:
                coeffs = np.polyfit(x_scaled, b_valid, self._order)

            x_all_scaled = x - x_center
            baseline = np.polyval(coeffs, x_all_scaled)
            corrected = b - baseline
            return corrected, baseline
        except (np.linalg.LinAlgError, ValueError, RuntimeError):
            return b.copy(), np.zeros_like(b)
