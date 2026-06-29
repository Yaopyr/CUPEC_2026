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
        """导出为 numpy 数组 (n,5) — angle, b1, b2, b3, screw_mm"""
        if not self._scan_points:
            return np.array([])
        return np.array([
            [p.angle, p.b1, p.b2, p.b3, p.screw_mm]
            for p in self._scan_points
        ])

    # ── 缺陷检测（3 传感器交叉验证） ──

    @property
    def defect_results(self) -> list[DefectRecord]:
        return self._defect_results

    def run_defect_detection(self, angle_tolerance: float = 1.0) -> list[DefectRecord]:
        """运行 3 传感器交叉验证缺陷检测。

        SEN1/SEN2/SEN3 互成 120° 安装在同一旋转平台上。
        同一物理点会被 3 个传感器在 3 条不同的扫描行中依次测量，
        通过交叉验证提高缺陷识别准确度。

        Args:
            angle_tolerance: 角度匹配容差 (°)，默认 ±1°

        Returns:
            确认的缺陷列表 (按丝杆位置排序)
        """
        self._defect_results = []
        pts = self._scan_points
        if not pts:
            return []

        # ── 1. 构建尖峰索引 ──
        # key = (screw_mm_int, stage_angle_int, sensor_idx)
        # value = (raw_angle, b_value)
        spike_index: dict = {}
        SENSOR_OFFSET = {1: 0, 2: 120, 3: 240}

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
        MERGE_TOL_MM = 1.5          # 丝杆方向邻接容差 (mm)
        ANGLE_TOL_2D = 2            # 角度方向邻接容差 (°)

        candidate_keys = set(candidates.keys())
        visited: set = set()
        clusters: list[list] = []

        for key in candidates:
            if key in visited:
                continue
            # BFS 区域生长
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
