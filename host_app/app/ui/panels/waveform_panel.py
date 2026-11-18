"""波形面板：3 通道实时磁场曲线（滑动窗口，时间轴单调）"""

import bisect
import time

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel
)

import pyqtgraph as pg
from qfluentwidgets import CheckBox

from app.utils.logger import logger
from app.simulation.player import SimulationPlayer  # 回放基准点率，用于完整视图时间轴换算


SENSOR_COLORS = {
    1: (231, 76, 60),     # 红
    2: (46, 204, 113),    # 绿
    3: (52, 152, 219),    # 蓝
}

SENSOR_LABELS = [
    (1, "SEN1", "#e74c3c"),
    (2, "SEN2", "#2ecc71"),
    (3, "SEN3", "#3498db"),
]


class WaveformPanel(QWidget):
    """3 通道实时波形 (B 随时间变化) — 滑动窗口显示最近 N 点"""

    BUFFER_SIZE = 12000  # 1x 基准缓冲（400 点/秒 × 30 秒）
    BUFFER_HARD_CAP = 200000  # 缓冲硬上限，防超大数据 OOM
    X_WINDOW_SEC = 30.0  # 播放/扫描中 X 轴滚动窗口（秒）
    REDRAW_INTERVAL_S = 0.3  # 时间兜底刷新间隔：慢速扫描数据也能实时上屏

    def __init__(self, parent=None):
        super().__init__(parent)
        self._chk = {}   # idx → CheckBox
        self._append_count = 0     # 追加计数，用于节流 Y 轴
        self._t0: float | None = None  # 首个数据点的 wall-clock 时间，用于 offset
        self._filter_on = False    # 最近一次滤波状态
        self._static_mode = False  # 静态完整视图模式（导入模拟后启用，忽略实时追加）
        self._last_redraw = 0.0    # 上次绘图刷新时刻，用于时间兜底刷新
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)

        # 控制栏
        ctrl = QHBoxLayout()
        ctrl.addWidget(QLabel("实时波形 (3通道)"))

        for idx, name, color in SENSOR_LABELS:
            chk = CheckBox(name)
            chk.setChecked(True)
            chk.setStyleSheet(f"color:{color}; font-weight:bold")
            # lambda 默认参数 i=idx 固定捕获当前 idx，避免闭包共享变量
            chk.toggled.connect(lambda checked, i=idx: self._on_toggle(i, checked))
            self._chk[idx] = chk
            ctrl.addWidget(chk)

        ctrl.addStretch()
        layout.addLayout(ctrl)

        # 绘图
        self._plot = pg.PlotWidget()
        self._plot.setBackground("w")
        self._plot.setLabel('left', '磁场强度', units='Gs')
        self._plot.setLabel('bottom', '时间', units='s')
        self._plot.showGrid(x=True, y=True, alpha=0.3)
        self._plot.setYRange(-10, 10, padding=0.1)

        self._curves = {}
        self._buffers: dict[int, list[float]] = {}     # E6: list 替代 numpy ring buffer
        self._times:   dict[int, list[float]] = {}

        for idx, color in SENSOR_COLORS.items():
            pen = pg.mkPen(color=color, width=1.5)
            self._curves[idx] = self._plot.plot([], [], pen=pen, name=f"SEN{idx}")
            self._buffers[idx] = []
            self._times[idx] = []

        layout.addWidget(self._plot, 1)

        # 状态行
        self._lbl_stats = QLabel("SEN1: --- Gs  |  SEN2: --- Gs  |  SEN3: --- Gs  |  滤波: 开")
        self._lbl_stats.setStyleSheet("font-family: Consolas; font-size: 11px; padding: 2px;")
        layout.addWidget(self._lbl_stats)

    def _on_toggle(self, idx: int, checked: bool):
        """单个通道可见性切换 (idx=1/2/3)"""
        if idx in self._curves:
            self._curves[idx].setVisible(checked)

    def append(self, b1: float, b2: float, b3: float,
               filter_on: bool, uptime_s: float) -> None:
        """追加数据 — 使用 wall-clock 时间，不受数据速率变化影响"""
        # 静态完整视图模式下忽略实时追加，避免 wall-clock 秒值与采样序号混用
        if self._static_mode:
            return
        data = {1: b1, 2: b2, 3: b3}
        self._append_count += 1
        self._filter_on = filter_on

        # 首个数据点：记录起始时间作为 offset
        if self._t0 is None:
            self._t0 = time.monotonic()
        current_time = time.monotonic() - self._t0

        # 阻塞复位：若时间轴回退（说明 _t0 曾被重置、X 轴残留旧语义），
        # 自动清空复位为实时模式，防止波形持续"不显示"
        ts1 = self._times[1]
        if len(ts1) >= 2 and current_time < ts1[-1] - 0.5:
            logger.warning("波形时间轴回退 %.3fs，自动复位到实时模式", ts1[-1] - current_time)
            self.clear()
            self._t0 = time.monotonic()
            current_time = 0.0

        for idx, val in data.items():
            self._times[idx].append(current_time)
            self._buffers[idx].append(val)
        # 按时间窗口淘汰旧数据：倍速回放时点率 >400/s，固定点数上限会把
        # 30 秒 X 窗口内仍在显示的数据误裁掉，波形中段缺失"显示不全"
        self._evict_old(current_time)

        # H14: 批量 setData 节流 — 每 50 点更新一次绘图，而非逐点更新
        need_redraw = (self._append_count % 50 == 0 or self._append_count < 10)
        if not need_redraw:
            # 时间兜底：扫描数据速率慢（1° 采样下 0.6s/点），点数不足 50 时
            # 纯点数节流会在 10~49 点之间约 30 秒不刷新，波形看起来"冻住/消失"。
            # 距上次重绘超 0.3s 即强制刷新，保证慢速数据逐点实时上屏。
            need_redraw = (time.monotonic() - self._last_redraw) >= self.REDRAW_INTERVAL_S
        if need_redraw:
            for idx in (1, 2, 3):
                self._curves[idx].setData(self._times[idx], self._buffers[idx])
            # X 轴滚动窗口：显式显示最近 X_WINDOW_SEC 秒，不依赖 auto-range
            # （auto-range 依赖 paint 事件触发刷新，播放/无渲染时视图可能停留在
            #   初始窗口，导致波形数据显示在视图外、看起来"不显示"）
            ts = self._times[1]
            if ts:
                last_t = ts[-1]
                win = self.X_WINDOW_SEC
                self._plot.setXRange(max(0.0, last_t - win), last_t, padding=0)
            self._last_redraw = time.monotonic()

        # 自适应 Y 轴：与 setData 同节奏，覆盖整个可见时间窗（缓冲=窗口内容）。
        # 原来只看最近 1000 点：高倍速回放下 1000 点仅 0.05 秒，窗口内的
        # 缺陷大峰会把 Y 轴顶削平，波形顶部"显示不全"
        if self._append_count % 50 == 0:
            all_vals = []
            for buf in self._buffers.values():
                all_vals.extend(buf)
            if all_vals:
                lo, hi = min(all_vals), max(all_vals)
                pad = max((hi - lo) * 0.15, 0.5)
                self._plot.setYRange(lo - pad, hi + pad, padding=0)

        # 更新统计
        self._lbl_stats.setText(
            f"SEN1: {b1: .3f} Gs  |  SEN2: {b2: .3f} Gs  |  SEN3: {b3: .3f} Gs  |  "
            f"滤波: {'开' if filter_on else '关'}"
        )

    def _evict_old(self, current_time: float):
        """裁掉滑出 X 时间窗口（30 秒）的旧数据；附带硬上限防超大数据 OOM。

        时间语义淘汰与 X 轴窗口一致：回放速度快时整段数据都在窗口内，
        不再被固定点数上限误裁；1x 真实扫描下与原 12000 点上限等价。
        """
        cutoff = current_time - self.X_WINDOW_SEC
        for idx in (1, 2, 3):
            ts = self._times[idx]
            if len(ts) >= 2 and ts[0] < cutoff:
                k = bisect.bisect_left(ts, cutoff)
                if k > 0:
                    del ts[:k]
                    del self._buffers[idx][:k]
            excess = len(ts) - self.BUFFER_HARD_CAP
            if excess > 0:
                del ts[:excess]
                del self._buffers[idx][:excess]

    def show_full(self, points, time_axis: bool = False) -> None:
        """一次性显示完整数据（导入历史数据 / 模拟结束后用）。

        不受 BUFFER_SIZE 滑动窗口限制。

        time_axis=False：X 轴用采样点序号，并自动聚焦到三通道峰值附近窗口，
                         便于放大观察缺陷双峰（导入历史数据时使用）。
        time_axis=True ：X 轴用时间(s)、覆盖全程 0~总时长，与真实扫描的时间轴
                         语义一致（模拟扫描结束后使用，完整波形仍一眼可见）。
        """
        if not points:
            return
        n = len(points)
        if time_axis:
            # 按回放基准速率把点序号换算为时间：1x 回放耗时 == 真实扫描耗时
            rate = SimulationPlayer.BASE_RATE
            xs = [i / rate for i in range(n)]
        else:
            xs = list(range(n))
        for idx in (1, 2, 3):
            vals = [getattr(p, f"b{idx}") for p in points]
            self._buffers[idx] = vals
            self._times[idx] = list(xs)   # 独立拷贝，避免三通道共享同一列表对象
            self._curves[idx].setData(xs, vals)
        self._append_count = n
        self._t0 = None  # 重置时间基准，避免后续 append 时间错乱
        self._static_mode = True  # 进入静态完整视图模式，忽略实时追加

        if time_axis:
            # 时间轴：显示全程（0 ~ 总时长）
            self._plot.setLabel('bottom', '时间', units='s')
            x0, x1 = xs[0], xs[-1]
            win_vals = []
            for idx in (1, 2, 3):
                win_vals.extend(self._buffers[idx])
        else:
            # X 轴语义切换：完整显示时用采样点序号，而非实时时间
            self._plot.setLabel('bottom', '采样点序号', units='')
            # 三通道各自峰值所在序号
            peak_idx = [0, 0, 0]
            for k, idx in enumerate((1, 2, 3)):
                buf = self._buffers[idx]
                peak_idx[k] = max(range(n), key=lambda i: abs(buf[i]))
            lo_i, hi_i = min(peak_idx), max(peak_idx)
            span = hi_i - lo_i
            # margin 兜底：峰值跨度小（甚至三峰重合）时保证窗口有足够宽度
            margin = max(int(span * 1.2), n // 50, 300)
            x0 = max(0, lo_i - margin)
            x1 = min(n - 1, hi_i + margin)
            # Y 轴基于聚焦窗口内数据，避免全局范围把缺陷峰压扁
            win_vals = []
            for idx in (1, 2, 3):
                win_vals.extend(self._buffers[idx][x0:x1 + 1])

        lo, hi = min(win_vals), max(win_vals)
        pad = max((hi - lo) * 0.15, 0.5)

        # 强制重置视图范围：禁用 auto-range 后显式设定，
        # 避免播放过程中的 setYRange / 手动缩放残留导致显示不全
        self._plot.disableAutoRange()
        self._plot.setXRange(x0, x1, padding=0.02)
        self._plot.setYRange(lo - pad, hi + pad, padding=0)

        last = points[-1]
        self._lbl_stats.setText(
            f"SEN1: {last.b1: .3f} Gs  |  SEN2: {last.b2: .3f} Gs  |  "
            f"SEN3: {last.b3: .3f} Gs  |  滤波: {'开' if self._filter_on else '关'}"
        )

    def enter_realtime(self) -> None:
        """强制切回实时滚动模式（开始扫描时调用，防止静态视图残留遮蔽实时波形）"""
        if self._static_mode:
            self.clear()

    def clear(self) -> None:
        self._static_mode = False  # 退出静态模式，恢复实时滚动
        self._append_count = 0
        self._t0 = None
        self._last_redraw = 0.0  # 复位时间兜底，清空后首个点立即重绘
        self._plot.enableAutoRange()
        self._plot.setLabel('bottom', '时间', units='s')
        for idx in (1, 2, 3):
            self._buffers[idx].clear()
            self._times[idx].clear()
            self._curves[idx].setData([], [])
