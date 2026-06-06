from typing import Optional

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGroupBox, QLabel,
    QPushButton, QComboBox, QDoubleSpinBox, QSpinBox,
    QRadioButton, QButtonGroup, QTabWidget, QGridLayout,
    QFrame, QMessageBox, QFileDialog, QCheckBox,
)
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QFont, QIcon

from app.utils.protocol import CommandBuilder, ScanConfig, PlatformConfig
from app.utils.logger import logger


class ControlPanel(QWidget):
    connect_requested = pyqtSignal(str, dict)
    disconnect_requested = pyqtSignal()
    refresh_devices = pyqtSignal(str)
    command_send = pyqtSignal(str)
    scan_start = pyqtSignal(ScanConfig)
    scan_stop = pyqtSignal()
    config_apply = pyqtSignal(PlatformConfig)
    export_requested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        layout.addWidget(self._create_connection_group())
        layout.addWidget(self._create_motor_group())
        layout.addWidget(self._create_scan_group())
        layout.addWidget(self._create_config_group())
        layout.addWidget(self._create_export_group())
        layout.addStretch()

    def _create_connection_group(self) -> QGroupBox:
        g = QGroupBox("设备连接")
        g.setFont(self._section_font())
        layout = QVBoxLayout(g)
        layout.setSpacing(6)

        self._conn_tabs = QTabWidget()
        self._conn_tabs.addTab(self._create_serial_tab(), "串口")
        self._conn_tabs.addTab(self._create_ble_tab(), "蓝牙")
        layout.addWidget(self._conn_tabs)

        self._status_label = QLabel("未连接")
        self._status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status_label.setStyleSheet(
            "color: #999; font-weight: bold; padding: 4px;"
            "border: 1px solid #ddd; border-radius: 4px; background: #f8f8f8;"
        )
        layout.addWidget(self._status_label)

        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(6)

        self._connect_btn = QPushButton("连接")
        self._connect_btn.setStyleSheet(self._btn_style("#4CAF50"))
        self._connect_btn.clicked.connect(self._on_connect)
        btn_layout.addWidget(self._connect_btn)

        self._disconnect_btn = QPushButton("断开")
        self._disconnect_btn.setEnabled(False)
        self._disconnect_btn.setStyleSheet(self._btn_style("#f44336"))
        self._disconnect_btn.clicked.connect(self._on_disconnect)
        btn_layout.addWidget(self._disconnect_btn)

        layout.addLayout(btn_layout)
        return g

    def _create_serial_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(4, 4, 4, 4)

        port_layout = QHBoxLayout()
        self._serial_port_combo = QComboBox()
        self._serial_port_combo.setEditable(True)
        self._serial_port_combo.setPlaceholderText("选择串口...")
        port_layout.addWidget(self._serial_port_combo, 1)

        refresh_btn = QPushButton("刷新")
        refresh_btn.clicked.connect(lambda: self.refresh_devices.emit("serial"))
        port_layout.addWidget(refresh_btn)
        layout.addLayout(port_layout)

        baud_layout = QHBoxLayout()
        baud_layout.addWidget(QLabel("波特率:"))
        self._baud_combo = QComboBox()
        self._baud_combo.addItems(["115200", "9600", "57600", "230400"])
        self._baud_combo.setCurrentText("115200")
        baud_layout.addWidget(self._baud_combo, 1)
        layout.addLayout(baud_layout)

        return w

    def _create_ble_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(4, 4, 4, 4)

        self._ble_device_combo = QComboBox()
        self._ble_device_combo.setPlaceholderText("搜索蓝牙设备...")
        layout.addWidget(self._ble_device_combo)

        refresh_btn = QPushButton("扫描设备")
        refresh_btn.clicked.connect(lambda: self.refresh_devices.emit("ble"))
        layout.addWidget(refresh_btn)

        return w

    def _create_motor_group(self) -> QGroupBox:
        g = QGroupBox("电机控制")
        g.setFont(self._section_font())
        layout = QVBoxLayout(g)
        layout.setSpacing(4)

        btn_row = QHBoxLayout()
        home_btn = QPushButton("归零")
        home_btn.clicked.connect(lambda: self.command_send.emit(CommandBuilder.home()))
        stop_btn = QPushButton("停止")
        stop_btn.setStyleSheet(self._btn_style("#ff9800"))
        stop_btn.clicked.connect(lambda: self.command_send.emit(CommandBuilder.stop()))
        btn_row.addWidget(home_btn)
        btn_row.addWidget(stop_btn)
        layout.addLayout(btn_row)

        grid = QGridLayout()
        grid.setSpacing(3)
        headers = ["轴", "位移(mm)", "速度(Hz)"]
        for i, h in enumerate(headers):
            lb = QLabel(h)
            lb.setStyleSheet("color: #666; font-weight: bold;")
            grid.addWidget(lb, 0, i)

        self._move_spins = {}
        for row, axis in enumerate(["x", "y", "z"], 1):
            label = QLabel(axis.upper())
            label.setStyleSheet("font-weight: bold; color: #1976D2;")
            grid.addWidget(label, row, 0)

            dist = QDoubleSpinBox()
            dist.setRange(-999, 999)
            dist.setDecimals(2)
            dist.setSingleStep(0.01)
            dist.setValue(0)
            if axis == "z":
                dist.setValue(0)
            self._move_spins[axis] = dist
            grid.addWidget(dist, row, 1)

        self._move_speed = QDoubleSpinBox()
        self._move_speed.setRange(10, 20000)
        self._move_speed.setDecimals(0)
        self._move_speed.setValue(1000)
        grid.addWidget(self._move_speed, 1, 2, 3, 1)

        layout.addLayout(grid)

        move_btn = QPushButton("移动")
        move_btn.setStyleSheet(self._btn_style("#2196F3"))
        move_btn.clicked.connect(self._on_move)
        layout.addWidget(move_btn)

        self._decel_check = QCheckBox("方向切换降速")
        self._decel_check.setChecked(False)
        self._decel_check.toggled.connect(self._on_decel_toggle)
        layout.addWidget(self._decel_check)

        return g

    def _create_scan_group(self) -> QGroupBox:
        g = QGroupBox("扫描控制")
        g.setFont(self._section_font())
        layout = QVBoxLayout(g)
        layout.setSpacing(4)

        type_layout = QHBoxLayout()
        self._scan_type_group = QButtonGroup(self)
        self._point_radio = QRadioButton("点扫描")
        self._line_radio = QRadioButton("线扫描")
        self._point_radio.setChecked(True)
        self._scan_type_group.addButton(self._point_radio, 0)
        self._scan_type_group.addButton(self._line_radio, 1)
        type_layout.addWidget(self._point_radio)
        type_layout.addWidget(self._line_radio)
        layout.addLayout(type_layout)

        grid = QGridLayout()
        grid.setSpacing(3)

        def _add_spin(label, key, default, vmin, vmax, row, col, is_int=False):
            lb = QLabel(label)
            lb.setStyleSheet("color: #555;")
            grid.addWidget(lb, row, col)
            sp = QDoubleSpinBox()
            sp.setRange(vmin, vmax)
            sp.setDecimals(0 if is_int else 2)
            sp.setSingleStep(100 if is_int else 0.01)
            sp.setValue(default)
            self._scan_spins[key] = sp
            grid.addWidget(sp, row, col + 1)

        self._scan_spins = {}
        # Row 0: X    Row 1: Y    Row 2: Z + 速度
        _add_spin("X起点(mm)",    "x0",   0.0,   0.0,  999.0,  0, 0)
        _add_spin("X终点(mm)",    "x1", 100.0,   0.01, 999.0,  0, 2)
        _add_spin("X分辨率(mm)",  "resx",  0.1,  0.01,  10.0,  0, 4)
        _add_spin("Y起点(mm)",    "y0",   0.0,   0.0,  999.0,  1, 0)
        _add_spin("Y终点(mm)",    "y1", 100.0,   0.01, 999.0,  1, 2)
        _add_spin("Y分辨率(mm)",  "resy",  0.1,  0.01,  10.0,  1, 4)
        _add_spin("Z位置(mm)",    "z",     0.0,  0.0,  999.0,  2, 0)
        _add_spin("速度(Hz)",     "speed", 1000, 10,  20000,  2, 2, is_int=True)
        layout.addLayout(grid)

        btn_row = QHBoxLayout()
        self._start_scan_btn = QPushButton("开始扫描")
        self._start_scan_btn.setStyleSheet(self._btn_style("#4CAF50"))
        self._start_scan_btn.clicked.connect(self._on_start_scan)
        btn_row.addWidget(self._start_scan_btn)

        self._stop_scan_btn = QPushButton("终止扫描")
        self._stop_scan_btn.setEnabled(False)
        self._stop_scan_btn.setStyleSheet(self._btn_style("#f44336"))
        self._stop_scan_btn.clicked.connect(self._on_stop_scan)
        btn_row.addWidget(self._stop_scan_btn)

        layout.addLayout(btn_row)
        return g

    def _create_config_group(self) -> QGroupBox:
        g = QGroupBox("平台配置")
        g.setFont(self._section_font())
        layout = QVBoxLayout(g)
        layout.setSpacing(4)

        grid = QGridLayout()
        grid.setSpacing(3)
        self._config_spins = {}
        for i, axis in enumerate(["x", "y", "z"]):
            lb = QLabel(f"{axis.upper()}行程(mm)")
            lb.setStyleSheet("color: #555;")
            grid.addWidget(lb, 0, i * 2)
            sp = QDoubleSpinBox()
            sp.setRange(1, 9999)
            sp.setDecimals(1)
            defaults = {"x": 100.0, "y": 100.0, "z": 186.0}
            sp.setValue(defaults[axis])
            self._config_spins[axis] = sp
            grid.addWidget(sp, 0, i * 2 + 1)
        layout.addLayout(grid)

        apply_btn = QPushButton("应用配置")
        apply_btn.clicked.connect(self._on_apply_config)
        layout.addWidget(apply_btn)

        return g

    def _create_export_group(self) -> QGroupBox:
        g = QGroupBox("数据导出")
        g.setFont(self._section_font())
        layout = QVBoxLayout(g)
        layout.setSpacing(4)

        export_btn = QPushButton("导出CSV")
        export_btn.clicked.connect(self._on_export)
        layout.addWidget(export_btn)

        return g

    def _on_connect(self) -> None:
        tab_idx = self._conn_tabs.currentIndex()
        if tab_idx == 0:
            port = self._serial_port_combo.currentText().strip()
            if not port:
                QMessageBox.warning(self, "错误", "请选择串口")
                return
            baud = int(self._baud_combo.currentText())
            self.connect_requested.emit("serial", {"port": port, "baud": baud})
        else:
            device_text = self._ble_device_combo.currentText()
            if not device_text:
                QMessageBox.warning(self, "错误", "请先扫描并选择蓝牙设备")
                return
            address = self._ble_device_combo.currentData()
            if not address:
                address = device_text
            self.connect_requested.emit("ble", {"address": address})

    def _on_disconnect(self) -> None:
        self.disconnect_requested.emit()

    def _on_move(self) -> None:
        args = {}
        for axis in ("x", "y", "z"):
            val = self._move_spins[axis].value()
            if val != 0:
                args[axis] = val
        if not args:
            return
        args["speed"] = self._move_speed.value()
        self.command_send.emit(CommandBuilder.move(**args))

    def _on_decel_toggle(self, checked: bool) -> None:
        self.command_send.emit(CommandBuilder.decel(checked))

    def _on_start_scan(self) -> None:
        scan_type = "scan_point" if self._point_radio.isChecked() else "scan_line"
        cfg = ScanConfig(
            cmd=scan_type,
            x0_mm=self._scan_spins["x0"].value(),
            x1_mm=self._scan_spins["x1"].value(),
            y0_mm=self._scan_spins["y0"].value(),
            y1_mm=self._scan_spins["y1"].value(),
            z_mm=self._scan_spins["z"].value(),
            res_x_mm=self._scan_spins["resx"].value(),
            res_y_mm=self._scan_spins["resy"].value(),
            speed_hz=self._scan_spins["speed"].value(),
            return_speed_hz=1000.0,
        )
        self.scan_start.emit(cfg)

    def _on_stop_scan(self) -> None:
        self.scan_stop.emit()

    def _on_apply_config(self) -> None:
        cfg = PlatformConfig(
            x_mm=self._config_spins["x"].value(),
            y_mm=self._config_spins["y"].value(),
            z_mm=self._config_spins["z"].value(),
        )
        self.config_apply.emit(cfg)

    def _on_export(self) -> None:
        self.export_requested.emit()

    def set_connection_status(self, connected: bool) -> None:
        if connected:
            self._status_label.setText("已连接")
            self._status_label.setStyleSheet(
                "color: #4CAF50; font-weight: bold; padding: 4px;"
                "border: 1px solid #4CAF50; border-radius: 4px; background: #e8f5e9;"
            )
            self._connect_btn.setEnabled(False)
            self._disconnect_btn.setEnabled(True)
        else:
            self._status_label.setText("未连接")
            self._status_label.setStyleSheet(
                "color: #999; font-weight: bold; padding: 4px;"
                "border: 1px solid #ddd; border-radius: 4px; background: #f8f8f8;"
            )
            self._connect_btn.setEnabled(True)
            self._disconnect_btn.setEnabled(False)

    def set_scanning(self, scanning: bool) -> None:
        self._start_scan_btn.setEnabled(not scanning)
        self._stop_scan_btn.setEnabled(scanning)

    def update_serial_ports(self, ports: list[str]) -> None:
        current = self._serial_port_combo.currentText()
        self._serial_port_combo.clear()
        self._serial_port_combo.addItems(ports)
        if current in ports:
            self._serial_port_combo.setCurrentText(current)

    def update_ble_devices(self, devices: list[dict]) -> None:
        self._ble_device_combo.clear()
        for d in devices:
            self._ble_device_combo.addItem(d["name"], d["address"])

    @staticmethod
    def _section_font() -> QFont:
        f = QFont()
        f.setBold(True)
        f.setPointSize(10)
        return f

    @staticmethod
    def _btn_style(color: str) -> str:
        return (
            f"QPushButton {{"
            f"  background: {color}; color: white; border: none;"
            f"  padding: 6px 12px; border-radius: 4px; font-weight: bold;"
            f"}}"
            f"QPushButton:hover {{ opacity: 0.85; }}"
            f"QPushButton:disabled {{ background: #ccc; color: #888; }}"
        )
