from typing import Optional
import csv
from datetime import datetime
from pathlib import Path

from PyQt6.QtWidgets import (
    QMainWindow, QSplitter, QMessageBox,
    QStatusBar, QLabel, QFileDialog,
)
from PyQt6.QtCore import Qt, QTimer

from app.communication.serial_comm import SerialComm
from app.communication.wifi_comm import WifiComm
from app.communication.base import BaseComm, CommunicationError
from app.models.data_store import DataStore
from app.panels.control_panel import ControlPanel
from app.panels.heatmap_panel import HeatmapPanel
from app.panels.analysis_panel import AnalysisPanel
from app.utils.protocol import DataParser, CommandBuilder, ScanConfig, PlatformConfig, IdleData
from app.utils.logger import logger


class MainWindow(QMainWindow):
    TITLE = "CUPEC 2026 — 磁场测量控制台"

    def __init__(self) -> None:
        super().__init__()
        self._comm: Optional[BaseComm] = None
        self._data_store = DataStore(self)
        self._setup_ui()
        self._connect_signals()
        self._init_comm()

        self._last_idle_values: list[float] = []
        self._max_trend_points = 200

        logger.info("Application started")
        self._status_bar.showMessage("就绪 — 请选择连接方式并连接设备", 5000)

    def _setup_ui(self) -> None:
        self.setWindowTitle(self.TITLE)
        self.setMinimumSize(1200, 750)
        self.resize(1400, 850)

        self.setStyleSheet("""
            QMainWindow { background: #f5f5f5; }
            QGroupBox {
                border: 1px solid #ddd; border-radius: 6px;
                margin-top: 12px; padding-top: 8px;
                background: white;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                subcontrol-position: top left;
                padding: 2px 8px;
            }
            QComboBox, QDoubleSpinBox, QSpinBox {
                padding: 3px 6px; border: 1px solid #ccc;
                border-radius: 3px; background: white;
            }
            QComboBox:focus, QDoubleSpinBox:focus, QSpinBox:focus {
                border-color: #2196F3;
            }
            QPushButton {
                padding: 5px 12px; border: 1px solid #ccc;
                border-radius: 4px; background: #fafafa;
            }
            QPushButton:hover {
                background: #e3e3e3;
            }
            QPushButton:disabled {
                background: #f0f0f0; color: #aaa;
            }
            QTabWidget::pane {
                border: 1px solid #ddd; border-radius: 4px;
                background: white;
            }
            QTabBar::tab {
                padding: 6px 16px;
                border: 1px solid #ddd;
                border-bottom: none;
                border-top-left-radius: 4px;
                border-top-right-radius: 4px;
                background: #f0f0f0;
            }
            QTabBar::tab:selected {
                background: white; font-weight: bold;
            }
            QSplitter::handle {
                background: #ddd; width: 2px;
            }
        """)

        self._splitter = QSplitter(Qt.Orientation.Horizontal)
        self._splitter.setHandleWidth(2)

        self._control_panel = ControlPanel()
        self._heatmap_panel = HeatmapPanel()
        self._analysis_panel = AnalysisPanel()

        self._splitter.addWidget(self._control_panel)
        self._splitter.addWidget(self._heatmap_panel)
        self._splitter.addWidget(self._analysis_panel)

        self._splitter.setStretchFactor(0, 25)
        self._splitter.setStretchFactor(1, 45)
        self._splitter.setStretchFactor(2, 30)

        self.setCentralWidget(self._splitter)

        self._status_bar = QStatusBar()
        self._status_label = QLabel("未连接")
        self._status_bar.addPermanentWidget(self._status_label)
        self.setStatusBar(self._status_bar)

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

        ds = self._data_store
        ds.scan_data_added.connect(self._on_scan_point_added)
        ds.scan_cleared.connect(self._heatmap_panel.clear)
        ds.scan_cleared.connect(self._analysis_panel.clear)
        ds.scan_completed.connect(self._on_scan_completed)
        ds.idle_data_updated.connect(self._on_idle_data)

        self._heatmap_panel.baseline_toggled.connect(self._on_baseline_toggled)

    def _init_comm(self) -> None:
        self._serial_comm = SerialComm()
        self._wifi_comm = WifiComm()
        for c in (self._serial_comm, self._wifi_comm):
            c.data_received.connect(self._on_data_received)
            c.connection_changed.connect(self._on_connection_changed)
            c.error_occurred.connect(self._on_comm_error)

        QTimer.singleShot(300, lambda: self._on_refresh_devices("serial"))

    def _on_connect_requested(self, conn_type: str, params: dict) -> None:
        try:
            if self._comm is not None and self._comm.is_connected:
                self._comm.disconnect()

            if conn_type == "serial":
                self._comm = self._serial_comm
            else:
                self._comm = self._wifi_comm

            self._comm.connect(**params)
            self._status_bar.showMessage(f"正在连接 {conn_type}...")
        except CommunicationError as e:
            QMessageBox.critical(self, "连接失败", str(e))
            logger.error(f"Connect failed: {e}")

    def _on_disconnect(self) -> None:
        if self._comm:
            self._comm.disconnect()
            self._comm = None
        self._control_panel.set_connection_status(False)
        self._status_label.setText("未连接")
        self._status_bar.showMessage("已断开连接")

    def _on_refresh_devices(self, conn_type: str) -> None:
        try:
            ports = SerialComm.list_devices()
            self._control_panel.update_serial_ports(ports)
            if ports:
                self._status_bar.showMessage(f"发现 {len(ports)} 个串口", 3000)
            else:
                self._status_bar.showMessage("未发现串口设备", 3000)
        except Exception as e:
            logger.error(f"List serial ports failed: {e}")

    def _on_send_command(self, cmd: str) -> None:
        if not self._comm or not self._comm.is_connected:
            QMessageBox.warning(self, "未连接", "请先连接设备")
            return
        try:
            self._comm.send(cmd)
            self._status_bar.showMessage(f"已发送: {cmd}", 2000)
        except CommunicationError as e:
            QMessageBox.critical(self, "发送失败", str(e))

    def _on_start_scan(self, cfg: ScanConfig) -> None:
        if not self._comm or not self._comm.is_connected:
            QMessageBox.warning(self, "未连接", "请先连接设备")
            return
        try:
            self._data_store.start_scan()
            self._control_panel.set_scanning(True)
            cmd = CommandBuilder.scan(cfg)
            self._comm.send(cmd)
            self._status_bar.showMessage(
                f"扫描已启动: X={cfg.x0_mm:.0f}-{cfg.x1_mm:.0f} Y={cfg.y0_mm:.0f}-{cfg.y1_mm:.0f}mm"
            )
            logger.info(f"Scan started: {cfg}")
        except CommunicationError as e:
            QMessageBox.critical(self, "启动失败", str(e))

    def _on_stop_scan(self) -> None:
        if self._comm:
            try:
                self._comm.send(CommandBuilder.stop())
            except CommunicationError:
                pass
        self._data_store.stop_scan()
        self._control_panel.set_scanning(False)
        self._status_bar.showMessage("扫描已终止")

    def _on_apply_config(self, cfg: PlatformConfig) -> None:
        self._data_store.update_platform_config(cfg)
        if self._comm and self._comm.is_connected:
            try:
                self._comm.send(CommandBuilder.config(cfg))
                self._status_bar.showMessage(f"平台配置已应用: X={cfg.x_mm} Y={cfg.y_mm} Z={cfg.z_mm}", 3000)
            except CommunicationError as e:
                QMessageBox.critical(self, "配置失败", str(e))
        else:
            self._status_bar.showMessage("未连接设备，配置仅保存在本地", 3000)

    def _on_data_received(self, line: str) -> None:
        logger.debug(f"RX: {line}")

        if DataParser.is_scan_done(line):
            self._data_store.complete_scan()
            self._control_panel.set_scanning(False)
            self._status_bar.showMessage(
                f"扫描完成 — 共 {self._data_store.scan_count} 个数据点", 5000
            )
            self._refresh_heatmap()
            self._refresh_analysis()
            return

        parsed = DataParser.parse_line(line)
        if parsed is None:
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
            self._status_bar.showMessage(f"扫描中... {total} 点")

    def _refresh_heatmap(self) -> None:
        if self._data_store.baseline_enabled:
            x, y, grid = self._data_store.get_corrected_heatmap_data()
        else:
            x, y, grid = self._data_store.get_heatmap_data()
        if grid.size > 0:
            self._heatmap_panel.update_heatmap(x, y, grid)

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

        bs = [p.b for p in self._data_store.scan_points[-self._max_trend_points:]]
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
                    f"(order={self._data_store.baseline_order})")

    def _on_idle_data(self, data: IdleData) -> None:
        self._last_idle_values.append(data.field_gs)
        if len(self._last_idle_values) > self._max_trend_points:
            self._last_idle_values = self._last_idle_values[-self._max_trend_points:]
        self._status_label.setText(
            f"磁场: {data.field_gs:.3f} Gs | 滤波: {'开' if data.filter_on else '关'}"
        )

    def _on_connection_changed(self, connected: bool) -> None:
        self._control_panel.set_connection_status(connected)
        if connected:
            self._status_label.setText("已连接")
            self._status_bar.showMessage("设备已连接", 3000)
        else:
            self._status_label.setText("未连接")
            self._status_bar.showMessage("设备已断开", 3000)
            # 断连时若正在扫描，立即通过其他可用通道发送 stop
            if self._data_store.is_scanning:
                self._on_stop_scan()
                logger.warning("Auto-stopped scan due to disconnect")

    def _on_comm_error(self, msg: str) -> None:
        self._status_bar.showMessage(f"错误: {msg}", 5000)
        logger.error(f"Communication error: {msg}")

    def _on_export_csv(self) -> None:
        points = self._data_store.scan_points
        if not points:
            QMessageBox.information(self, "提示", "没有可导出的数据")
            return

        save_dir = Path.home() / "磁场数据"
        save_dir.mkdir(parents=True, exist_ok=True)
        t = datetime.now()
        default_name = f"{t.year}.{t.month}.{t.day}.{t.hour:02d}.{t.minute:02d}.csv"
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
            with open(path, "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(["X(mm)", "Y(mm)", "Z(mm)", "B(Gs)"])
                for p in points:
                    writer.writerow([f"{p.x:.1f}", f"{p.y:.1f}", f"{p.z:.1f}", f"{p.b:.3f}"])
            self._status_bar.showMessage(f"数据已导出: {path}", 5000)
            logger.info(f"Data exported: {path} ({len(points)} points)")
        except Exception as e:
            QMessageBox.critical(self, "导出失败", str(e))
            logger.error(f"Export failed: {e}")

    def closeEvent(self, event) -> None:
        if self._comm and self._comm.is_connected:
            try:
                self._comm.send(CommandBuilder.stop())
            except Exception:
                pass
            self._comm.disconnect()
        logger.info("Application closed")
        event.accept()
