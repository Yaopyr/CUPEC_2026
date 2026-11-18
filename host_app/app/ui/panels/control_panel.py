"""控制面板：设备连接 / 电机控制 / 螺旋扫描 / 滤波器 / 模拟模式 / 数据导出 / 运行日志。"""

from PyQt6.QtCore import QTimer, pyqtSignal
from PyQt6.QtGui import QFont, QFontDatabase
from PyQt6.QtWidgets import (
    QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar, QVBoxLayout, QWidget,
)
from qfluentwidgets import (
    CheckBox, ComboBox, DoubleSpinBox, EditableComboBox, PrimaryPushButton,
    PushButton,
)

from app.communication.serial_comm import SerialComm
from app.ui.widgets import create_card_section
from app.utils.log_buffer import log_buffer
from app.utils.protocol import (
    CommandBuilder, PlatformConfig, ScanConfig, _fmt,
)


class ControlPanel(QWidget):
    """左侧控制面板 — 信号与方法签名与旧面板保持一致。"""

    sig_serial_connect = pyqtSignal(str)       # port
    sig_serial_disconnect = pyqtSignal()
    sig_send_command = pyqtSignal(str)          # raw JSON
    sig_filter_params = pyqtSignal(float, float, float)  # deadzone, spike, alpha
    sig_import_csv = pyqtSignal(str)            # CSV 文件路径
    sig_sim_stop = pyqtSignal()                 # 停止模拟
    sig_sim_scan = pyqtSignal(str)              # 模拟扫描（逐点回放）CSV 路径
    sig_sim_speed = pyqtSignal(float)           # 模拟回放倍速变化
    sig_export = pyqtSignal()                   # 导出 CSV
    sig_clear = pyqtSignal()                    # 清除图表

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(320)

        # 模拟模式伪装连接（仅界面显示，不打开真实串口）
        self._fake_conn = False
        self._fake_port = "COM3"

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)
        layout.addWidget(self._create_connection_card())
        layout.addWidget(self._create_motor_card())
        layout.addWidget(self._create_scan_card())
        layout.addWidget(self._create_filter_card())
        layout.addWidget(self._create_sim_card())
        layout.addWidget(self._create_export_card())
        layout.addWidget(self._create_log_card())
        layout.addStretch()

        # 启动时自动扫描串口
        self.refresh_ports()
        self._setup_log_polling()

    # ── 设备连接 ──

    def _create_connection_card(self) -> QWidget:
        card, layout = create_card_section("设备连接")

        row = QHBoxLayout()
        self.cmb_port = EditableComboBox()
        self.cmb_port.setPlaceholderText("选择串口...")
        row.addWidget(self.cmb_port, 1)
        btn_refresh = PushButton("刷新")
        btn_refresh.clicked.connect(self.refresh_ports)
        row.addWidget(btn_refresh)
        layout.addLayout(row)

        self.btn_serial_connect = PushButton("连接串口")
        self.btn_serial_connect.setCheckable(True)
        self.btn_serial_connect.toggled.connect(self._on_serial_toggle)
        layout.addWidget(self.btn_serial_connect)

        return card

    def _on_serial_toggle(self, checked: bool) -> None:
        if checked:
            port = self.cmb_port.currentText().strip()
            if port:
                self.sig_serial_connect.emit(port)
        else:
            self.sig_serial_disconnect.emit()

    def refresh_ports(self) -> None:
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

    def set_connection_state(self, conn_type: str, connected: bool) -> None:
        """更新连接按钮状态"""
        if conn_type == 'serial':
            self.btn_serial_connect.blockSignals(True)
            self.btn_serial_connect.setChecked(connected)
            self.btn_serial_connect.setText("已连接" if connected else "连接串口")
            self.btn_serial_connect.blockSignals(False)
            self.cmb_port.setEnabled(not connected)

    def show_fake_connection(self, port: str = "COM3") -> None:
        """模拟模式：仅界面伪装串口已连接（不打开真实串口）"""
        self._fake_conn = True
        self._fake_port = port
        if self.cmb_port.findText(port) < 0:
            self.cmb_port.insertItem(0, port)
        self.cmb_port.setCurrentText(port)
        self.set_connection_state('serial', True)

    def clear_fake_connection(self) -> None:
        """撤销伪装连接：仅当当前显示为伪装时恢复未连接外观"""
        if not self._fake_conn:
            return
        self._fake_conn = False
        self.set_connection_state('serial', False)

    # ── 电机控制 ──

    def _create_motor_card(self) -> QWidget:
        card, layout = create_card_section("电机控制")

        # 丝杆
        layout.addWidget(QLabel("丝杆 (前后)"))
        row = QHBoxLayout()
        self.sp_screw = DoubleSpinBox()
        self.sp_screw.setRange(-200, 200)
        self.sp_screw.setValue(10.0)
        self.sp_screw.setSuffix(" mm")
        row.addWidget(self.sp_screw)
        # 方向快捷切换
        self.btn_screw_dir = PushButton("▶ 前进")
        self.btn_screw_dir.setCheckable(True)
        self.btn_screw_dir.setChecked(True)
        self.btn_screw_dir.toggled.connect(self._on_screw_dir)
        row.addWidget(self.btn_screw_dir)
        btn_move = PushButton("移动(相对)")
        btn_move.clicked.connect(self._on_move)
        row.addWidget(btn_move)
        layout.addLayout(row)

        # 绝对定位
        row_abs = QHBoxLayout()
        self.sp_screw_to = DoubleSpinBox()
        self.sp_screw_to.setRange(0, 200)
        self.sp_screw_to.setValue(100.0)
        self.sp_screw_to.setSuffix(" mm")
        row_abs.addWidget(self.sp_screw_to)
        btn_move_to = PushButton("定位(绝对)")
        btn_move_to.clicked.connect(self._on_move_to)
        row_abs.addWidget(btn_move_to)
        layout.addLayout(row_abs)

        row_home = QHBoxLayout()
        btn_zero = PrimaryPushButton("归零复位")
        btn_zero.clicked.connect(self._on_zero)
        row_home.addWidget(btn_zero)
        btn_home = PushButton("归零")
        btn_home.clicked.connect(self._on_home)
        row_home.addWidget(btn_home)
        row_home.addStretch()
        layout.addLayout(row_home)

        # 旋转
        layout.addWidget(QLabel("旋转台"))
        row_r = QHBoxLayout()
        self.sp_rotate = DoubleSpinBox()
        self.sp_rotate.setRange(-36000, 36000)
        self.sp_rotate.setValue(90.0)
        self.sp_rotate.setSuffix(" deg")
        row_r.addWidget(self.sp_rotate)
        btn_rotate = PushButton("旋转")
        btn_rotate.clicked.connect(self._on_rotate)
        row_r.addWidget(btn_rotate)
        layout.addLayout(row_r)

        row_ra = QHBoxLayout()
        self.sp_rotate_to = DoubleSpinBox()
        self.sp_rotate_to.setRange(0, 360)
        self.sp_rotate_to.setValue(0.0)
        self.sp_rotate_to.setSuffix(" deg")
        row_ra.addWidget(self.sp_rotate_to)
        btn_rotate_to = PushButton("转到")
        btn_rotate_to.clicked.connect(self._on_rotate_to)
        row_ra.addWidget(btn_rotate_to)
        layout.addLayout(row_ra)

        # 速度
        layout.addWidget(QLabel("速度设置"))
        row_sp = QHBoxLayout()
        self.sp_linear_speed = DoubleSpinBox()
        self.sp_linear_speed.setRange(10, 20000)
        self.sp_linear_speed.setValue(1000)
        self.sp_linear_speed.setSuffix(" Hz")
        row_sp.addWidget(self.sp_linear_speed)
        self.sp_rotary_speed = DoubleSpinBox()
        self.sp_rotary_speed.setRange(10, 20000)
        self.sp_rotary_speed.setValue(100)
        self.sp_rotary_speed.setSuffix(" Hz")
        self.sp_rotary_speed.setDecimals(0)
        row_sp.addWidget(self.sp_rotary_speed)
        layout.addLayout(row_sp)

        btn_speed = PushButton("应用速度")
        btn_speed.clicked.connect(self._on_speed)
        layout.addWidget(btn_speed)

        # 急停
        btn_stop = PrimaryPushButton("急停")
        btn_stop.clicked.connect(self._on_stop)
        layout.addWidget(btn_stop)

        # 松轴/锁轴
        row_hold = QHBoxLayout()
        btn_release = PushButton("松轴")
        btn_release.clicked.connect(
            lambda: self.sig_send_command.emit('{"cmd":"release"}'))
        row_hold.addWidget(btn_release)
        btn_lock = PushButton("锁轴")
        btn_lock.clicked.connect(
            lambda: self.sig_send_command.emit('{"cmd":"lock"}'))
        row_hold.addWidget(btn_lock)
        layout.addLayout(row_hold)

        return card

    def _on_zero(self) -> None:
        self.sig_send_command.emit('{"cmd":"zero"}')

    def _on_home(self) -> None:
        self.sig_send_command.emit(CommandBuilder.home())

    def _on_stop(self) -> None:
        self.sig_send_command.emit(CommandBuilder.stop())

    def _on_move(self) -> None:
        x = self.sp_screw.value()
        speed = self.sp_linear_speed.value()
        self.sig_send_command.emit(
            f'{{"cmd":"move","x":{_fmt(x)},"speed":{_fmt(speed)}}}')

    def _on_move_to(self) -> None:
        x = self.sp_screw_to.value()
        speed = self.sp_linear_speed.value()
        self.sig_send_command.emit(
            f'{{"cmd":"move_to","x":{_fmt(x)},"speed":{_fmt(speed)}}}')

    def _on_screw_dir(self, forward: bool) -> None:
        """方向快捷切换：前进=正值，后退=取绝对值+负号"""
        val = abs(self.sp_screw.value())
        self.sp_screw.setValue(val if forward else -val)
        self.btn_screw_dir.setText("▶ 前进" if forward else "◀ 后退")

    def _on_rotate(self) -> None:
        ang = self.sp_rotate.value()
        speed = self.sp_rotary_speed.value()
        self.sig_send_command.emit(
            f'{{"cmd":"rotate","angle":{_fmt(ang)},"speed":{_fmt(speed)}}}')

    def _on_rotate_to(self) -> None:
        ang = self.sp_rotate_to.value()
        speed = self.sp_rotary_speed.value()
        self.sig_send_command.emit(
            f'{{"cmd":"rotate_to","angle":{_fmt(ang)},"speed":{_fmt(speed)}}}')

    def _on_speed(self) -> None:
        self.sig_send_command.emit(CommandBuilder.speed(
            self.sp_linear_speed.value(), self.sp_rotary_speed.value()))

    # ── 螺旋扫描 ──

    def _create_scan_card(self) -> QWidget:
        card, layout = create_card_section("螺旋扫描")

        row = QHBoxLayout()
        row.addWidget(QLabel("行程:"))
        self.sp_travel = DoubleSpinBox()
        self.sp_travel.setRange(1, 200)
        self.sp_travel.setValue(180.0)
        self.sp_travel.setDecimals(1)
        self.sp_travel.setSingleStep(10)
        self.sp_travel.setSuffix(" mm")
        self.sp_travel.setToolTip("螺旋扫描总行程 (丝杆移动距离)")
        row.addWidget(self.sp_travel)
        layout.addLayout(row)

        row = QHBoxLayout()
        row.addWidget(QLabel("步距:"))
        self.sp_step = DoubleSpinBox()
        self.sp_step.setRange(0.1, 100)
        self.sp_step.setValue(1)
        self.sp_step.setDecimals(1)
        self.sp_step.setSingleStep(0.5)
        self.sp_step.setSuffix(" mm")
        row.addWidget(self.sp_step)
        layout.addLayout(row)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("速度:"))
        self.sp_scan_speed = DoubleSpinBox()
        self.sp_scan_speed.setRange(10, 20000)
        self.sp_scan_speed.setValue(100)
        self.sp_scan_speed.setDecimals(0)
        self.sp_scan_speed.setSuffix(" Hz")
        row2.addWidget(self.sp_scan_speed)
        layout.addLayout(row2)

        self.chk_home_first = CheckBox("先归零再扫描")
        layout.addWidget(self.chk_home_first)

        row3 = QHBoxLayout()
        btn_scan = PrimaryPushButton("开始扫描")
        btn_scan.clicked.connect(self._on_scan)
        row3.addWidget(btn_scan)

        btn_cancel = PushButton("取消")
        btn_cancel.clicked.connect(self._on_stop)
        row3.addWidget(btn_cancel)
        layout.addLayout(row3)

        self.bar_progress = QProgressBar()
        self.bar_progress.setRange(0, 100)
        self.bar_progress.setValue(0)
        self.bar_progress.setFormat("就绪")
        layout.addWidget(self.bar_progress)

        return card

    def _on_scan(self) -> None:
        travel = self.sp_travel.value()
        # 先设置行程，再启动扫描
        self.sig_send_command.emit(
            CommandBuilder.config(PlatformConfig(x_mm=travel)))
        self.sig_send_command.emit(CommandBuilder.scan(ScanConfig(
            step_mm=self.sp_step.value(),
            speed_hz=self.sp_scan_speed.value(),
            home_first=self.chk_home_first.isChecked(),
        )))

    def set_scan_progress(self, pct: float, running: bool) -> None:
        pct = int(pct)  # QProgressBar.setValue 需 int；串口/回放可能传入 float
        self.bar_progress.setValue(pct)
        self.bar_progress.setFormat(f"{'扫描中' if running else '就绪'} - {pct}%")

    # ── 滤波器 ──

    def _create_filter_card(self) -> QWidget:
        card, layout = create_card_section("滤波器 (死区+滞回EMA)")

        self.btn_filter = PushButton("滤波器: 开")
        self.btn_filter.setCheckable(True)
        self.btn_filter.setChecked(True)
        self.btn_filter.toggled.connect(
            lambda on: self.sig_send_command.emit(
                CommandBuilder.filter_enable(on)))
        layout.addWidget(self.btn_filter)

        row1 = QHBoxLayout()
        row1.addWidget(QLabel("噪声门限:"))
        self.sp_deadzone = DoubleSpinBox()
        self.sp_deadzone.setRange(0.0001, 100.0)
        self.sp_deadzone.setValue(1.0)   # 与固件 FILTER_DEADZONE_GS=1.0 一致
        self.sp_deadzone.setSingleStep(0.1)
        self.sp_deadzone.setDecimals(4)
        self.sp_deadzone.setSuffix(" Gs")
        self.sp_deadzone.setToolTip("delta<此值: 输出锁死不变, OLED零跳动")
        row1.addWidget(self.sp_deadzone)
        layout.addLayout(row1)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("尖峰判定:"))
        self.sp_spike = DoubleSpinBox()
        self.sp_spike.setRange(0.001, 1000.0)
        self.sp_spike.setValue(15.0)  # 与固件 FILTER_SPIKE_THRESHOLD_GS=15.0 一致
        self.sp_spike.setSingleStep(1.0)
        self.sp_spike.setDecimals(3)
        self.sp_spike.setSuffix(" Gs")
        self.sp_spike.setToolTip("delta>此值: 进入尖峰直通, 完整保留缺陷峰值")
        row2.addWidget(self.sp_spike)
        layout.addLayout(row2)

        row3 = QHBoxLayout()
        row3.addWidget(QLabel("EMA 系数:"))
        self.sp_alpha = DoubleSpinBox()
        self.sp_alpha.setRange(0.001, 1.0)
        self.sp_alpha.setValue(0.4)
        self.sp_alpha.setSingleStep(0.01)
        self.sp_alpha.setDecimals(3)
        self.sp_alpha.setToolTip("过渡带平滑系数: 0.001=强平滑, 1.0=完全直通")
        row3.addWidget(self.sp_alpha)
        layout.addLayout(row3)

        btn_apply = PushButton("应用参数")
        btn_apply.clicked.connect(self._on_filter_apply)
        layout.addWidget(btn_apply)

        return card

    def _on_filter_apply(self) -> None:
        self.sig_filter_params.emit(
            self.sp_deadzone.value(),
            self.sp_spike.value(),
            self.sp_alpha.value(),
        )

    def set_filter_state(self, enabled: bool) -> None:
        self.btn_filter.blockSignals(True)
        self.btn_filter.setChecked(enabled)
        self.btn_filter.setText(f"滤波器: {'开' if enabled else '关'}")
        self.btn_filter.blockSignals(False)

    # ── 模拟模式 ──

    def _create_sim_card(self) -> QWidget:
        card, layout = create_card_section("模拟模式")

        # 第一行：导入CSV（瞬时全量）/ 模拟扫描（逐点回放）
        sim_row = QHBoxLayout()
        btn_sim = PushButton("导入CSV")
        btn_sim.clicked.connect(self._on_import_csv)
        sim_row.addWidget(btn_sim)

        btn_sim_scan = PushButton("模拟扫描")
        btn_sim_scan.clicked.connect(self._on_sim_scan)
        sim_row.addWidget(btn_sim_scan)
        layout.addLayout(sim_row)

        # 第二行：倍速 + 停止
        row2 = QHBoxLayout()
        row2.addWidget(QLabel("倍速"))
        self.cmb_sim_speed = ComboBox()
        for s in ("0.1x", "0.25x", "0.5x", "1x", "2x", "5x", "10x", "20x", "50x"):
            self.cmb_sim_speed.addItem(s)
        self.cmb_sim_speed.setCurrentText("1x")
        self.cmb_sim_speed.currentTextChanged.connect(
            lambda _: self.sig_sim_speed.emit(self.sim_speed))
        row2.addWidget(self.cmb_sim_speed)

        btn_sim_stop = PushButton("停止")
        btn_sim_stop.clicked.connect(lambda: self.sig_sim_stop.emit())
        row2.addWidget(btn_sim_stop)
        layout.addLayout(row2)

        return card

    @property
    def sim_speed(self) -> float:
        """当前模拟回放倍速（1x = 400 点/秒）"""
        try:
            return float(self.cmb_sim_speed.currentText().rstrip("x"))
        except ValueError:
            return 1.0

    def _on_import_csv(self) -> None:
        """打开文件对话框选择 CSV 文件"""
        from PyQt6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(
            self, "导入CSV模拟数据", "", "CSV (*.csv)")
        if path:
            self.sig_import_csv.emit(path)

    def _on_sim_scan(self) -> None:
        """选择 CSV 后逐点回放，模拟真实扫描过程"""
        from PyQt6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(
            self, "模拟扫描数据（逐点回放）", "scan_data_demo.csv", "CSV (*.csv)")
        if path:
            self.sig_sim_scan.emit(path)

    # ── 数据导出 ──

    def _create_export_card(self) -> QWidget:
        card, layout = create_card_section("数据导出")

        row = QHBoxLayout()
        btn_export = PushButton("导出CSV")
        btn_export.setToolTip("多次扫描时每轮导出为独立文件，文件名末尾追加 _1次、_2次…")
        btn_export.clicked.connect(self._on_export)
        row.addWidget(btn_export)

        btn_clear = PushButton("清除图表")
        btn_clear.clicked.connect(self._on_clear)
        row.addWidget(btn_clear)
        layout.addLayout(row)

        return card

    def _on_export(self) -> None:
        self.sig_export.emit()

    def _on_clear(self) -> None:
        self.sig_clear.emit()

    # ── 运行日志 ──

    def _create_log_card(self) -> QWidget:
        card, layout = create_card_section("运行日志")

        # 只读、可选中复制、不清空；块数上限与 LogBuffer 容量保持一致
        self._log_view = QPlainTextEdit()
        self._log_view.setReadOnly(True)
        self._log_view.setMaximumBlockCount(20000)
        self._log_view.setMinimumHeight(140)
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setPointSize(9)
        font.setStyleHint(QFont.StyleHint.Monospace)
        self._log_view.setFont(font)
        self._log_view.setToolTip("从程序启动开始记录；可选中后用 Ctrl+C 复制")
        layout.addWidget(self._log_view)

        return card

    def _setup_log_polling(self) -> None:
        """把日志缓冲接进日志控件：先补显已有内容，之后每 200ms 取增量。"""
        lines, self._log_cursor = log_buffer.since(0)
        self._log_view.setPlainText("\n".join(lines))
        self._log_timer = QTimer(self)
        self._log_timer.setInterval(200)
        self._log_timer.timeout.connect(self._append_new_logs)
        self._log_timer.start()

    def _append_new_logs(self) -> None:
        lines, self._log_cursor = log_buffer.since(self._log_cursor)
        if not lines:
            return
        bar = self._log_view.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 4
        self._log_view.appendPlainText("\n".join(lines))
        if at_bottom:
            # 原来停在底部才跟随滚动，用户向上翻看历史时不打扰
            bar.setValue(bar.maximum())
