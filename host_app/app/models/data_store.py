from typing import Optional
import math
import numpy as np

from PyQt6.QtCore import QObject, pyqtSignal

from app.utils.protocol import ScanPoint, IdleData, PlatformConfig, DefectRecord
from app.utils.logger import logger


class DataStore(QObject):
    scan_data_added = pyqtSignal(ScanPoint)
    scan_cleared = pyqtSignal()
    scan_completed = pyqtSignal()
    idle_data_updated = pyqtSignal(IdleData)
    defect_detected = pyqtSignal(list)  # list[DefectRecord]

    MAX_SCAN_POINTS = 100000

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._scan_points: list[ScanPoint] = []
        self._idle_data: Optional[IdleData] = None
        self._is_scanning: bool = False
        self._platform_config = PlatformConfig()
        self._scan_count: int = 0
        self._defect_results: list[DefectRecord] = []

    @property
    def scan_points(self) -> list[ScanPoint]:
        """扫描数据点列表"""
        return self._scan_points

    # deprecated: 请用 scan_points
    _scan_data = scan_points

    @property
    def is_scanning(self) -> bool:
        return self._is_scanning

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
        """扫描开始 - 清空已有数据"""
        self.clear()

    def add_scan_point(self, point: ScanPoint) -> None:
        if self._scan_count >= self.MAX_SCAN_POINTS:
            if self._scan_count == self.MAX_SCAN_POINTS:
                logger.warning(f"扫描数据达到上限 {self.MAX_SCAN_POINTS}, 后续数据将被丢弃")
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

    def load_points(self, points: list) -> None:
        """批量加载历史扫描数据（导入 CSV 用），替换当前数据。

        清空旧数据后一次性填充 points 列表，不发逐点信号，
        由调用方负责刷新各视图。
        """
        self._scan_points = list(points)
        self._scan_count = len(points)
        self._is_scanning = False
        self._defect_results.clear()
        self.scan_cleared.emit()
        logger.info(f"DataStore loaded {len(points)} points from history")

    def clear(self) -> None:
        self._scan_points.clear()
        self._scan_count = 0
        self._is_scanning = False
        self._defect_results.clear()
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
        """导出为 numpy 数组 (n,8) — angle, b1, b2, b3, screw_mm, s1_spike, s2_spike, s3_spike"""
        if not self._scan_points:
            return np.array([])
        return np.array([
            [p.angle, p.b1, p.b2, p.b3, p.screw_mm,
             int(p.s1_spike), int(p.s2_spike), int(p.s3_spike)]
            for p in self._scan_points
        ])

    # ── 缺陷检测（3 传感器交叉验证） ──

    @property
    def defect_results(self) -> list[DefectRecord]:
        return self._defect_results

    def set_defects(self, defects: list) -> None:
        """设置缺陷检测结果（导入历史数据时复用 CSV 预计算结果）。"""
        self._defect_results = list(defects)

    def _backfill_spike_flags(self, pts: list[ScanPoint], spike_threshold: float = 15.0) -> None:
        """软降级：检测 CSV 导入数据中 spike 标志是否全为 0。

        若全为 0，用局部基线偏差法自动补算尖峰标志（参照固件滤波器逻辑）：
        对每个 screw_mm 位置，以该位置所有采样点的中位数为局部基线，
        超过 spike_threshold 的点标记为尖峰。
        """
        # 快速检查：是否有任何一个 spike 标志为 1
        any_spike = any(p.s1_spike or p.s2_spike or p.s3_spike for p in pts)
        if any_spike:
            return  # 固件已标记，不需要补算

        logger.info(f"[spike回填] 所有 spike 标志为 0，启用局部基线偏差法补算")

        # 按 screw_mm 分组：{screw_mm: [(b1,b2,b3), ...]}
        from collections import defaultdict
        groups: dict[int, list[tuple[float, float, float]]] = defaultdict(list)
        for p in pts:
            if math.isfinite(p.b1) and math.isfinite(p.b2) and math.isfinite(p.b3):
                groups[int(round(p.screw_mm))].append((p.b1, p.b2, p.b3))

        # 计算每个 screw_mm 位置的局部基线（中位数）
        baselines: dict[int, tuple[float, float, float]] = {}
        for screw, vals in groups.items():
            arr = np.array(vals)
            baselines[screw] = (
                float(np.median(arr[:, 0])),
                float(np.median(arr[:, 1])),
                float(np.median(arr[:, 2])),
            )

        count1 = count2 = count3 = 0
        for p in pts:
            if not (math.isfinite(p.b1) and math.isfinite(p.b2) and math.isfinite(p.b3)):
                continue
            screw_key = int(round(p.screw_mm))
            bl = baselines.get(screw_key)
            if bl is None:
                continue
            if abs(p.b1 - bl[0]) > spike_threshold:
                p.s1_spike = True
                count1 += 1
            if abs(p.b2 - bl[1]) > spike_threshold:
                p.s2_spike = True
                count2 += 1
            if abs(p.b3 - bl[2]) > spike_threshold:
                p.s3_spike = True
                count3 += 1

        logger.info(f"[spike回填] 补标: s1={count1} s2={count2} s3={count3}")

    def run_defect_detection(self, angle_tolerance: float = 1.0,
                             sensor_offsets: dict | None = None) -> list[DefectRecord]:
        """运行 3 传感器交叉验证缺陷检测。

        SEN1/SEN2/SEN3 互成 120° 安装在同一旋转平台上。
        同一物理点会被 3 个传感器在 3 条不同的扫描行中依次测量，
        通过交叉验证提高缺陷识别准确度。

        Args:
            angle_tolerance: 角度匹配容差 (°)，默认 ±1°
            sensor_offsets: 传感器角度偏移 {1,2,3}。None 时使用物理默认
                            {1:0, 2:240, 3:120}（真实设备）；数据已预补偿
                            （峰值对齐）时传入全 0。

        Returns:
            确认的缺陷列表 (按丝杆位置排序)
        """
        self._defect_results = []
        pts = self._scan_points
        if not pts:
            return []

        # ── 0. 软降级：CSV 导入时 spike 标志全为 0 → 自动补算 ──
        self._backfill_spike_flags(pts)

        # ── 1. 构建尖峰索引 ──
        # key = (screw_mm_int, stage_angle_int, sensor_idx)
        # value = (raw_angle, b_value)
        spike_index: dict = {}
        SENSOR_OFFSET = (sensor_offsets or {1: 0, 2: 240, 3: 120})

        for p in pts:
            # M: NaN/Inf 防护，防止固件异常数据导致 round() 抛出 ValueError
            if not (math.isfinite(p.screw_mm) and math.isfinite(p.angle)):
                continue
            L_int = int(round(p.screw_mm))
            A_int = int(round(p.angle)) % 360  # 归一化到 [0,359]，避免 360° 边界索引不匹配

            # P2: 同一 key 保留 |b_val| 最大的点，避免后到覆盖丢失强信号
            if p.s1_spike:
                key = (L_int, A_int, 1)
                if key not in spike_index or abs(p.b1) > abs(spike_index[key][1]):
                    spike_index[key] = (p.angle, p.b1)
            if p.s2_spike:
                key = (L_int, A_int, 2)
                if key not in spike_index or abs(p.b2) > abs(spike_index[key][1]):
                    spike_index[key] = (p.angle, p.b2)
            if p.s3_spike:
                key = (L_int, A_int, 3)
                if key not in spike_index or abs(p.b3) > abs(spike_index[key][1]):
                    spike_index[key] = (p.angle, p.b3)

        logger.info(f"[缺陷检测] 尖峰索引构建完毕，共 {len(spike_index)} 个尖峰点")

        # ── 2. 交叉验证 ──
        # 对每个尖峰，查其他 2 个传感器是否在同一物理位置也检测到
        candidates: dict = {}  # key=(screw_mm, physical_angle) → ...

        for (L_int, sa_int, s_idx), (raw_angle, b_val) in spike_index.items():
            offset_i = SENSOR_OFFSET[s_idx]
            physical_angle = (raw_angle + offset_i) % 360
            phy_int = int(round(physical_angle))

            # 查其他 2 个传感器
            confirming_sensors = [s_idx]
            confirming_gs = [b_val]

            for other_idx, other_offset in SENSOR_OFFSET.items():
                if other_idx == s_idx:
                    continue
                # 传感器 other_idx 要在 stage_angle = physical_angle - other_offset 才能测到同一物理点
                needed_sa = int(round((physical_angle - other_offset + 360) % 360))
                found = False
                # M: 用 ceil 替代 round，确保 <1° 的容差不因 round(0.5)=0 而失效
                for tol in range(int(math.ceil(angle_tolerance)) + 1):
                    for dt in (-tol, tol) if tol else (0,):
                        key = (L_int, (needed_sa + dt) % 360, other_idx)
                        if key in spike_index:
                            confirming_sensors.append(other_idx)
                            confirming_gs.append(spike_index[key][1])
                            found = True
                            break
                    if found:
                        break

            # 去重 key: 同一物理位置只保留一次
            dedup_key = (L_int, phy_int)
            if dedup_key not in candidates or len(confirming_sensors) > len(
                candidates[dedup_key]["sensors"]
            ):
                candidates[dedup_key] = {
                    "sensors": confirming_sensors,
                    "gs_values": confirming_gs,
                }

        # ── 3. 2D 区域合并 (BFS 连通域) ──
        # 把相邻候选点在 (丝杆 × 角度) 平面合并为缺陷区域
        MERGE_TOL_MM = 2            # 丝杆方向邻接容差 (mm), 扫描步进1mm → ±2mm 合并
        ANGLE_TOL_2D = 2            # 角度方向邻接容差 (°)

        candidate_keys = set(candidates.keys())
        visited: set = set()
        clusters: list[list] = []

        for key in candidates:
            if key in visited:
                continue
            # 连通域生长 (DFS, 连通域结果与 BFS 等价)
            cluster: list = []
            queue = [key]
            while queue:
                cur = queue.pop()
                if cur in visited:
                    continue
                visited.add(cur)
                cluster.append(cur)
                cur_L, cur_A = cur
                # 查找邻接点: 丝杆 ±MERGE_TOL_MM, 角度 ±ANGLE_TOL_2D
                for dL in range(-int(MERGE_TOL_MM), int(MERGE_TOL_MM) + 1):
                    for dA in range(-ANGLE_TOL_2D, ANGLE_TOL_2D + 1):
                        if dL == 0 and dA == 0:
                            continue
                        nkey = (cur_L + dL, (cur_A + dA) % 360)
                        if nkey in candidate_keys and nkey not in visited:
                            queue.append(nkey)
            clusters.append(cluster)

        # ── 4. 每个簇生成一个 DefectRecord ──
        for cluster in clusters:
            L_values = [k[0] for k in cluster]
            A_values = [k[1] for k in cluster]
            screw_start = float(min(L_values))
            screw_end = float(max(L_values))
            span_mm = screw_end - screw_start
            span_deg, angle_start, angle_end = self._compute_angle_span(A_values)

            # 峰值点: 簇内 |gs| 最大的候选
            peak_key = max(cluster, key=lambda k: abs(
                max(candidates[k]["gs_values"], key=abs)
            ))
            peak_info = candidates[peak_key]
            peak_gs = max(peak_info["gs_values"], key=abs)

            # 置信度: 按峰值点的确认传感器数 (策略3)
            num_sensors = len(peak_info["sensors"])
            if num_sensors >= 3:
                confidence = "high"
            elif num_sensors == 2:
                confidence = "medium"
            else:
                confidence = "low"

            self._defect_results.append(DefectRecord(
                screw_mm=(screw_start + screw_end) / 2.0,  # 中心位置, 用于排序
                angle_deg=float(peak_key[1]),
                max_gs=peak_gs,
                confirming=num_sensors,
                confirming_sensors=sorted(peak_info["sensors"]),
                confidence=confidence,
                screw_start_mm=screw_start,
                screw_end_mm=screw_end,
                span_mm=span_mm,
                angle_start_deg=angle_start,
                angle_end_deg=angle_end,
                span_deg=span_deg,
                shape=self._classify_shape(span_mm, span_deg),
                sub_points=len(cluster),
            ))

        # 按丝杆位置排序
        self._defect_results.sort(key=lambda d: d.screw_mm)
        logger.info(f"[缺陷检测] 2D 合并完成, {len(clusters)} 个缺陷区域 "
                    f"({len(candidates)} 原始候选 -> "
                    f"{self._high_conf_count}/{self._med_conf_count}/{self._low_conf_count})")

        if self._defect_results:
            self.defect_detected.emit(self._defect_results)
        return self._defect_results

    def calibrate_sensor_offsets(self) -> dict:
        """互相关自动标定传感器角度偏移。

        以 SEN1 为参考, 在理论值 ±5° 范围内搜索 SEN2/SEN3 的最佳偏移。
        使用归一化互相关 (Pearson), 消除灵敏度和零漂差异的影响。

        Returns:
            {"offsets": {1: 0.0, 2: float, 3: float}, "quality": {2: float, 3: float}}
            quality ∈ [0,1], 越高表示相关性越好; <0.3 表示信号太弱或传感器故障
        """
        pts = self._scan_points
        if len(pts) < 360:
            logger.warning(f"[标定] 数据点不足 ({len(pts)} < 360), 无法标定")
            return {"offsets": {1: 0.0, 2: 240.0, 3: 120.0},
                    "quality": {2: 0.0, 3: 0.0}}

        # Step 1: 重采样到 0°~359° 整数网格
        def _resample(sensor_idx: int) -> np.ndarray:
            """将指定传感器的数据插值到 360 点均匀网格"""
            angles = np.array([p.angle for p in pts])
            vals = np.array([getattr(p, f'b{sensor_idx}') for p in pts])
            # 去除 NaN
            mask = np.isfinite(vals)
            angles = angles[mask]
            vals = vals[mask]
            if len(vals) < 10:
                return np.zeros(360)
            # 按角度排序, 处理环绕
            order = np.argsort(angles % 360)
            angles = (angles % 360)[order]
            vals = vals[order]
            # 去重 (同一角度取均值)
            unique_angles = np.unique(angles)
            unique_vals = np.array([vals[angles == a].mean() for a in unique_angles])
            # 插值到 0~359
            grid_angles = np.arange(360, dtype=float)
            # 环绕处理: 在首尾添加镜像点
            ext_angles = np.concatenate([
                unique_angles[-1:] - 360, unique_angles, unique_angles[:1] + 360
            ])
            ext_vals = np.concatenate([
                unique_vals[-1:], unique_vals, unique_vals[:1]
            ])
            grid_vals = np.interp(grid_angles, ext_angles, ext_vals)
            return grid_vals

        b1 = _resample(1)
        b2 = _resample(2)
        b3 = _resample(3)

        # Step 2: 归一化 (去直流, 除标准差)
        def _normalize(sig: np.ndarray) -> np.ndarray:
            mean = sig.mean()
            std = sig.std()
            if std < 1e-9:
                return np.zeros_like(sig)  # 信号全零或恒定
            return (sig - mean) / std

        b1_n = _normalize(b1)
        b2_n = _normalize(b2)
        b3_n = _normalize(b3)

        # Step 3: 互相关搜索
        def _find_best_offset(ref: np.ndarray, target: np.ndarray,
                               theory_offset: float) -> tuple:
            """在 theory_offset ±5° 范围搜索最佳偏移, 0.1° 步进。
            Returns: (best_offset, best_corr)
            """
            if np.all(ref == 0) or np.all(target == 0):
                return theory_offset, 0.0

            best_corr = -2.0
            best_offset = theory_offset
            # 搜索范围: theory ±5°, 步进 0.1°
            for i in range(-50, 51):  # -5.0° ~ +5.0°
                delta = theory_offset + i * 0.1
                # 环形移位: target 偏移 delta 后与 ref 对齐
                shift = int(round(delta)) % 360
                shifted = np.roll(target, shift)
                # Pearson 互相关系数
                corr = np.dot(ref, shifted) / 360.0
                if corr > best_corr:
                    best_corr = corr
                    best_offset = delta

            # Step 4: 抛物线拟合提升到 0.01° 精度
            # 取最佳点及左右两点拟合二次曲线
            best_int = int(round(best_offset))
            left = best_int - 1
            mid = best_int
            right = best_int + 1
            def _corr_at(delta_int):
                shifted = np.roll(target, delta_int % 360)
                return np.dot(ref, shifted) / 360.0
            c_l = _corr_at(left)
            c_m = _corr_at(mid)
            c_r = _corr_at(right)
            # 抛物线顶点: x = mid + (c_l - c_r) / (2 * (c_l - 2*c_m + c_r))
            denom = 2 * (c_l - 2 * c_m + c_r)
            if abs(denom) > 1e-9:
                frac = (c_l - c_r) / denom
                if -1.0 <= frac <= 1.0:
                    best_offset = mid + frac
                    best_corr = c_m - (c_l - c_r) * frac / 4.0

            return best_offset, max(best_corr, 0.0)

        offset2, qual2 = _find_best_offset(b1_n, b2_n, 240.0)
        offset3, qual3 = _find_best_offset(b1_n, b3_n, 120.0)

        result = {
            "offsets": {1: 0.0, 2: round(offset2, 2), 3: round(offset3, 2)},
            "quality": {2: round(qual2, 3), 3: round(qual3, 3)},
        }
        logger.info(f"[标定] SEN2 offset={offset2:.2f}° (q={qual2:.3f}), "
                    f"SEN3 offset={offset3:.2f}° (q={qual3:.3f})")
        return result

    @staticmethod
    def _compute_angle_span(angles: list) -> tuple:
        """计算角度跨度和起止角度, 处理 0°/360° 环绕。

        算法: 排序后找相邻最大间隙, 跨度 = 360 - 最大间隙。
        起止角度为跨度区间(非间隙区间)的两端。

        Returns:
            (span_deg, angle_start, angle_end)
        """
        if not angles:
            return 0.0, 0.0, 0.0
        unique = sorted(set(a % 360 for a in angles))
        if len(unique) == 1:
            return 0.0, float(unique[0]), float(unique[0])
        max_gap = 0
        gap_end_idx = 0
        for i in range(len(unique)):
            gap = (unique[(i + 1) % len(unique)] - unique[i]) % 360
            if gap > max_gap:
                max_gap = gap
                gap_end_idx = i
        span = 360.0 - max_gap
        # 跨度区间从 gap_end_idx 的下一个点开始, 到 gap_end_idx 结束
        angle_start = float(unique[(gap_end_idx + 1) % len(unique)])
        angle_end = float(unique[gap_end_idx])
        return span, angle_start, angle_end

    @staticmethod
    def _classify_shape(span_mm: float, span_deg: float) -> str:
        """根据 2D 跨度分类缺陷形态。

        - axial: 轴向划痕 (丝杆跨度 >= 2mm 且角度跨度 <= 2°)
        - circumferential: 周向划痕 (丝杆跨度 <= 1mm 且角度跨度 >= 5°)
        - patch: 点蚀/凹坑 (丝杆跨度 >= 2mm 且角度跨度 >= 5°)
        - point: 点状缺陷 (其他)
        """
        if span_mm >= 2 and span_deg <= 2:
            return "axial"
        elif span_mm <= 1 and span_deg >= 5:
            return "circumferential"
        elif span_mm >= 2 and span_deg >= 5:
            return "patch"
        else:
            return "point"

    @property
    def _high_conf_count(self):
        return sum(1 for d in self._defect_results if d.confidence == "high")

    @property
    def _med_conf_count(self):
        return sum(1 for d in self._defect_results if d.confidence == "medium")

    @property
    def _low_conf_count(self):
        return sum(1 for d in self._defect_results if d.confidence == "low")

    def clear_defects(self):
        self._defect_results.clear()


class AnalysisWorker(QObject):
    """在后台 QThread 中运行缺陷检测和传感器标定，避免阻塞 GUI。

    所有耗时计算（BFS 连通域、互相关搜索）在此工作线程中执行，
    通过 pyqtSignal 将结果回传到 GUI 线程。

    Usage:
        thread = QThread()
        worker = AnalysisWorker(store)
        worker.moveToThread(thread)
        thread.started.connect(worker.run_defects)  # 或 run_calibration
        worker.defects_done.connect(on_defects_ready)
        worker.calibration_done.connect(on_calib_ready)
        # 任一信号触发后清理线程:
        worker.defects_done.connect(thread.quit)
        worker.calibration_done.connect(thread.quit)
        worker.defects_done.connect(worker.deleteLater)
        worker.calibration_done.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.start()
    """

    defects_done = pyqtSignal(list)       # list[DefectRecord]
    calibration_done = pyqtSignal(dict)   # {"offsets": {...}, "quality": {...}}

    def __init__(self, store: DataStore, sensor_offsets: dict | None = None) -> None:
        super().__init__()
        self._store = store
        self._sensor_offsets = sensor_offsets

    def run_defects(self) -> None:
        """在工作线程中运行缺陷检测"""
        try:
            defects = self._store.run_defect_detection(
                sensor_offsets=self._sensor_offsets)
        except Exception as e:
            logger.error(f"[AnalysisWorker] 缺陷检测异常: {e}")
            defects = []
        self.defects_done.emit(defects)

    def run_calibration(self) -> None:
        """在工作线程中运行传感器互相关标定"""
        try:
            result = self._store.calibrate_sensor_offsets()
        except Exception as e:
            logger.error(f"[AnalysisWorker] 标定异常: {e}")
            result = {
                "offsets": {1: 0.0, 2: 240.0, 3: 120.0},
                "quality": {2: 0.0, 3: 0.0},
            }
        self.calibration_done.emit(result)
