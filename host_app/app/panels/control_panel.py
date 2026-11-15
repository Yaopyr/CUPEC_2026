"""控制面板：连接/电机/扫描/配置"""

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGroupBox, QLabel,
    QPushButton, QComboBox, QDoubleSpinBox,
    QCheckBox, QProgressBar, QScrollArea
)
from PyQt6.QtCore import pyqtSignal, Qt, QTimer

from app.communication.serial_comm import SerialComm


class ControlPanel(QScrollArea):
    """左侧控制面板 - 连接、电机、扫描、配置 (可滚动)"""

    sig_serial_connect = pyqtSignal(str)       # port
    sig_serial_disconnect = pyqtSignal()
    sig_send_command = pyqtSignal(str)          # raw JSON
    sig_filter_params = pyqtSignal(float, float, float)  # deadzone, spike, alpha
    sig_import_csv = pyqtSignal(str)            # CSV 文件路径
    sig_sim_stop = pyqtSignal()                 # 停止模拟
    sig_sim_scan = pyqtSignal(str)              # 模拟扫描（逐点回放）CSV 路径
    sig_sim_speed = pyqtSignal(float)           # 模拟回放倍速变化

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(300)
        self.setMaximumWidth(360)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        # 内部内容 widget
        inner = QWidget()
        self._inner_lay = QVBoxLayout(inner)
        self._inner_lay.setContentsMargins(8, 8, 8, 8)

        # 模拟模式伪装连接（仅界面显示，不打开真实串口）
        self._fake_conn = False
        self._fake_port = "COM3"

        self._build_ui(inner)
        self.setWidget(inner)

        # 启动时自动扫描串口
        self.refresh_ports()

        # 滚动条 1 秒后自动隐藏，初始不可见
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.timeout.connect(self._hide_scrollbar)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.verticalScrollBar().valueChanged.connect(self._on_scroll)

    def _on_scroll(self):
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._scroll_timer.start(1000)

    def _hide_scrollbar(self):
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def _build_ui(self, parent):
        self._inner_lay.addWidget(self._build_connection_group(parent))
        self._inner_lay.addWidget(self._build_motor_group(parent))
        self._inner_lay.addWidget(self._build_scan_group(parent))
        self._inner_lay.addWidget(self._build_filter_group(parent))
        self._inner_lay.addWidget(self._build_sim_group(parent))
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

        return g

    def _on_serial_toggle(self, checked):
        if checked:
            port = self.cmb_port.currentText().strip()
            if port:
                self.sig_serial_connect.emit(port)
        else:
            self.sig_serial_disconnect.emit()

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
        # 伪装连接期间刷新：保证伪装端口不被列表重建冲掉
        if self._fake_conn:
            if self.cmb_port.findText(self._fake_port) < 0:
                self.cmb_port.insertItem(0, self._fake_port)
            self.cmb_port.setCurrentText(self._fake_port)

    def set_connection_state(self, conn_type: str, connected: bool):
        """更新连接按钮状态"""
        if conn_type == 'serial':
            self.btn_serial_connect.blockSignals(True)
            self.btn_serial_connect.setChecked(connected)
            self.btn_serial_connect.setText("已连接" if connected else "连接串口")
            self.btn_serial_connect.blockSignals(False)
            self.cmb_port.setEnabled(not connected)

    def show_fake_connection(self, port: str = "COM3"):
        """模拟模式：仅界面伪装串口已连接（不打开真实串口）"""
        self._fake_conn = True
        self._fake_port = port
        if self.cmb_port.findText(port) < 0:
            self.cmb_port.insertItem(0, port)
        self.cmb_port.setCurrentText(port)
        self.set_connection_state('serial', True)

    def clear_fake_connection(self):
        """撤销伪装连接：仅当当前显示为伪装时恢复未连接外观"""
        if not self._fake_conn:
            return
        self._fake_conn = False
        self.set_connection_state('serial', False)

    # ── 电机 ──

    def _build_motor_group(self, parent) -> QGroupBox:
        g = QGroupBox("电机控制", parent)
        v = QVBoxLayout(g)
        v.setSpacing(4)

        # 丝杆
        v.addWidget(QLabel("丝杆 (前后)"))
        row = QHBoxLayout()
        self.sp_screw = QDoubleSpinBox()
        self.sp_screw.setRange(-200, 200)
        self.sp_screw.setValue(10.0)
        self.sp_screw.setSuffix(" mm")
        row.addWidget(self.sp_screw)
        # 方向快捷切换
        self.btn_screw_dir = QPushButton("▶ 前进")
        self.btn_screw_dir.setCheckable(True)
        self.btn_screw_dir.setChecked(True)
        self.btn_screw_dir.toggled.connect(self._on_screw_dir)
        row.addWidget(self.btn_screw_dir)
        btn_move = QPushButton("移动(相对)")
        btn_move.clicked.connect(self._on_move)
        row.addWidget(btn_move)
        v.addLayout(row)

        # 绝对定位
        row_abs = QHBoxLayout()
        self.sp_screw_to = QDoubleSpinBox()
        self.sp_screw_to.setRange(0, 200)
        self.sp_screw_to.setValue(100.0)
        self.sp_screw_to.setSuffix(" mm")
        row_abs.addWidget(self.sp_screw_to)
        btn_move_to = QPushButton("定位(绝对)")
        btn_move_to.clicked.connect(self._on_move_to)
        row_abs.addWidget(btn_move_to)
        v.addLayout(row_abs)

        row_home = QHBoxLayout()
        btn_zero = QPushButton("归零复位")
        btn_zero.setStyleSheet("QPushButton{background:#27ae60;color:white;font-weight:bold;padding:4px}")
        btn_zero.clicked.connect(lambda: self.sig_send_command.emit('{"cmd":"zero"}'))
        row_home.addWidget(btn_zero)
        btn_home = QPushButton("归零")
        btn_home.clicked.connect(lambda: self.sig_send_command.emit('{"cmd":"home"}'))
        row_home.addWidget(btn_home)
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
        self.sp_linear_speed.setRange(10, 20000)
        self.sp_linear_speed.setValue(1000)
        self.sp_linear_speed.setSuffix(" Hz")
        row_sp.addWidget(self.sp_linear_speed)
        self.sp_rotary_speed = QDoubleSpinBox()
        self.sp_rotary_speed.setRange(10, 20000)
        self.sp_rotary_speed.setValue(100)
        self.sp_rotary_speed.setSuffix(" Hz")
        self.sp_rotary_speed.setDecimals(0)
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

        # 松轴/锁轴
        row_hold = QHBoxLayout()
        btn_release = QPushButton("松轴")
        btn_release.setStyleSheet("QPushButton{background:#e67e22;color:white;font-weight:bold;padding:4px}")
        btn_release.clicked.connect(lambda: self.sig_send_command.emit('{"cmd":"release"}'))
        row_hold.addWidget(btn_release)
        btn_lock = QPushButton("锁轴")
        btn_lock.setStyleSheet("QPushButton{background:#27ae60;color:white;font-weight:bold;padding:4px}")
        btn_lock.clicked.connect(lambda: self.sig_send_command.emit('{"cmd":"lock"}'))
        row_hold.addWidget(btn_lock)
        v.addLayout(row_hold)

        return g

    def _on_move(self):
        x = self.sp_screw.value()
        speed = self.sp_linear_speed.value()
        self.sig_send_command.emit(f'{{"cmd":"move","x":{x},"speed":{speed}}}')

    def _on_move_to(self):
        x = self.sp_screw_to.value()
        speed = self.sp_linear_speed.value()
        self.sig_send_command.emit(f'{{"cmd":"move_to","x":{x},"speed":{speed}}}')

    def _on_screw_dir(self, forward):
        """方向快捷切换：前进=正值，后退=取绝对值+负号"""
        val = abs(self.sp_screw.value())
        self.sp_screw.setValue(val if forward else -val)
        self.btn_screw_dir.setText("▶ 前进" if forward else "◀ 后退")

    def _on_rotate(self):
        ang = self.sp_rotate.value()
        speed = self.sp_rotary_speed.value()
        self.sig_send_command.emit(f'{{"cmd":"rotate","angle":{ang},"speed":{speed}}}')

    def _on_rotate_to(self):
        ang = self.sp_rotate_to.value()
        speed = self.sp_rotary_speed.value()
        self.sig_send_command.emit(f'{{"cmd":"rotate_to","angle":{ang},"speed":{speed}}}')

    def _on_speed(self):
        lin = self.sp_linear_speed.value()
        rot = self.sp_rotary_speed.value()
        self.sig_send_command.emit(f'{{"cmd":"speed","linear":{lin},"rotary":{rot}}}')

    # ── 扫描 ──

    def _build_scan_group(self, parent) -> QGroupBox:
        g = QGroupBox("螺旋扫描", parent)
        v = QVBoxLayout(g)

        row = QHBoxLayout()
        row.addWidget(QLabel("行程:"))
        self.sp_travel = QDoubleSpinBox()
        self.sp_travel.setRange(1, 200)
        self.sp_travel.setValue(180.0)
        self.sp_travel.setDecimals(1)
        self.sp_travel.setSingleStep(10)
        self.sp_travel.setSuffix(" mm")
        self.sp_travel.setToolTip("螺旋扫描总行程 (丝杆移动距离)")
        row.addWidget(self.sp_travel)
        v.addLayout(row)

        row = QHBoxLayout()
        row.addWidget(QLabel("步距:"))
        self.sp_step = QDoubleSpinBox()
        self.sp_step.setRange(0.1, 100)
        self.sp_step.setValue(1)
        self.sp_step.setDecimals(1)
        self.sp_step.setSingleStep(0.5)
        self.sp_step.setSuffix(" mm")
        row.addWidget(self.sp_step)
        v.addLayout(row)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("速度:"))
        self.sp_scan_speed = QDoubleSpinBox()
        self.sp_scan_speed.setRange(10, 20000)
        self.sp_scan_speed.setValue(100)
        self.sp_scan_speed.setDecimals(0)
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
        travel = self.sp_travel.value()
        home = self.chk_home_first.isChecked()
        # 先设置行程，再启动扫描
        self.sig_send_command.emit(f'{{"cmd":"config","x":{travel}}}')
        cmd_type = 'scan_home' if home else 'scan'
        self.sig_send_command.emit(
            f'{{"cmd":"{cmd_type}","step":{step},"speed":{speed}}}'
        )

    def set_scan_progress(self, pct, running: bool):
        pct = int(pct)  # QProgressBar.setValue 需 int；串口/回放可能传入 float
        self.bar_progress.setValue(pct)
        self.bar_progress.setFormat(f"{'扫描中' if running else '就绪'} - {pct}%")

    def _on_import_csv(self):
        """打开文件对话框选择 CSV 文件"""
        from PyQt6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(
            self, "导入CSV模拟数据", "", "CSV (*.csv)"
        )
        if path:
            self.sig_import_csv.emit(path)

    # ── 滤波器参数面板 ──

    def _build_filter_group(self, parent) -> QGroupBox:
        g = QGroupBox("滤波器 (死区+滞回EMA)", parent)
        v = QVBoxLayout(g)
        v.setSpacing(4)

        # 启用开关
        row0 = QHBoxLayout()
        self.btn_filter = QPushButton("滤波器: 开")
        self.btn_filter.setCheckable(True)
        self.btn_filter.setChecked(True)
        self.btn_filter.toggled.connect(lambda v: self.sig_send_command.emit(
            f'{{"cmd":"filter","val":"{1 if v else 0}"}}'))
        row0.addWidget(self.btn_filter)
        v.addLayout(row0)

        # 噪声门限
        row1 = QHBoxLayout()
        row1.addWidget(QLabel("噪声门限:"))
        self.sp_deadzone = QDoubleSpinBox()
        self.sp_deadzone.setRange(0.0001, 100.0)
        self.sp_deadzone.setValue(1.0)   # 与固件 FILTER_DEADZONE_GS=1.0 一致
        self.sp_deadzone.setSingleStep(0.1)
        self.sp_deadzone.setDecimals(4)
        self.sp_deadzone.setSuffix(" Gs")
        self.sp_deadzone.setToolTip("delta<此值: 输出锁死不变, OLED零跳动")
        row1.addWidget(self.sp_deadzone)
        v.addLayout(row1)

        # 尖峰判定
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("尖峰判定:"))
        self.sp_spike = QDoubleSpinBox()
        self.sp_spike.setRange(0.001, 1000.0)
        self.sp_spike.setValue(15.0)  # 与固件 FILTER_SPIKE_THRESHOLD_GS=15.0 一致
        self.sp_spike.setSingleStep(1.0)
        self.sp_spike.setDecimals(3)
        self.sp_spike.setSuffix(" Gs")
        self.sp_spike.setToolTip("delta>此值: 进入尖峰直通, 完整保留缺陷峰值")
        row2.addWidget(self.sp_spike)
        v.addLayout(row2)

        # EMA 系数
        row3 = QHBoxLayout()
        row3.addWidget(QLabel("EMA 系数:"))
        self.sp_alpha = QDoubleSpinBox()
        self.sp_alpha.setRange(0.001, 1.0)
        self.sp_alpha.setValue(0.4)
        self.sp_alpha.setSingleStep(0.01)
        self.sp_alpha.setDecimals(3)
        self.sp_alpha.setToolTip("过渡带平滑系数: 0.001=强平滑, 1.0=完全直通")
        row3.addWidget(self.sp_alpha)
        v.addLayout(row3)

        # 应用按钮
        btn_apply = QPushButton("应用参数")
        btn_apply.clicked.connect(self._on_filter_apply)
        v.addWidget(btn_apply)

        return g

    def _on_filter_apply(self):
        dz = self.sp_deadzone.value()
        sp = self.sp_spike.value()
        al = self.sp_alpha.value()
        self.sig_filter_params.emit(dz, sp, al)

    def set_filter_state(self, enabled: bool):
        self.btn_filter.blockSignals(True)
        self.btn_filter.setChecked(enabled)
        self.btn_filter.setText(f"滤波器: {'开' if enabled else '关'}")
        self.btn_filter.blockSignals(False)

    # ── 模拟模式面板 ──

    def _build_sim_group(self, parent) -> QGroupBox:
        g = QGroupBox("模拟模式", parent)
        v = QVBoxLayout(g)
        v.setSpacing(4)

        # 第一行：导入CSV（瞬时全量）/ 模拟扫描（逐点回放）
        sim_row = QHBoxLayout()
        btn_sim = QPushButton("导入CSV")
        btn_sim.clicked.connect(self._on_import_csv)
        btn_sim.setStyleSheet("QPushButton{background:#9b59b6;color:white;font-weight:bold;padding:6px}")
        sim_row.addWidget(btn_sim)

        btn_sim_scan = QPushButton("模拟扫描")
        btn_sim_scan.clicked.connect(self._on_sim_scan)
        btn_sim_scan.setStyleSheet("QPushButton{background:#2980b9;color:white;font-weight:bold;padding:6px}")
        sim_row.addWidget(btn_sim_scan)
        v.addLayout(sim_row)

        # 第二行：倍速 + 停止
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("倍速"))
        self.cmb_sim_speed = QComboBox()
        for s in ("0.1x", "0.25x", "0.5x", "1x", "2x", "5x", "10x", "20x", "50x"):
            self.cmb_sim_speed.addItem(s)
        self.cmb_sim_speed.setCurrentText("1x")
        self.cmb_sim_speed.currentTextChanged.connect(
            lambda _: self.sig_sim_speed.emit(self.sim_speed))
        row2.addWidget(self.cmb_sim_speed)

        btn_sim_stop = QPushButton("停止")
        btn_sim_stop.clicked.connect(lambda: self.sig_sim_stop.emit())
        btn_sim_stop.setStyleSheet("QPushButton{background:#e74c3c;color:white}")
        row2.addWidget(btn_sim_stop)
        v.addLayout(row2)

        return g

    @property
    def sim_speed(self) -> float:
        """当前模拟回放倍速（1x = 400 点/秒）"""
        try:
            return float(self.cmb_sim_speed.currentText().rstrip("x"))
        except ValueError:
            return 1.0

    def _on_sim_scan(self):
        """选择 CSV 后逐点回放，模拟真实扫描过程"""
        from PyQt6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(
            self, "模拟扫描数据（逐点回放）", "scan_data_demo.csv", "CSV (*.csv)"
        )
        if path:
            self.sig_sim_scan.emit(path)
