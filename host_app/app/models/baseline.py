"""多项式基线校正 — 消除金属块残余磁性导致的基准值漂移。

支持两种校正模式：
1. 逐行 1D 多项式拟合 (correct_grid / correct_row) — 仅消除 X 方向漂移
2. 2D 多项式曲面拟合 (correct_grid_2d) — 同时消除 X、Y 两个方向的漂移

2D 模式支持 Tukey Biweight 鲁棒迭代加权（MAD 尺度估计），
防止大缺陷信号拉偏基线估计。支持空间 Tukey 窗边缘降权。
"""

import numpy as np
from app.utils.logger import logger


class BaselineCorrector:
    """2D 多项式曲面基线校正器。

    使用最小二乘法对整幅磁场热力图拟合低阶多项式曲面，
    同时消除 X 和 Y 两个方向的基准漂移。
    支持 Tukey Biweight 鲁棒迭代加权（MAD 尺度估计），
    降低伤信号对基线估计的污染。
    支持空间 Tukey 窗边缘降权，抑制多项式边界振荡。

    Parameters
    ----------
    order : int
        多项式阶数，默认 3。2D 模式下项数为 (order+1)*(order+2)/2:
        order=1 → 3项, order=2 → 6项, order=3 → 10项, order=4 → 15项。
        上限 4 阶，更高阶会产生 Runge 现象（边缘剧烈振荡）。
    robust : bool
        是否开启 Tukey Biweight 鲁棒迭代加权（默认 True）。
    robust_iterations : int
        鲁棒拟合的最大迭代次数，默认 6。含首轮普通 LS，最多重加权
        robust_iterations-1 轮（默认 6 时最多 5 轮）；入参钳位 1~8。
    robust_threshold : float
        Tukey Biweight 调谐常数 c，默认 4.685（对应 95% 渐进效率）。
        |u| ≤ 1 时权重 = (1 - u²)²，|u| > 1 时权重 = 0；u = 残差 / (c × MAD)。
    edge_window : bool
        是否在线性方程组求解前对边缘点施加空间 Tukey 窗降权（默认 True）。
    edge_window_alpha : float
        边缘区域占比，默认 0.1（X、Y 各方向边缘 10% 区域权重从 1→0）。
    """

    # 2D 模式下最少需要的有效点数 = 多项式项数 × 2
    _MIN_POINTS_FACTOR_2D: int = 2
    # 1D 逐行模式下每行最少需要的有效点数
    _MIN_POINTS_PER_ROW: int = 5

    def __init__(
        self,
        order: int = 3,
        robust: bool = True,
        robust_iterations: int = 6,
        robust_threshold: float = 4.685,
        edge_window: bool = True,
        edge_window_alpha: float = 0.1,
    ) -> None:
        if order < 1 or order > 4:
            raise ValueError(f"多项式阶数应在 1~4 之间，收到: {order}")
        self._order = order
        self._robust = robust
        self._robust_iterations = max(1, min(robust_iterations, 8))
        self._robust_threshold = robust_threshold
        self._edge_window = edge_window
        self._edge_window_alpha = edge_window_alpha

    # ------------------------------------------------------------------
    # 属性
    # ------------------------------------------------------------------

    @property
    def order(self) -> int:
        return self._order

    @order.setter
    def order(self, value: int) -> None:
        if value < 1 or value > 4:
            raise ValueError(f"多项式阶数应在 1~4 之间，收到: {value}")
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
        self._robust_iterations = max(1, min(value, 8))

    @property
    def edge_window(self) -> bool:
        return self._edge_window

    @edge_window.setter
    def edge_window(self, value: bool) -> None:
        self._edge_window = value

    @property
    def edge_window_alpha(self) -> float:
        return self._edge_window_alpha

    @edge_window_alpha.setter
    def edge_window_alpha(self, value: float) -> None:
        self._edge_window_alpha = value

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
        corrected, baseline, _metrics = self.correct_grid_2d_with_metrics(x, y, grid)
        return corrected, baseline

    def correct_grid_2d_with_metrics(
        self, x: np.ndarray, y: np.ndarray, grid: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, dict]:
        """对整个二维网格执行 2D 多项式曲面基线校正，附带拟合质量指标。

        Parameters
        ----------
        x, y, grid : 同 correct_grid_2d。

        Returns
        -------
        (corrected, baseline, metrics) : tuple[np.ndarray, np.ndarray, dict]
            metrics 包含:
            - r_squared: 拟合决定系数 R²
            - rms_residual: 残差均方根 (Gs)
            - downweighted_ratio: 降权点占比（鲁棒模式）
            - actual_iterations: 实际重加权轮数（不含首轮普通 LS；0 表示未进入重加权）
            - n_valid: 有效数据点数
            - n_terms: 多项式项数（空网格早退时为 0；有效点不足与拟合失败的回退分支写入真实项数）
        """
        empty_metrics = {
            "r_squared": 0.0,
            "rms_residual": 0.0,
            "downweighted_ratio": 0.0,
            "actual_iterations": 0,
            "n_valid": 0,
            "n_terms": 0,
        }

        if grid.size == 0 or x.size == 0 or y.size == 0:
            return grid.copy(), np.zeros_like(grid), empty_metrics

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
            empty_metrics.update({"n_valid": int(n_valid), "n_terms": n_terms})
            return grid.copy(), np.zeros_like(grid), empty_metrics

        xv = xx_flat[valid]
        yv = yy_flat[valid]
        bv = bb_flat[valid]

        try:
            x_center = np.mean(xv)
            y_center = np.mean(yv)
            # 归一化到 [-1,1]:100mm 量程 + 4 阶时 Vandermonde 条件数可达 1e8 量级,
            # 归一化显著改善 lstsq 数值精度(仅缩放基函数,与原基数学等价)
            x_scale = float(np.max(np.abs(xv - x_center))) or 1.0
            y_scale = float(np.max(np.abs(yv - y_center))) or 1.0
            xs = (xv - x_center) / x_scale
            ys = (yv - y_center) / y_scale

            # 构造 2D Vandermonde 矩阵
            V = self._build_vander2d(xs, ys, self._order)

            # 核心拟合（含边缘窗口 + 鲁棒迭代）
            coeffs, metrics = self._fit_surface(V, bv, xs, ys)
            metrics["n_valid"] = int(n_valid)
            metrics["n_terms"] = n_terms

            # 在全部点（含 NaN 位置）上评估基线曲面
            xs_all = (xx_flat - x_center) / x_scale
            ys_all = (yy_flat - y_center) / y_scale
            V_all = self._build_vander2d(xs_all, ys_all, self._order)
            baseline_flat = V_all @ coeffs

            baseline = baseline_flat.reshape(ny, nx)
            corrected = grid - baseline

            return corrected, baseline, metrics

        except (np.linalg.LinAlgError, ValueError, RuntimeError) as e:
            logger.warning(f"2D 基线校正失败: {e}，返回原始数据")
            empty_metrics.update({"n_valid": int(n_valid), "n_terms": n_terms})
            return grid.copy(), np.zeros_like(grid), empty_metrics

    # ------------------------------------------------------------------
    # 内部：拟合核心
    # ------------------------------------------------------------------

    def _fit_surface(
        self, V: np.ndarray, bv: np.ndarray, xs: np.ndarray, ys: np.ndarray
    ) -> tuple[np.ndarray, dict]:
        """内部拟合核心：Vandermonde 矩阵 → lstsq 求解 → 系数 + 指标。

        处理边缘窗口预加权和鲁棒/普通拟合路由。
        """
        n_terms = V.shape[1]

        # 空间 Tukey 窗边缘降权
        edge_weights = None
        if self._edge_window:
            edge_weights = self._apply_edge_window(
                xs, ys, self._edge_window_alpha
            )

        if self._robust:
            coeffs, metrics = self._robust_fit(V, bv, edge_weights)
        else:
            # 普通最小二乘（可带边缘窗）
            if edge_weights is not None:
                w_sqrt = np.sqrt(edge_weights)
                Vw = V * w_sqrt[:, np.newaxis]
                bw = bv * w_sqrt
                coeffs, _, _, _ = np.linalg.lstsq(Vw, bw, rcond=None)
            else:
                coeffs, _, _, _ = np.linalg.lstsq(V, bv, rcond=None)

            # 计算普通 LS 的质量指标
            baseline = V @ coeffs
            residuals = bv - baseline
            ss_res = np.sum(residuals ** 2)
            ss_tot = np.sum((bv - np.mean(bv)) ** 2)
            r_squared = max(0.0, 1.0 - ss_res / ss_tot) if ss_tot > 1e-15 else 0.0
            metrics = {
                "r_squared": float(r_squared),
                "rms_residual": float(np.sqrt(np.mean(residuals ** 2))),
                "downweighted_ratio": 0.0,
                "actual_iterations": 0,
                "n_valid": len(bv),
                "n_terms": n_terms,
            }

        return coeffs, metrics

    def _robust_fit(
        self,
        V: np.ndarray,
        y_data: np.ndarray,
        edge_weights: np.ndarray | None = None,
    ) -> tuple[np.ndarray, dict]:
        """Tukey Biweight 鲁棒迭代加权最小二乘。

        使用 MAD（中位绝对偏差）作为尺度估计，对缺陷信号污染免疫。
        权重函数：w(u) = (1 - u²)²  (|u| ≤ 1), 0  (|u| > 1),
        其中 u = residuals / (c × MAD)，c = self._robust_threshold (4.685)。

        Parameters
        ----------
        V : shape (n, m)
            2D Vandermonde 矩阵。
        y_data : shape (n,)
            观测值向量。
        edge_weights : shape (n,) or None
            空间边缘窗权重。None 表示未开边缘窗；非 None 时首轮 LS 与
            每轮 Tukey 权重都与之相乘。

        Returns
        -------
        (coeffs, metrics) : tuple[np.ndarray, dict]
            coeffs: 多项式系数（升幂顺序）。
            metrics: r_squared, rms_residual, downweighted_ratio, actual_iterations.
        """
        n_samples = len(y_data)
        c = self._robust_threshold

        # 首轮：普通 LS（可带边缘窗）
        if edge_weights is not None:
            w_sqrt = np.sqrt(edge_weights)
            Vw = V * w_sqrt[:, np.newaxis]
            yw = y_data * w_sqrt
            coeffs, _, _, _ = np.linalg.lstsq(Vw, yw, rcond=None)
        else:
            coeffs, _, _, _ = np.linalg.lstsq(V, y_data, rcond=None)

        final_weights = np.ones(n_samples)
        actual_iterations = 0

        for iter_num in range(self._robust_iterations - 1):
            residuals = y_data - V @ coeffs

            # MAD 尺度估计（对缺陷信号免疫）
            med_res = np.median(residuals)
            mad = np.median(np.abs(residuals - med_res)) / 0.6745
            if mad < 1e-12:
                break

            # Tukey Biweight 权重
            u = residuals / (c * mad)
            tukey_w = np.where(np.abs(u) <= 1.0, (1.0 - u * u) ** 2, 0.0)

            # 融合边缘窗权重
            if edge_weights is not None:
                combined_w = tukey_w * edge_weights
            else:
                combined_w = tukey_w
            final_weights = combined_w

            # 加权 LS
            w_sqrt = np.sqrt(np.maximum(combined_w, 0.0))
            Vw = V * w_sqrt[:, np.newaxis]
            yw = y_data * w_sqrt
            coeffs_new, _, _, _ = np.linalg.lstsq(Vw, yw, rcond=None)

            delta = np.max(np.abs(coeffs - coeffs_new))
            coeffs = coeffs_new
            actual_iterations = iter_num + 1

            if delta < 1e-4:
                break

        # 计算质量指标
        baseline_final = V @ coeffs
        final_residuals = y_data - baseline_final

        ss_res = np.sum(final_residuals ** 2)
        ss_tot = np.sum((y_data - np.mean(y_data)) ** 2)
        r_squared = max(0.0, 1.0 - ss_res / ss_tot) if ss_tot > 1e-15 else 0.0

        rms = float(np.sqrt(np.mean(final_residuals ** 2)))

        # 降权点占比（Tukey 权 < 0.5）
        if actual_iterations > 0 and edge_weights is not None:
            pure_tukey = final_weights / np.maximum(edge_weights, 1e-15)
            downweighted = float(np.mean(pure_tukey < 0.5))
        elif actual_iterations > 0:
            downweighted = float(np.mean(final_weights < 0.5))
        else:
            downweighted = 0.0

        metrics = {
            "r_squared": float(r_squared),
            "rms_residual": rms,
            "downweighted_ratio": downweighted,
            "actual_iterations": actual_iterations,
        }

        return coeffs, metrics

    # ------------------------------------------------------------------
    # 空间边缘窗
    # ------------------------------------------------------------------

    def _apply_edge_window(
        self, x: np.ndarray, y: np.ndarray, alpha: float
    ) -> np.ndarray:
        """计算空间 Tukey（余弦锥形）窗权重，抑制多项式边缘振荡。

        对 X、Y 各轴独立计算 1D Tukey 窗，取乘积为 2D 权重。
        alpha 控制每侧边缘降权区域比例（默认 0.1，即边缘 10%）。

        Parameters
        ----------
        x, y : shape (n,) — 展平后的有效点坐标。
        alpha : 边缘区域占比。

        Returns
        -------
        weights : shape (n,) — [0, 1] 空间窗权重。
        """
        x_min, x_max = np.min(x), np.max(x)
        y_min, y_max = np.min(y), np.max(y)

        # --- X 轴 Tukey 窗 ---
        x_range = x_max - x_min
        if x_range < 1e-12:
            wx = np.ones_like(x)
        else:
            fx = (x - x_min) / x_range
            wx = np.ones_like(fx)
            left = fx < alpha
            wx[left] = 0.5 * (1.0 - np.cos(np.pi * fx[left] / alpha))
            right = fx > (1.0 - alpha)
            wx[right] = 0.5 * (1.0 - np.cos(np.pi * (1.0 - fx[right]) / alpha))

        # --- Y 轴 Tukey 窗 ---
        y_range = y_max - y_min
        if y_range < 1e-12:
            wy = np.ones_like(y)
        else:
            fy = (y - y_min) / y_range
            wy = np.ones_like(fy)
            left = fy < alpha
            wy[left] = 0.5 * (1.0 - np.cos(np.pi * fy[left] / alpha))
            right = fy > (1.0 - alpha)
            wy[right] = 0.5 * (1.0 - np.cos(np.pi * (1.0 - fy[right]) / alpha))

        return wx * wy

    # ------------------------------------------------------------------
    # 2D Vandermonde 矩阵
    # ------------------------------------------------------------------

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
    # 1D 逐行校正（向后兼容；当前仓库无调用方，保留作兼容/调试入口）
    # ------------------------------------------------------------------

    def correct_grid(
        self, x: np.ndarray, y: np.ndarray, grid: np.ndarray
    ) -> np.ndarray:
        """逐行 1D 多项式校正（仅消除 X 方向漂移）。

        推荐优先使用 correct_grid_2d() 同时消除 X、Y 漂移。
        当前仓库无调用方（界面与数据层只走 2D 路径），保留作兼容/调试入口。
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

            if np.sum(valid_mask) < max(self._order + 2, self._MIN_POINTS_PER_ROW):
                skipped_rows += 1
                continue

            x_valid = x[valid_mask]
            b_valid = row_data[valid_mask]

            try:
                x_center = np.mean(x_valid)
                x_scaled = x_valid - x_center

                V_1d = np.polynomial.polynomial.polyvander(x_scaled, self._order)

                # 两条拟合路径的系数幂次顺序不同，必须各自配对使用：robust 用
                # polyvander(升幂) + polynomial.polyval，非 robust 用 np.polyfit(降幂)
                # + np.polyval。此处只做中心化，未做尺度归一化（2D 路径才归一化）。
                if self._robust:
                    coeffs, _metrics = self._robust_fit(V_1d, b_valid)
                else:
                    coeffs = np.polyfit(x_scaled, b_valid, self._order)

                x_all_scaled = x - x_center

                if self._robust:
                    # _robust_fit 返回升幂系数，使用 polyval
                    baseline = np.polynomial.polynomial.polyval(
                        x_all_scaled, coeffs
                    )
                else:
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

        if n_valid < max(self._order + 2, self._MIN_POINTS_PER_ROW):
            return b.copy(), np.zeros_like(b)

        x_valid = x[valid]
        b_valid = b[valid]

        try:
            x_center = np.mean(x_valid)
            x_scaled = x_valid - x_center

            V_1d = np.polynomial.polynomial.polyvander(x_scaled, self._order)

            if self._robust:
                coeffs, _metrics = self._robust_fit(V_1d, b_valid)
            else:
                coeffs = np.polyfit(x_scaled, b_valid, self._order)

            x_all_scaled = x - x_center

            if self._robust:
                baseline = np.polynomial.polynomial.polyval(x_all_scaled, coeffs)
            else:
                baseline = np.polyval(coeffs, x_all_scaled)

            corrected = b - baseline
            return corrected, baseline
        except (np.linalg.LinAlgError, ValueError, RuntimeError):
            return b.copy(), np.zeros_like(b)
