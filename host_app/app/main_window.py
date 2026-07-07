from typing import Optional
import csv
from datetime import datetime
from pathlib import Path

from PyQt6.QtWidgets import (
    QSplitter, QMessageBox, QLabel, QFileDialog,
    QWidget, QVBoxLayout, QHBoxLayout,
)
from PyQt6.QtCore import Qt, QTimer

from qfluentwidgets import (
    FluentWindow, NavigationItemPosition, FluentIcon as FIF,
    SubtitleLabel, BodyLabel, CardWidget,
)

from app.notifications import notify_error, notify_warning, notify_info
from app.communication.serial_comm import SerialComm
from app.communication.wifi_comm import WifiComm
from app.communication.base import BaseComm, CommunicationError
from app.models.data_store import DataStore
from app.panels.control_panel import ControlPanel
from app.panels.heatmap_panel import HeatmapPanel
from app.panels.analysis_panel import AnalysisPanel
from app.panels.data_analysis import DataAnalysisInterface
from app.utils.protocol import DataParser, CommandBuilder, ScanConfig, PlatformConfig, IdleData, FirmwareMessage, OverflowWarning
from app.utils.logger import logger


class _StatusWidget(QWidget):
    """自定义底部状态栏 — 替代 QStatusBar，兼容 FluentWindow。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 3, 12, 3)
        layout.setSpacing(16)

        self._msg_label = QLabel("")
        layout.addWidget(self._msg_label, 1)

        self._conn_label = QLabel("未连接")
        layout.addWidget(self._conn_label)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(lambda: self._msg_label.setText(""))

    def show_message(self, msg: str, timeout: int = 0) -> None:
        self._msg_label.setText(msg)
        if timeout > 0:
            self._timer.start(timeout)

    def set_connection_text(self, text: str) -> None:
        self._conn_label.setText(text)


class MeasurementInterface(QWidget):
    """测量控制页面 — 左栏 + 右侧上下分布布局 + 状态栏。"""

    def __init__(self, control_panel: ControlPanel, heatmap_panel: HeatmapPanel,
                 analysis_panel: AnalysisPanel, status: _StatusWidget,
                 parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("MeasurementInterface")

        # 限制左侧控制面板最小宽度
        control_panel.setMinimumWidth(240)

        # 右侧面板：上（分析面板）+ 下（热力图）
        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        v_splitter = QSplitter(Qt.Orientation.Vertical)
        v_splitter.setHandleWidth(2)
        v_splitter.addWidget(analysis_panel)
        v_splitter.addWidget(heatmap_panel)
        v_splitter.setStretchFactor(0, 35)
        v_splitter.setStretchFactor(1, 65)
        right_layout.addWidget(v_splitter)

        # 主布局：左侧控制面板 + 右侧区域
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(2)
        splitter.addWidget(control_panel)
        splitter.addWidget(right_panel)
        splitter.setStretchFactor(0, 18)
        splitter.setStretchFactor(1, 82)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(splitter, 1)
        layout.addWidget(status)


class SettingsInterface(QWidget):
    """设置页面。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("SettingsInterface")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)

        title = SubtitleLabel("应用设置")
        layout.addWidget(title)

        card = CardWidget()
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(16, 12, 16, 12)
        card_layout.setSpacing(8)
        card_layout.addWidget(SubtitleLabel("关于 CUPEC 2026"))
        about = BodyLabel(
            "CUPEC 2026 磁场测量控制台\n\n"
            "用于 CUPEC 2026 研究项目的磁场扫描与数据采集，\n"
            "支持二维修正多项式曲面拟合基线校正。"
        )
        card_layout.addWidget(about)
        layout.addWidget(card)

        layout.addStretch()


class MainWindow(FluentWindow):
    TITLE = "CUPEC 2026 — 磁场测量控制台"
    MAX_TREND_POINTS = 200

    def __init__(self) -> None:
        super().__init__()
        self._comm: Optional[BaseComm] = None
        self._data_store = DataStore(self)

        self._control_panel = ControlPanel()
        self._heatmap_panel = HeatmapPanel()
        self._analysis_panel = AnalysisPanel()
        self._data_analysis = DataAnalysisInterface()
        self._status_widget = _StatusWidget()

        self._setup_ui()
        self._connect_signals()
        self._init_comm()

        self._last_idle_values: list[float] = []

        logger.info("Application started")

    def _setup_ui(self) -> None:
        self.setWindowTitle(self.TITLE)
        self.resize(1400, 850)

        # 创建子界面
        self._measurement = MeasurementInterface(
            self._control_panel, self._heatmap_panel, self._analysis_panel,
            self._status_widget, self,
        )
        self._settings = SettingsInterface(self)

        # 添加导航项 — Windows 11 风格侧边栏
        self.addSubInterface(self._measurement, FIF.IOT, "测量控制")
        self.addSubInterface(self._data_analysis, FIF.DOCUMENT, "数据分析")
        self.addSubInterface(
            self._settings, FIF.SETTING, "设置",
            position=NavigationItemPosition.BOTTOM,
        )

        self._status_widget.show_message("就绪 — 请选择连接方式并连接设备", 5000)

    def _connect_signals(self) -> None:
        cp = self._control_panel
        cp.connect_requested.connect(self._on_connect_requested)
        cp.disconnect_requested.connect(self._on_disconnect)
        cp.refresh_devices.connect(self._on_refresh_devices)
        cp.command_send.connect(self._on_send_command)
        cp.scan_start.connect(self._on_start_scan)
        cp.scan_stop.connect(self._on_stop_scan)
        cp.config_apply.connect(self._on_apply_config)
        cp.export_requested.connect(self._on_export_csv)
        cp.defect_mode_toggled.connect(self._on_defect_mode_toggled)

        ds = self._data_store
        ds.scan_data_added.connect(self._on_scan_point_added)
        ds.scan_cleared.connect(self._heatmap_panel.clear)
        ds.scan_cleared.connect(self._analysis_panel.clear)
        ds.scan_completed.connect(self._on_scan_completed)
        ds.idle_data_updated.connect(self._on_idle_data)

        self._heatmap_panel.baseline_toggled.connect(self._on_baseline_toggled)
        self._heatmap_panel.robust_toggled.connect(self._on_robust_toggled)
        self._heatmap_panel.order_changed.connect(self._on_order_changed)

    def _init_comm(self) -> None:
        self._serial_comm = SerialComm()
        self._wifi_comm = WifiComm()
        for c in (self._serial_comm, self._wifi_comm):
            c.data_received.connect(self._on_data_received)
            c.connection_changed.connect(self._on_connection_changed)
            c.error_occurred.connect(self._on_comm_error)

        QTimer.singleShot(300, lambda: self._on_refresh_devices("serial"))

    # ── 业务逻辑 ──

    def _on_connect_requested(self, conn_type: str, params: dict) -> None:
        try:
            if self._comm is not None and self._comm.is_connected:
                self._comm.disconnect()

            if conn_type == "serial":
                self._comm = self._serial_comm
            else:
                self._comm = self._wifi_comm

            self._comm.connect(**params)
            self._status_widget.show_message(f"正在连接 {conn_type}...")
        except CommunicationError as e:
            notify_error(self, "连接失败", str(e))
            logger.error(f"Connect failed: {e}")

    def _on_disconnect(self) -> None:
        if self._comm:
            self._comm.disconnect()
            self._comm = None
        self._control_panel.set_connection_status(False)
        self._status_widget.set_connection_text("未连接")
        self._status_widget.show_message("已断开连接")

    def _on_refresh_devices(self, conn_type: str) -> None:
        if conn_type != "serial":
            return
        try:
            ports = SerialComm.list_devices()
            self._control_panel.update_serial_ports(ports)
            if ports:
                self._status_widget.show_message(f"发现 {len(ports)} 个串口", 3000)
            else:
                self._status_widget.show_message("未发现串口设备", 3000)
        except Exception as e:
            logger.error(f"List serial ports failed: {e}")

    def _on_send_command(self, cmd: str) -> None:
        if not self._comm or not self._comm.is_connected:
            notify_warning(self, "未连接", "请先连接设备")
            return
        try:
            self._comm.send(cmd)
            self._status_widget.show_message(f"已发送: {cmd}", 2000)
        except CommunicationError as e:
            notify_error(self, "发送失败", str(e))

    def _on_start_scan(self, cfg: ScanConfig) -> None:
        if not self._comm or not self._comm.is_connected:
            notify_warning(self, "未连接", "请先连接设备")
            return
        try:
            self._data_store.start_scan()
            self._control_panel.set_scanning(True)
            cmd = CommandBuilder.scan(cfg)
            self._comm.send(cmd)
            self._status_widget.show_message(
                f"扫描已启动: X={cfg.x0_mm:.0f}-{cfg.x1_mm:.0f} Y={cfg.y0_mm:.0f}-{cfg.y1_mm:.0f}mm"
            )
            logger.info(f"Scan started: {cfg}")
        except CommunicationError as e:
            notify_error(self, "扫描启动失败", str(e))

    def _on_stop_scan(self) -> None:
        if self._comm:
            try:
                self._comm.send(CommandBuilder.stop())
            except CommunicationError:
                pass
        self._data_store.stop_scan()
        self._control_panel.set_scanning(False)
        self._status_widget.show_message("扫描已终止")

    def _on_apply_config(self, cfg: PlatformConfig) -> None:
        self._data_store.update_platform_config(cfg)
        if self._comm and self._comm.is_connected:
            try:
                self._comm.send(CommandBuilder.config(cfg))
                self._status_widget.show_message(
                    f"平台配置已应用: X={cfg.x_mm} Y={cfg.y_mm} Z={cfg.z_mm}", 3000
                )
            except CommunicationError as e:
                notify_error(self, "配置失败", str(e))
        else:
            self._status_widget.show_message("未连接设备，配置仅保存在本地", 3000)

    def _on_data_received(self, line: str) -> None:
        logger.debug(f"RX: {line}")

        if DataParser.is_scan_done(line):
            self._data_store.complete_scan()
            self._control_panel.set_scanning(False)
            self._status_widget.show_message(
                f"扫描完成 — 共 {self._data_store.scan_count} 个数据点", 5000
            )
            self._refresh_heatmap()
            self._refresh_analysis()
            return

        parsed = DataParser.parse_line(line)
        if parsed is None:
            return

        if isinstance(parsed, FirmwareMessage):
            duration = 0 if parsed.level == "ERROR" else 5000
            self._status_widget.show_message(
                f"[固件] {parsed.level}: {parsed.text}", duration
            )
            logger.warning(f"FW {parsed.level}: {parsed.text}")
            return

        if isinstance(parsed, OverflowWarning):
            self._status_widget.show_message(
                f"⚠ 扫描缓冲区溢出，丢失 {parsed.count} 个数据点", 0
            )
            logger.warning(f"Scan overflow: {parsed.count} points lost")
            return

        if isinstance(parsed, IdleData):
            self._data_store.update_idle_data(parsed)
        else:
            self._data_store.add_scan_point(parsed)

    def _on_scan_point_added(self, point) -> None:
        total = self._data_store.scan_count
        if total % 20 == 0:
            self._refresh_heatmap()
            self._refresh_analysis()
            self._status_widget.show_message(f"扫描中... {total} 点")

    def _refresh_heatmap(self) -> None:
        if self._data_store.baseline_enabled:
            x, y, grid = self._data_store.get_corrected_heatmap_data()
        else:
            x, y, grid = self._data_store.get_heatmap_data()
        if grid.size > 0:
            self._heatmap_panel.update_heatmap(x, y, grid)
            self._heatmap_panel.set_fit_quality(self._data_store.baseline_quality)

    def _refresh_analysis(self) -> None:
        if self._data_store.baseline_enabled:
            stats = self._data_store.get_corrected_statistics()
        else:
            stats = self._data_store.get_statistics()
        self._analysis_panel.update_stats(stats)

        x, y, grid_raw = self._data_store.get_heatmap_data()
        if grid_raw.size > 0:
            if self._data_store.baseline_enabled:
                _, _, grid_corrected = self._data_store.get_corrected_heatmap_data()
                self._analysis_panel.update_scan_data(
                    x, y, grid_raw, grid_corrected=grid_corrected
                )
            else:
                self._analysis_panel.update_scan_data(x, y, grid_raw)

        bs = [p.b for p in self._data_store.scan_points[-self.MAX_TREND_POINTS:]]
        if bs:
            self._analysis_panel.update_trend(bs)

    def _on_scan_completed(self) -> None:
        self._refresh_heatmap()
        self._refresh_analysis()

    def _on_baseline_toggled(self, enabled: bool) -> None:
        self._data_store.baseline_enabled = enabled
        self._refresh_heatmap()
        self._refresh_analysis()
        logger.info(f"Baseline correction {'enabled' if enabled else 'disabled'} "
                    f"(order={self._data_store.baseline_order}, "
                    f"robust={self._data_store.baseline_robust})")

    def _on_robust_toggled(self, enabled: bool) -> None:
        self._data_store.baseline_robust = enabled
        if self._data_store.baseline_enabled:
            self._refresh_heatmap()
            self._refresh_analysis()
        logger.info(f"Robust fitting {'enabled' if enabled else 'disabled'}")

    def _on_order_changed(self, order: int) -> None:
        self._data_store.baseline_order = order
        if self._data_store.baseline_enabled:
            self._refresh_heatmap()
            self._refresh_analysis()
        logger.info(f"Baseline order changed to {order}")

    def _on_idle_data(self, data: IdleData) -> None:
        self._last_idle_values.append(data.field_gs)
        if len(self._last_idle_values) > self.MAX_TREND_POINTS:
            self._last_idle_values = self._last_idle_values[-self.MAX_TREND_POINTS:]
        self._status_widget.set_connection_text(
            f"磁场: {data.field_gs:.3f} Gs | 滤波: {'开' if data.filter_on else '关'} | 窗口: {data.window_size}"
        )

    def _on_connection_changed(self, connected: bool) -> None:
        self._control_panel.set_connection_status(connected)
        if connected:
            self._status_widget.set_connection_text("已连接")
            self._status_widget.show_message("设备已连接", 3000)
        else:
            self._status_widget.set_connection_text("未连接")
            self._status_widget.show_message("设备已断开", 3000)
            if self._data_store.is_scanning:
                self._on_stop_scan()
                logger.warning("Auto-stopped scan due to disconnect")

    def _on_comm_error(self, msg: str) -> None:
        self._status_widget.show_message(f"错误: {msg}", 5000)
        logger.error(f"Communication error: {msg}")

    def _on_export_csv(self) -> None:
        points = self._data_store.scan_points
        if not points:
            notify_info(self, "提示", "没有可导出的数据")
            return

        save_dir = Path.home() / "磁场数据"
        save_dir.mkdir(parents=True, exist_ok=True)
        t = datetime.now()
        default_name = f"{t.year}.{t.month:02d}.{t.day:02d}.{t.hour:02d}.{t.minute:02d}.csv"
        default_path = str(save_dir / default_name)

        path, _ = QFileDialog.getSaveFileName(
            self, "导出CSV", default_path,
            "CSV文件 (*.csv);;所有文件 (*)",
        )
        if not path:
            if not QMessageBox.question(
                self, "使用默认路径",
                "未选择保存路径，是否使用默认路径自动保存？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            ) == QMessageBox.StandardButton.Yes:
                return
            path = default_path

        try:
            corrected = self._data_store.get_corrected_point_values()
            with open(path, "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(["X(mm)", "Y(mm)", "Z(mm)", "B(Gs)", "B_corrected(Gs)"])
                for i, p in enumerate(points):
                    writer.writerow([
                        f"{p.x:.1f}", f"{p.y:.1f}", f"{p.z:.1f}",
                        f"{p.b:.3f}", f"{corrected[i]:.3f}",
                    ])
            self._status_widget.show_message(f"数据已导出: {path}", 5000)
            logger.info(f"Data exported: {path} ({len(points)} points)")
        except Exception as e:
            notify_error(self, "导出失败", str(e))
            logger.error(f"Export failed: {e}")

    def _on_defect_mode_toggled(self, enabled: bool) -> None:
        if not self._comm or not self._comm.is_connected:
            return
        try:
            cmd = CommandBuilder.defect_mode(enabled)
            self._comm.send(cmd)
            mode = "ON" if enabled else "OFF"
            self._status_widget.show_message(f"暗伤模式: {mode}", 3000)
            logger.info(f"Defect mode {mode}")
        except CommunicationError as e:
            notify_error(self, "发送失败", str(e))

    def closeEvent(self, event) -> None:
        if self._comm and self._comm.is_connected:
            try:
                self._comm.send(CommandBuilder.stop())
            except Exception:
                pass
            self._comm.disconnect()
        logger.info("Application closed")
        super().closeEvent(event)
