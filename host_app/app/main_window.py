"""主窗口：布局 + 数据路由"""

from PyQt6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout,
    QTabWidget, QSplitter, QMenuBar, QMenu, QFileDialog,
    QStatusBar, QMessageBox
)
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QAction, QColor

from app.panels.control_panel import ControlPanel
from app.panels.waveform_panel import WaveformPanel
from app.panels.heatmap_panel import HeatmapPanel
from app.panels.polar_panel import PolarPanel
from app.panels.analysis_panel import AnalysisPanel
from app.communication.serial_comm import SerialComm
from app.communication.wifi_comm import WifiComm
from app.communication.base import BaseComm, CommunicationError
from app.models.data_store import DataStore
from app.utils.protocol import DataParser


class MainWindow(QMainWindow):

    WINDOW_TITLE = "CUPEC 2026 - 3通道 TMR 磁场扫描上位机"

    # 深色 QSS
    QSS_DARK = """
    QMainWindow, QWidget { background-color: #1a1a2e; color: #e0e0e0; }
    QGroupBox { border: 1px solid #3a3a5c; border-radius: 4px; margin-top: 8px; padding-top: 12px; font-weight: bold; }
    QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; color: #a0a0c0; }
    QPushButton { background-color: #2a2a4a; border: 1px solid #4a4a6a; border-radius: 3px; padding: 4px 12px; min-height: 22px; }
    QPushButton:hover { background-color: #3a3a5a; }
    QPushButton:pressed { background-color: #1a1a3a; }
    QComboBox, QSpinBox, QDoubleSpinBox { background-color: #2a2a4a; border: 1px solid #4a4a6a; border-radius: 3px; padding: 2px 6px; min-height: 20px; }
    QComboBox::drop-down { border: none; }
    QComboBox QAbstractItemView { background-color: #2a2a4a; selection-background-color: #4a4a7a; }
    QCheckBox { spacing: 4px; }
    QTabWidget::pane { border: 1px solid #3a3a5c; background-color: #1a1a2e; }
    QTabBar::tab { background-color: #2a2a4a; border: 1px solid #3a3a5c; padding: 4px 12px; margin-right: 2px; border-top-left-radius: 3px; border-top-right-radius: 3px; }
    QTabBar::tab:selected { background-color: #1a1a2e; border-bottom-color: #1a1a2e; }
    QStatusBar { background-color: #2a2a4a; color: #a0a0c0; }
    QMenuBar { background-color: #2a2a4a; color: #e0e0e0; }
    QMenuBar::item:selected { background-color: #4a4a7a; }
    QMenu { background-color: #2a2a4a; color: #e0e0e0; border: 1px solid #4a4a6a; }
    QMenu::item:selected { background-color: #4a4a7a; }
    QScrollBar:vertical { background: #2a2a4a; width: 10px; }
    QScrollBar::handle:vertical { background: #4a4a6a; border-radius: 4px; min-height: 20px; }
    QLabel { color: #e0e0e0; }
    """

    # 浅色 QSS
    QSS_LIGHT = """
    QMainWindow, QWidget { background-color: #f5f5f5; color: #2a2a2a; }
    QGroupBox { border: 1px solid #c0c0c0; border-radius: 4px; margin-top: 8px; padding-top: 12px; font-weight: bold; }
    QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; color: #505050; }
    QPushButton { background-color: #e0e0e0; border: 1px solid #b0b0b0; border-radius: 3px; padding: 4px 12px; min-height: 22px; }
    QPushButton:hover { background-color: #d0d0d0; }
    QPushButton:pressed { background-color: #c0c0c0; }
    QComboBox, QSpinBox, QDoubleSpinBox { background-color: #ffffff; border: 1px solid #b0b0b0; border-radius: 3px; padding: 2px 6px; min-height: 20px; }
    QComboBox::drop-down { border: none; }
    QComboBox QAbstractItemView { background-color: #ffffff; selection-background-color: #c0d0ff; }
    QCheckBox { spacing: 4px; }
    QTabWidget::pane { border: 1px solid #c0c0c0; background-color: #f5f5f5; }
    QTabBar::tab { background-color: #e0e0e0; border: 1px solid #c0c0c0; padding: 4px 12px; margin-right: 2px; border-top-left-radius: 3px; border-top-right-radius: 3px; }
    QTabBar::tab:selected { background-color: #f5f5f5; border-bottom-color: #f5f5f5; }
    QStatusBar { background-color: #e0e0e0; color: #505050; }
    QMenuBar { background-color: #e0e0e0; color: #2a2a2a; }
    QMenuBar::item:selected { background-color: #c0d0ff; }
    QMenu { background-color: #ffffff; color: #2a2a2a; border: 1px solid #c0c0c0; }
    QMenu::item:selected { background-color: #c0d0ff; }
    QScrollBar:vertical { background: #e0e0e0; width: 10px; }
    QScrollBar::handle:vertical { background: #b0b0b0; border-radius: 4px; min-height: 20px; }
    QLabel { color: #2a2a2a; }
    """

    def __init__(self):
        super().__init__()
        self.setWindowTitle(self.WINDOW_TITLE)
        self.resize(1600, 900)
        self._theme_dark = True  # 默认深色

        # 核心组件
        self._store = DataStore()
        self._parser = DataParser()

        # 通信模块
        self._serial = SerialComm(self)
        self._wifi = WifiComm(self)
        self._active_comm: BaseComm | None = None

        # 扫描状态
        self._scanning = False

        # 热力图刷新定时器 (扫描中每 500ms)
        self._hm_timer = QTimer(self)
        self._hm_timer.setInterval(500)
        self._hm_timer.timeout.connect(self._on_hm_tick)

        self._build_ui()
        self._build_menu()
        self._wire_signals()

    # ── UI ──

    def _build_ui(self):
        cw = QWidget()
        self.setCentralWidget(cw)
        root = QHBoxLayout(cw)
        root.setContentsMargins(4, 4, 4, 4)

        # 左侧：控制面板
        self._ctrl = ControlPanel()
        root.addWidget(self._ctrl)

        # 中间：波形 + (热力图/极坐标 Tab)
        mid = QVBoxLayout()

        self._waveform = WaveformPanel()
        mid.addWidget(self._waveform, 2)

        self._tab_plots = QTabWidget()
        self._heatmap = HeatmapPanel()
        self._polar = PolarPanel()
        self._tab_plots.addTab(self._heatmap, "热力图")
        self._tab_plots.addTab(self._polar, "极坐标")
        mid.addWidget(self._tab_plots, 3)

        root.addLayout(mid, 3)

        # 右侧：分析面板
        splitter_right = QSplitter(Qt.Orientation.Vertical)
        self._analysis = AnalysisPanel()
        self._analysis.set_request_callback(self._on_section_request)
        splitter_right.addWidget(self._analysis)
        root.addWidget(splitter_right, 1)

        # 状态栏
        self._status = QStatusBar()
        self.setStatusBar(self._status)
        self._status.showMessage("就绪 - 请连接设备")

    def _build_menu(self):
        mb = self.menuBar()

        # 文件
        fm = mb.addMenu("文件")
        act_export = QAction("导出 CSV", self)
        act_export.triggered.connect(self._on_export)
        fm.addAction(act_export)
        fm.addSeparator()
        act_exit = QAction("退出", self)
        act_exit.triggered.connect(self.close)
        fm.addAction(act_exit)

        # 视图
        vm = mb.addMenu("视图")
        self._act_theme = QAction("浅色模式", self)
        self._act_theme.triggered.connect(self._on_toggle_theme)
        vm.addAction(self._act_theme)
        vm.addSeparator()
        act_clear = QAction("清除图表", self)
        act_clear.triggered.connect(self._on_clear)
        vm.addAction(act_clear)

    # ── 信号 ──

    def _wire_signals(self):
        # 控制面板
        self._ctrl.sig_serial_connect.connect(self._on_serial_connect)
        self._ctrl.sig_serial_disconnect.connect(self._on_serial_disconnect)
        self._ctrl.sig_wifi_connect.connect(self._on_wifi_connect)
        self._ctrl.sig_wifi_disconnect.connect(self._on_wifi_disconnect)
        self._ctrl.sig_send_command.connect(self._on_send_command)

        # 串口
        self._serial.data_received.connect(self._on_data)
        self._serial.connection_changed.connect(lambda v: self._on_conn_changed('serial', v))
        self._serial.error_occurred.connect(self._on_error)

        # WiFi
        self._wifi.data_received.connect(self._on_data)
        self._wifi.connection_changed.connect(lambda v: self._on_conn_changed('wifi', v))
        self._wifi.error_occurred.connect(self._on_error)

    # ── 连接处理 ──

    def _on_serial_connect(self, port):
        try:
            self._serial.connect(port=port)
            self._active_comm = self._serial
        except CommunicationError as e:
            QMessageBox.warning(self, "串口连接失败", str(e))

    def _on_serial_disconnect(self):
        self._serial.disconnect()
        self._active_comm = None
        self._ctrl.set_connection_state('serial', False)

    def _on_wifi_connect(self, host, port):
        try:
            self._wifi.connect(host=host, port=port)
            self._active_comm = self._wifi
        except CommunicationError as e:
            QMessageBox.warning(self, "WiFi连接失败", str(e))

    def _on_wifi_disconnect(self):
        self._wifi.disconnect()
        self._active_comm = None
        self._ctrl.set_connection_state('wifi', False)

    def _on_conn_changed(self, conn_type, connected):
        self._ctrl.set_connection_state(conn_type, connected)
        if connected and conn_type == 'serial':
            self._status.showMessage(f"串口已连接 - 等待设备启动...")
        elif connected and conn_type == 'wifi':
            self._status.showMessage(f"WiFi已连接")
        else:
            self._status.showMessage("已断开")

    def _on_refresh_ports(self):
        ports = SerialComm.list_devices()
        self._ctrl.set_ports(ports)

    def _on_send_command(self, cmd):
        if not self._active_comm:
            QMessageBox.warning(self, "未连接", "请先连接串口或WiFi")
            return
        try:
            self._active_comm.send(cmd)
        except CommunicationError as e:
            self._status.showMessage(f"发送失败: {e}")
            QMessageBox.warning(self, "发送失败", str(e))

    def _on_error(self, msg):
        self._status.showMessage(f"错误: {msg}")

    # ── 数据解析与路由 ──

    def _on_data(self, line: str):
        result = self._parser.parse_line(line)
        if result is None:
            return

        typ, data = result

        if typ == 'boot_ready':
            self._status.showMessage("设备就绪 - System ready")
            self._store.clear_scan()
            self._on_clear()
            return

        elif typ == 'idle':
            self._store.add_idle(data)
            self._waveform.append(data.b1, data.b2, data.b3, data.filter_on, data.uptime_s)
            self._ctrl.set_filter_state(data.filter_on)

            if self._scanning:
                self._scanning = False
                self._hm_timer.stop()
                self._scan_complete()

        elif typ == 'scan':
            self._scanning = True
            self._store.add_scan_point(data)
            self._polar.add_point(data)
            if not self._hm_timer.isActive():
                self._hm_timer.start()

        elif typ == 'status':
            self._ctrl.set_scan_progress(data.scan_progress_pct, data.running)
            self._status.showMessage(
                f"{'扫描中' if data.running else '空闲'} "
                f"L={data.screw_mm:.1f}mm R={data.rotary_deg:.1f}deg "
                f"进度={data.scan_progress_pct}%"
            )

    def _on_hm_tick(self):
        """热力图定时刷新"""
        if not self._scanning:
            return
        sidx = self._heatmap.current_sensor
        b_mean, ang_vals, screw_vals, _, _ = self._store.get_heatmap_grid(sidx)
        if b_mean is not None:
            self._heatmap.update_heatmap(screw_vals, ang_vals, b_mean)

    def _scan_complete(self):
        """扫描结束"""
        self._hm_timer.stop()
        self._status.showMessage(f"扫描完成 - 共 {len(self._store._scan_data)} 个采样点")

        # 更新热力图
        sidx = self._heatmap.current_sensor
        b_mean, ang_vals, screw_vals, _, _ = self._store.get_heatmap_grid(sidx)
        if b_mean is not None:
            self._heatmap.update_heatmap(screw_vals, ang_vals, b_mean)

        # 更新极坐标图 (完整数据)
        self._polar.set_scan_data(self._store._scan_data)

        # 更新统计（分析面板根据传感器选择器自行切换）
        self._analysis.update_scan_data(self._store._scan_data)

        self._ctrl.set_scan_progress(100, False)

    # ── 分析请求 ──

    def _on_section_request(self, sensor_idx, screw_target):
        """用户选择截面丝杆位置 → 发送 move_to 命令"""
        self._on_send_command({"cmd": "move_to", "x": screw_target})

    # ── 菜单操作 ──

    def _on_export(self):
        arr = self._store.get_scan_numpy()
        if arr.size == 0:
            QMessageBox.information(self, "无数据", "暂无扫描数据可导出")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出CSV", "scan_data.csv", "CSV (*.csv)")
        if not path:
            return
        import numpy as np
        hdr = "angle,b1(Gs),b2(Gs),b3(Gs),screw_mm"
        np.savetxt(path, arr, delimiter=",", header=hdr, comments="", fmt="%.3f")
        self._status.showMessage(f"已导出: {path}")

    def _on_clear(self):
        self._store.clear_scan()
        self._scanning = False
        self._hm_timer.stop()
        self._waveform.clear()
        self._heatmap.clear()
        self._polar.clear()
        self._analysis.clear()
        self._ctrl.set_scan_progress(0, False)
        self._status.showMessage("已清除")

    def _on_toggle_theme(self):
        """切换深浅色主题"""
        self._theme_dark = not self._theme_dark
        if self._theme_dark:
            self.setStyleSheet(self.QSS_DARK)
            self._act_theme.setText("浅色模式")
        else:
            self.setStyleSheet(self.QSS_LIGHT)
            self._act_theme.setText("深色模式")
        self._polar.set_dark_theme(self._theme_dark)

    # ── 生命周期 ──

    def closeEvent(self, event):
        self._serial.disconnect()
        self._wifi.disconnect()
        self._hm_timer.stop()
        event.accept()
