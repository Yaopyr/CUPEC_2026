"""控制面板：连接/电机/扫描/配置"""

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGroupBox, QLabel,
    QPushButton, QComboBox, QLineEdit, QDoubleSpinBox,
    QCheckBox, QProgressBar, QScrollArea
)
from PyQt6.QtCore import pyqtSignal, Qt

from app.communication.serial_comm import SerialComm


class ControlPanel(QScrollArea):
    """左侧控制面板 - 连接、电机、扫描、配置 (可滚动)"""

    sig_serial_connect = pyqtSignal(str)       # port
    sig_serial_disconnect = pyqtSignal()
    sig_wifi_connect = pyqtSignal(str, int)     # host, port
    sig_wifi_disconnect = pyqtSignal()
    sig_send_command = pyqtSignal(str)          # raw JSON

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(280)
        self.setMaximumWidth(320)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        # 内部内容 widget
        inner = QWidget()
        self._inner_lay = QVBoxLayout(inner)
        self._inner_lay.setContentsMargins(8, 8, 8, 8)

        self._build_ui(inner)
        self.setWidget(inner)

        # 启动时自动扫描串口
        self.refresh_ports()

    def _build_ui(self, parent):
        self._inner_lay.addWidget(self._build_connection_group(parent))
        self._inner_lay.addWidget(self._build_motor_group(parent))
        self._inner_lay.addWidget(self._build_scan_group(parent))
        self._inner_lay.addWidget(self._build_wifi_group(parent))
        self._inner_lay.addStretch()

    # ── 连接 ──

    def _build_connection_group(self, parent) -> QGroupBox:
        g = QGroupBox("连接", parent)
        v = QVBoxLayout(g)

        # 串口
        v.addWidget(QLabel("串口 (UART0 / CP2102)"))
        row = QHBoxLayout()
        self.cmb_port = QComboBox()
        self.cmb_port.setEditable(True)
        self.cmb_port.setMinimumWidth(160)
        row.addWidget(self.cmb_port, 1)
        btn_refresh = QPushButton("刷新")
        btn_refresh.clicked.connect(self.refresh_ports)
        row.addWidget(btn_refresh)
        v.addLayout(row)

        row2 = QHBoxLayout()
        self.btn_serial_connect = QPushButton("连接串口")
        self.btn_serial_connect.setCheckable(True)
        self.btn_serial_connect.toggled.connect(self._on_serial_toggle)
        row2.addWidget(self.btn_serial_connect)
        v.addLayout(row2)

        # WiFi
        v.addWidget(QLabel("WiFi (ESP32 STA)"))
        row3 = QHBoxLayout()
        self.edt_host = QLineEdit("192.168.1.100")
        row3.addWidget(QLabel("IP:"))
        row3.addWidget(self.edt_host, 1)
        v.addLayout(row3)

        row4 = QHBoxLayout()
        self.edt_port = QLineEdit("8888")
        row4.addWidget(QLabel("端口:"))
        row4.addWidget(self.edt_port)
        row4.addStretch()
        v.addLayout(row4)

        row5 = QHBoxLayout()
        self.btn_wifi_connect = QPushButton("连接 WiFi")
        self.btn_wifi_connect.setCheckable(True)
        self.btn_wifi_connect.toggled.connect(self._on_wifi_toggle)
        row5.addWidget(self.btn_wifi_connect)
        v.addLayout(row5)

        return g

    def _on_serial_toggle(self, checked):
        if checked:
            port = self.cmb_port.currentText().strip()
            if port:
                self.sig_serial_connect.emit(port)
        else:
            self.sig_serial_disconnect.emit()

    def _on_wifi_toggle(self, checked):
        if checked:
            host = self.edt_host.text().strip()
            try:
                port = int(self.edt_port.text().strip())
            except ValueError:
                port = 8888
            self.sig_wifi_connect.emit(host, port)
        else:
            self.sig_wifi_disconnect.emit()

    def refresh_ports(self):
        """直接刷新串口列表（不通过信号）"""
        ports = SerialComm.list_devices()
        current = self.cmb_port.currentText()
        self.cmb_port.clear()
        self.cmb_port.addItems(ports)
        if current and current in ports:
            self.cmb_port.setCurrentText(current)
        elif ports:
            self.cmb_port.setCurrentIndex(0)

    def set_connection_state(self, conn_type: str, connected: bool):
        """更新连接按钮状态"""
        if conn_type == 'serial':
            self.btn_serial_connect.blockSignals(True)
            self.btn_serial_connect.setChecked(connected)
            self.btn_serial_connect.setText("已连接" if connected else "连接串口")
            self.btn_serial_connect.blockSignals(False)
            self.cmb_port.setEnabled(not connected)
        elif conn_type == 'wifi':
            self.btn_wifi_connect.blockSignals(True)
            self.btn_wifi_connect.setChecked(connected)
            self.btn_wifi_connect.setText("已连接" if connected else "连接 WiFi")
            self.btn_wifi_connect.blockSignals(False)
            self.edt_host.setEnabled(not connected)
            self.edt_port.setEnabled(not connected)

    # ── 电机 ──

    def _build_motor_group(self, parent) -> QGroupBox:
        g = QGroupBox("电机控制", parent)
        v = QVBoxLayout(g)
        v.setSpacing(4)

        # 丝杆
        v.addWidget(QLabel("丝杆 (前后)"))
        row = QHBoxLayout()
        self.sp_screw = QDoubleSpinBox()
        self.sp_screw.setRange(0, 200)
        self.sp_screw.setValue(10.0)
        self.sp_screw.setSuffix(" mm")
        row.addWidget(self.sp_screw)
        btn_move = QPushButton("移动")
        btn_move.clicked.connect(self._on_move)
        row.addWidget(btn_move)
        v.addLayout(row)

        row_home = QHBoxLayout()
        btn_zero = QPushButton("归零")
        btn_zero.clicked.connect(lambda: self.sig_send_command.emit('{"cmd":"home"}'))
        row_home.addWidget(btn_zero)
        row_home.addStretch()
        v.addLayout(row_home)

        # 旋转
        v.addWidget(QLabel("旋转台"))
        row_r = QHBoxLayout()
        self.sp_rotate = QDoubleSpinBox()
        self.sp_rotate.setRange(-36000, 36000)
        self.sp_rotate.setValue(90.0)
        self.sp_rotate.setSuffix(" deg")
        row_r.addWidget(self.sp_rotate)
        btn_rotate = QPushButton("旋转")
        btn_rotate.clicked.connect(self._on_rotate)
        row_r.addWidget(btn_rotate)
        v.addLayout(row_r)

        row_ra = QHBoxLayout()
        self.sp_rotate_to = QDoubleSpinBox()
        self.sp_rotate_to.setRange(0, 360)
        self.sp_rotate_to.setValue(0.0)
        self.sp_rotate_to.setSuffix(" deg")
        row_ra.addWidget(self.sp_rotate_to)
        btn_rotate_to = QPushButton("转到")
        btn_rotate_to.clicked.connect(self._on_rotate_to)
        row_ra.addWidget(btn_rotate_to)
        v.addLayout(row_ra)

        # 速度
        v.addWidget(QLabel("速度设置"))
        row_sp = QHBoxLayout()
        self.sp_linear_speed = QDoubleSpinBox()
        self.sp_linear_speed.setRange(0, 100)
        self.sp_linear_speed.setValue(20)
        self.sp_linear_speed.setSuffix(" mm/s")
        row_sp.addWidget(self.sp_linear_speed)
        self.sp_rotary_speed = QDoubleSpinBox()
        self.sp_rotary_speed.setRange(0, 10)
        self.sp_rotary_speed.setValue(1.0)
        self.sp_rotary_speed.setSuffix(" Hz")
        self.sp_rotary_speed.setDecimals(2)
        row_sp.addWidget(self.sp_rotary_speed)
        v.addLayout(row_sp)

        btn_speed = QPushButton("应用速度")
        btn_speed.clicked.connect(self._on_speed)
        v.addWidget(btn_speed)

        # 急停
        btn_stop = QPushButton("急停")
        btn_stop.setStyleSheet("QPushButton{background:#e74c3c;color:white;font-weight:bold;padding:6px}")
        btn_stop.clicked.connect(lambda: self.sig_send_command.emit('{"cmd":"stop"}'))
        v.addWidget(btn_stop)

        return g

    def _on_move(self):
        x = self.sp_screw.value()
        self.sig_send_command.emit(f'{{"cmd":"move_to","x":{x}}}')

    def _on_rotate(self):
        ang = self.sp_rotate.value()
        self.sig_send_command.emit(f'{{"cmd":"rotate","angle":{ang}}}')

    def _on_rotate_to(self):
        ang = self.sp_rotate_to.value()
        self.sig_send_command.emit(f'{{"cmd":"rotate_to","angle":{ang}}}')

    def _on_speed(self):
        lin = self.sp_linear_speed.value()
        rot = self.sp_rotary_speed.value()
        self.sig_send_command.emit(f'{{"cmd":"speed","linear":{lin},"rotary":{rot}}}')

    # ── 扫描 ──

    def _build_scan_group(self, parent) -> QGroupBox:
        g = QGroupBox("螺旋扫描", parent)
        v = QVBoxLayout(g)

        row = QHBoxLayout()
        row.addWidget(QLabel("步距:"))
        self.sp_step = QDoubleSpinBox()
        self.sp_step.setRange(5, 100)
        self.sp_step.setValue(20)
        self.sp_step.setSuffix(" mm")
        row.addWidget(self.sp_step)
        v.addLayout(row)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("速度:"))
        self.sp_scan_speed = QDoubleSpinBox()
        self.sp_scan_speed.setRange(0.1, 10)
        self.sp_scan_speed.setValue(1.0)
        self.sp_scan_speed.setDecimals(2)
        self.sp_scan_speed.setSuffix(" Hz")
        row2.addWidget(self.sp_scan_speed)
        v.addLayout(row2)

        self.chk_home_first = QCheckBox("先归零再扫描")
        v.addWidget(self.chk_home_first)

        row3 = QHBoxLayout()
        btn_scan = QPushButton("开始扫描")
        btn_scan.clicked.connect(self._on_scan)
        btn_scan.setStyleSheet("QPushButton{background:#2ecc71;color:white;font-weight:bold;padding:6px}")
        row3.addWidget(btn_scan)

        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(lambda: self.sig_send_command.emit('{"cmd":"stop"}'))
        btn_cancel.setStyleSheet("QPushButton{background:#e67e22;color:white;font-weight:bold}")
        row3.addWidget(btn_cancel)
        v.addLayout(row3)

        self.bar_progress = QProgressBar()
        self.bar_progress.setRange(0, 100)
        self.bar_progress.setValue(0)
        self.bar_progress.setFormat("就绪")
        v.addWidget(self.bar_progress)

        return g

    def _on_scan(self):
        step = self.sp_step.value()
        speed = self.sp_scan_speed.value()
        home = self.chk_home_first.isChecked()
        cmd_type = 'scan_home' if home else 'scan'
        self.sig_send_command.emit(
            f'{{"cmd":"{cmd_type}","step":{step},"speed":{speed}}}'
        )

    def set_scan_progress(self, pct: int, running: bool):
        self.bar_progress.setValue(pct)
        self.bar_progress.setFormat(f"{'扫描中' if running else '就绪'} - {pct}%")

    # ── WiFi 配置 + 滤波器 ──

    def _build_wifi_group(self, parent) -> QGroupBox:
        g = QGroupBox("WiFi 配置", parent)
        v = QVBoxLayout(g)

        row = QHBoxLayout()
        row.addWidget(QLabel("SSID:"))
        self.edt_wifi_ssid = QLineEdit()
        row.addWidget(self.edt_wifi_ssid, 1)
        v.addLayout(row)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("密码:"))
        self.edt_wifi_pwd = QLineEdit()
        row2.addWidget(self.edt_wifi_pwd, 1)
        v.addLayout(row2)

        btn = QPushButton("发送 WiFi 配置")
        btn.clicked.connect(self._on_wifi_config)
        v.addWidget(btn)

        v.addWidget(QLabel("滤波器"))
        row3 = QHBoxLayout()
        self.btn_filter = QPushButton("滤波器: 开")
        self.btn_filter.setCheckable(True)
        self.btn_filter.setChecked(True)
        self.btn_filter.toggled.connect(lambda v: self.sig_send_command.emit(
            f'{{"cmd":"filter","val":"{1 if v else 0}"}}'))
        row3.addWidget(self.btn_filter)
        v.addLayout(row3)

        return g

    def _on_wifi_config(self):
        ssid = self.edt_wifi_ssid.text().strip()
        pwd = self.edt_wifi_pwd.text().strip()
        if ssid:
            self.sig_send_command.emit(f'{{"cmd":"wifi","ssid":"{ssid}","password":"{pwd}"}}')

    def set_filter_state(self, enabled: bool):
        self.btn_filter.blockSignals(True)
        self.btn_filter.setChecked(enabled)
        self.btn_filter.setText(f"滤波器: {'开' if enabled else '关'}")
        self.btn_filter.blockSignals(False)
