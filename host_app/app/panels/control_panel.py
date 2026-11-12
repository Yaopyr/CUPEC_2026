"""测量控制面板 — 设备连接/电机/扫描/平台配置/导出/运行日志 6 张卡片。"""

from typing import Optional

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QButtonGroup, QCheckBox, QTabWidget, QGridLayout, QPlainTextEdit,
    QLineEdit,
)
from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QPalette

from qfluentwidgets import (
    PushButton, PrimaryPushButton,
    EditableComboBox, ComboBox, DoubleSpinBox as FluentDoubleSpinBox,
    RadioButton,
)

from app.notifications import notify_warning
from app.widgets import create_card_section
from app.utils.log_buffer import log_buffer
from app.utils.protocol import (
    CommandBuilder, ScanConfig, PlatformConfig, MAX_SCAN_POINTS, scan_estimate,
)


_LIGHT_INPUT_STYLE = """
QAbstractSpinBox, QDoubleSpinBox, QLineEdit, QPlainTextEdit,
EditableComboBox, ComboBox {
    color: #1A1A1A;
    background-color: #FFFFFF;
    selection-color: #FFFFFF;
    selection-background-color: #1976D2;
}
QAbstractSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus,
QPlainTextEdit:focus, EditableComboBox:focus, ComboBox:focus {
    color: #1A1A1A;
    background-color: #FFFFFF;
}
QAbstractSpinBox:disabled, QDoubleSpinBox:disabled, QLineEdit:disabled,
QPlainTextEdit:disabled, EditableComboBox:disabled, ComboBox:disabled {
    color: #6B7280;
    background-color: #F3F4F6;
}
ComboBox QAbstractItemView {
    color: #1A1A1A;
    background-color: #FFFFFF;
    selection-color: #FFFFFF;
    selection-background-color: #1976D2;
}
"""


class ReadableDoubleSpinBox(FluentDoubleSpinBox):
    """修复隐藏箭头后内部 QLineEdit 被压缩到 1px、数值不可见的问题。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self._fix_text_geometry)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fix_text_geometry()

    def setSymbolVisible(self, visible: bool) -> None:
        super().setSymbolVisible(visible)
        QTimer.singleShot(0, self._fix_text_geometry)

    def _fix_text_geometry(self) -> None:
        editor = self.findChild(QLineEdit)
        if editor is not None:
            editor.setGeometry(
                8, 1, max(1, self.width() - 16), max(1, self.height() - 2)
            )


# 保留原调用点名称，让本面板中的数字输入框统一使用修复版。
DoubleSpinBox = ReadableDoubleSpinBox


class ControlPanel(QWidget):
    connect_requested = pyqtSignal(str, dict)
    disconnect_requested = pyqtSignal()
    refresh_devices = pyqtSignal(str)
    command_send = pyqtSignal(str)
    scan_start = pyqtSignal(ScanConfig)
    scan_stop = pyqtSignal()
    config_apply = pyqtSignal(PlatformConfig)
    export_requested = pyqtSignal()
    defect_mode_toggled = pyqtSignal(bool)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._setup_ui()
        self._apply_light_input_style()
        self._setup_log_polling()

    def _apply_light_input_style(self) -> None:
        """固定输入控件的浅色文字，避免系统深色调色板造成白底白字。"""
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.WindowText, QColor("#1A1A1A"))
        palette.setColor(QPalette.ColorRole.Text, QColor("#1A1A1A"))
        palette.setColor(QPalette.ColorRole.ButtonText, QColor("#1A1A1A"))
        palette.setColor(QPalette.ColorRole.Base, QColor("#FFFFFF"))
        palette.setColor(QPalette.ColorRole.Window, QColor("#F7F7F7"))
        self.setPalette(palette)
        self.setStyleSheet(_LIGHT_INPUT_STYLE)

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        layout.addWidget(self._create_connection_group())
        layout.addWidget(self._create_motor_group())
        layout.addWidget(self._create_scan_group())
        layout.addWidget(self._create_config_group())
        layout.addWidget(self._create_export_group())
        layout.addWidget(self._create_log_group())
        layout.addStretch()

    def _create_connection_group(self) -> QWidget:
        card, layout = create_card_section("设备连接")

        self._conn_tabs = QTabWidget()
        self._conn_tabs.addTab(self._create_serial_tab(), "串口")
        self._conn_tabs.addTab(self._create_wifi_tab(), "WiFi")
        layout.addWidget(self._conn_tabs)

        self._status_label = QLabel("未连接")
        self._status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status_label.setStyleSheet(
            "color: #757575; font-weight: bold; padding: 6px 12px;"
            "border: 2px solid #BDBDBD; border-radius: 6px;"
            "background: #F5F5F5;"
        )
        layout.addWidget(self._status_label)

        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(6)

        self._connect_btn = PrimaryPushButton("连接")
        self._connect_btn.clicked.connect(self._on_connect)
        btn_layout.addWidget(self._connect_btn)

        self._disconnect_btn = PushButton("断开")
        self._disconnect_btn.setEnabled(False)
        self._disconnect_btn.clicked.connect(self._on_disconnect)
        btn_layout.addWidget(self._disconnect_btn)

        layout.addLayout(btn_layout)
        return card

    def _create_serial_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(4, 4, 4, 4)

        port_layout = QHBoxLayout()
        self._serial_port_combo = EditableComboBox()
        self._serial_port_combo.setPlaceholderText("选择串口...")
        port_layout.addWidget(self._serial_port_combo, 1)

        refresh_btn = PushButton("刷新")
        refresh_btn.clicked.connect(lambda: self.refresh_devices.emit("serial"))
        port_layout.addWidget(refresh_btn)
        layout.addLayout(port_layout)

        baud_layout = QHBoxLayout()
        baud_layout.addWidget(QLabel("波特率:"))
        self._baud_combo = ComboBox()
        self._baud_combo.addItems(["115200", "9600", "57600", "230400"])
        self._baud_combo.setCurrentText("115200")
        baud_layout.addWidget(self._baud_combo, 1)
        layout.addLayout(baud_layout)

        return w

    def _create_wifi_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(4, 4, 4, 4)

        host_layout = QHBoxLayout()
        host_layout.addWidget(QLabel("IP:"), 0)
        self._wifi_host_combo = EditableComboBox()
        self._wifi_host_combo.setPlaceholderText("输入 ESP32 的 IP 地址...")
        self._wifi_host_combo.addItems(["192.168.1.100", "192.168.4.1"])
        host_layout.addWidget(self._wifi_host_combo, 1)
        layout.addLayout(host_layout)

        port_layout = QHBoxLayout()
        port_layout.addWidget(QLabel("端口:"))
        self._wifi_port_combo = EditableComboBox()
        self._wifi_port_combo.addItems(["8888"])
        port_layout.addWidget(self._wifi_port_combo, 1)
        layout.addLayout(port_layout)

        hint = QLabel("确保 ESP32 与电脑在同一个局域网，查看串口输出获取 IP")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        return w

    def _create_motor_group(self) -> QWidget:
        card, layout = create_card_section("电机控制")

        btn_row = QHBoxLayout()
        home_btn = PushButton("归零")
        home_btn.clicked.connect(
            lambda: self.command_send.emit(
                CommandBuilder.home(speed=self._home_speed.value())
            )
        )
        stop_btn = PushButton("停止")
        stop_btn.clicked.connect(lambda: self.command_send.emit(CommandBuilder.stop()))
        btn_row.addWidget(home_btn)
        btn_row.addWidget(stop_btn)

        btn_row.addStretch(1)
        home_speed_label = QLabel("归零速度")
        btn_row.addWidget(home_speed_label)
        self._home_speed = DoubleSpinBox()
        self._home_speed.setRange(0.5, 100)
        self._home_speed.setDecimals(1)
        self._home_speed.setSingleStep(1.0)
        self._home_speed.setValue(20)
        self._home_speed.setSymbolVisible(False)
        self._home_speed.setSuffix(" mm/s")
        btn_row.addWidget(self._home_speed)
        layout.addLayout(btn_row)

        grid = QGridLayout()
        grid.setSpacing(3)

        self._move_spins = {}
        for (axis, row, col) in [("x", 0, 0), ("y", 0, 2), ("z", 1, 0)]:
            label = QLabel(axis.upper())
            grid.addWidget(label, row, col)

            dist = DoubleSpinBox()
            dist.setRange(-999, 999)
            dist.setDecimals(1)
            dist.setSingleStep(0.1)
            dist.setValue(0)
            dist.setSymbolVisible(False)
            dist.setSuffix(" mm")
            self._move_spins[axis] = dist
            grid.addWidget(dist, row, col + 1)

        speed_label = QLabel("速度")
        grid.addWidget(speed_label, 1, 2)
        self._move_speed = DoubleSpinBox()
        self._move_speed.setRange(0.5, 100)
        self._move_speed.setDecimals(1)
        self._move_speed.setSingleStep(1.0)
        self._move_speed.setValue(10)
        self._move_speed.setSymbolVisible(False)
        self._move_speed.setSuffix(" mm/s")
        grid.addWidget(self._move_speed, 1, 3)

        layout.addLayout(grid)

        move_btn = PushButton("移动")
        move_btn.clicked.connect(self._on_move)
        layout.addWidget(move_btn)

        return card

    def _create_scan_group(self) -> QWidget:
        card, layout = create_card_section("扫描控制")

        type_layout = QHBoxLayout()
        self._scan_type_group = QButtonGroup(self)
        self._point_radio = RadioButton("点扫描")
        self._line_radio = RadioButton("线扫描")
        self._line_radio.setChecked(True)
        self._scan_type_group.addButton(self._point_radio, 0)
        self._scan_type_group.addButton(self._line_radio, 1)
        type_layout.addWidget(self._point_radio)
        type_layout.addWidget(self._line_radio)
        layout.addLayout(type_layout)

        dir_layout = QHBoxLayout()
        self._dir_group = QButtonGroup(self)
        self._dir_x_radio = RadioButton("沿X轴")
        self._dir_y_radio = RadioButton("沿Y轴")
        self._dir_x_radio.setChecked(True)
        self._dir_group.addButton(self._dir_x_radio, 0)
        self._dir_group.addButton(self._dir_y_radio, 1)
        dir_layout.addWidget(self._dir_x_radio)
        dir_layout.addWidget(self._dir_y_radio)
        layout.addLayout(dir_layout)

        defect_layout = QHBoxLayout()
        self._defect_check = QCheckBox("暗伤模式 (窗口=3)")
        self._defect_check.setToolTip("开启后滤波器窗口从8缩小到3，保留暗伤信号锐度")
        self._defect_check.toggled.connect(lambda v: self.defect_mode_toggled.emit(v))
        defect_layout.addWidget(self._defect_check)
        defect_layout.addStretch()
        layout.addLayout(defect_layout)

        grid = QGridLayout()
        grid.setSpacing(3)

        def _add_spin(label, key, default, vmin, vmax, row, col,
                      is_int=False, step=None):
            lb = QLabel(label)
            grid.addWidget(lb, row, col)
            sp = DoubleSpinBox()
            sp.setRange(vmin, vmax)
            sp.setDecimals(0 if is_int else 1)
            sp.setSingleStep(step if step is not None else (100 if is_int else 0.1))
            sp.setValue(default)
            sp.setSymbolVisible(False)
            self._scan_spins[key] = sp
            grid.addWidget(sp, row, col + 1)

        self._scan_spins = {}
        _add_spin("X起点(mm)",    "x0",   0.0,   0.0,  999.0,  0, 0)
        _add_spin("X终点(mm)",    "x1", 150.0,   0.1, 999.0,  0, 2)
        _add_spin("X分辨率(mm)",  "resx",  0.1,  0.1,  10.0,  0, 4)
        _add_spin("扫描起始Y(mm)", "y0",   0.0,   0.0,  130.0,  1, 0)
        self._scan_spins["y0"].setToolTip(
            "归零后 Y 先移动到的绝对位置，随后从该处开始扫描。")
        # Y 的 0 是归零堵点(负止点)，130 是正止点(硬件限位)
        _add_spin("Y终点(mm)",    "y1", 130.0,   0.0,  130.0,  1, 2)
        self._scan_spins["y1"].setToolTip(
            "0 是归零堵点，130 是正止点。")
        _add_spin("Y分辨率(mm)",  "resy",  1.0,  0.1,  10.0,  1, 4)
        _add_spin("提离(mm)",      "z",     0.0,  0.0,  999.0,  2, 0)
        _add_spin("速度(mm/s)",  "speed", 10.0, 0.5, 100.0,  2, 2)
        self._scan_spins["speed"].setDecimals(1)
        self._scan_spins["speed"].setSingleStep(1.0)
        _add_spin("扫描次数",    "repeat",  1.0,  1.0,  20.0,  2, 4,
                  is_int=True, step=1.0)
        self._scan_spins["repeat"].setSuffix(" 次")
        self._scan_spins["repeat"].setToolTip(
            "同一组参数连续扫描的次数。从第 2 次起，每次扫描前自动归零；"
            "整批最后一次扫描结束后也会自动归零。")
        layout.addLayout(grid)

        # 点数/耗时预估：默认参数曾是 150×130@0.1mm = 195 万点，
        # 会在跑到 10 万点后静默丢数据，必须在启动前就让用户看到。
        self._scan_estimate = QLabel("")
        self._scan_estimate.setWordWrap(True)
        layout.addWidget(self._scan_estimate)
        for _sp in self._scan_spins.values():
            _sp.valueChanged.connect(self._update_scan_estimate)
        for _rb in (self._point_radio, self._line_radio,
                    self._dir_x_radio, self._dir_y_radio):
            _rb.toggled.connect(self._update_scan_estimate)
        self._update_scan_estimate()

        btn_row = QHBoxLayout()
        self._start_scan_btn = PrimaryPushButton("开始扫描")
        self._start_scan_btn.clicked.connect(self._on_start_scan)
        btn_row.addWidget(self._start_scan_btn)

        self._stop_scan_btn = PushButton("终止扫描")
        self._stop_scan_btn.setEnabled(False)
        self._stop_scan_btn.clicked.connect(self._on_stop_scan)
        btn_row.addWidget(self._stop_scan_btn)

        layout.addLayout(btn_row)
        return card

    def _create_config_group(self) -> QWidget:
        card, layout = create_card_section("平台配置")

        grid = QGridLayout()
        grid.setSpacing(3)
        self._config_spins = {}
        # Y 轴由硬件限位固定 0~130mm，界面不再提供下限/上限输入
        specs = [
            ("x",    "X行程(mm)", 150.0,   1.0,  9999.0, 0, 0),
            ("z",    "Z行程(mm)", 100.0,   1.0,  9999.0, 0, 2),
        ]
        for key, label, default, lo, hi, row, col in specs:
            grid.addWidget(QLabel(label), row, col)
            sp = DoubleSpinBox()
            sp.setRange(lo, hi)
            sp.setDecimals(1)
            sp.setSymbolVisible(False)
            sp.setValue(default)
            self._config_spins[key] = sp
            grid.addWidget(sp, row, col + 1)
        layout.addLayout(grid)

        apply_btn = PushButton("应用配置")
        apply_btn.clicked.connect(self._on_apply_config)
        layout.addWidget(apply_btn)

        return card

    def _create_export_group(self) -> QWidget:
        card, layout = create_card_section("数据导出")

        export_btn = PushButton("导出CSV")
        export_btn.setToolTip(
            "多次扫描时每轮导出为独立文件，文件名末尾追加 _1次、_2次…")
        export_btn.clicked.connect(self._on_export)
        layout.addWidget(export_btn)

        return card

    def _create_log_group(self) -> QWidget:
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

    def _on_connect(self) -> None:
        tab_idx = self._conn_tabs.currentIndex()
        if tab_idx == 0:
            port = self._current_serial_port()
            if not port:
                notify_warning(self, "错误", "请选择串口")
                return
            baud = int(self._baud_combo.currentText())
            self.connect_requested.emit("serial", {"port": port, "baud": baud})
        else:
            host = self._wifi_host_combo.currentText().strip()
            if not host:
                notify_warning(self, "错误", "请输入 ESP32 的 IP 地址")
                return
            port_text = self._wifi_port_combo.currentText().strip() or "8888"
            try:
                port = int(port_text)
                if not (1 <= port <= 65535):
                    raise ValueError
            except ValueError:
                notify_warning(self, "错误", "端口号无效，请输入 1-65535 的数字")
                return
            self.connect_requested.emit("wifi", {"host": host, "port": port})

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

    def _current_scan_config(self) -> ScanConfig:
        """从界面读取当前扫描参数（不做合法性校验，供预估/下发共用）。"""
        return ScanConfig(
            cmd="scan_point" if self._point_radio.isChecked() else "scan_line",
            x0_mm=self._scan_spins["x0"].value(),
            x1_mm=self._scan_spins["x1"].value(),
            y0_mm=self._scan_spins["y0"].value(),
            y1_mm=self._scan_spins["y1"].value(),
            z_mm=self._scan_spins["z"].value(),
            res_x_mm=self._scan_spins["resx"].value(),
            res_y_mm=self._scan_spins["resy"].value(),
            speed_mmps=self._scan_spins["speed"].value(),
            dir="y" if self._dir_y_radio.isChecked() else "x",
            repeat=int(self._scan_spins["repeat"].value()),
        )

    def _update_scan_estimate(self) -> None:
        try:
            cfg = self._current_scan_config()
            points, seconds = scan_estimate(cfg)
        except Exception:
            return
        minutes = max(seconds, 0.0) / 60.0
        if minutes < 60:
            time_text = f"约 {minutes:.0f} 分钟"
        elif minutes < 2880:
            time_text = f"约 {minutes / 60:.1f} 小时"
        else:
            time_text = f"约 {minutes / 1440:.1f} 天"
        text = f"预计 {points:,} 点，{time_text}（单轮）"
        if cfg.repeat > 1:
            text += f"，共 {cfg.repeat} 轮"
        over = points > MAX_SCAN_POINTS
        if over:
            text += f"\n⚠ 超过上位机上限 {MAX_SCAN_POINTS:,} 点，开始扫描会被拦截"
        self._scan_estimate.setText(text)
        self._scan_estimate.setStyleSheet(
            "color: #C62828;" if over else "color: #666666;")

    def _on_start_scan(self) -> None:
        x0 = self._scan_spins["x0"].value()
        x1 = self._scan_spins["x1"].value()
        y0 = self._scan_spins["y0"].value()
        y1 = self._scan_spins["y1"].value()
        along_y = self._dir_y_radio.isChecked()

        errors = []
        if along_y:
            # 快轴（Y）严格递增；慢轴（X）允许单列
            if y0 >= y1:
                errors.append("Y 起点必须小于终点")
            if x0 > x1:
                errors.append("X 起点不能大于 X 终点")
        else:
            # 沿 X 扫时 Y 是慢轴，y0 == y1 表示只扫一行（单行扫描），允许
            if x0 >= x1:
                errors.append("X 起点必须小于终点")
            if y0 > y1:
                errors.append("Y 起点不能大于 Y 终点")
        if errors:
            notify_warning(self, "扫描参数错误", "\n".join(errors))
            return

        scan_type = "scan_point" if self._point_radio.isChecked() else "scan_line"
        cfg = ScanConfig(
            cmd=scan_type,
            x0_mm=x0,
            x1_mm=x1,
            y0_mm=y0,
            y1_mm=y1,
            z_mm=self._scan_spins["z"].value(),
            res_x_mm=self._scan_spins["resx"].value(),
            res_y_mm=self._scan_spins["resy"].value(),
            speed_mmps=self._scan_spins["speed"].value(),
            dir="y" if along_y else "x",
            repeat=int(self._scan_spins["repeat"].value()),
        )
        self.scan_start.emit(cfg)

    def _on_stop_scan(self) -> None:
        self.scan_stop.emit()

    def _on_apply_config(self) -> None:
        # Y 轴范围固定 0~130mm（硬件限位），仍按协议下发 ymin/ymax
        cfg = PlatformConfig(
            x_mm=self._config_spins["x"].value(),
            y_min_mm=0.0,
            y_max_mm=130.0,
            z_mm=self._config_spins["z"].value(),
        )
        self.config_apply.emit(cfg)

    def _on_export(self) -> None:
        self.export_requested.emit()

    def set_connection_status(self, connected: bool) -> None:
        if connected:
            self._status_label.setText("已连接")
            self._status_label.setStyleSheet(
                "color: #2E7D32; font-weight: bold; padding: 6px 12px;"
                "border: 2px solid #4CAF50; border-radius: 6px;"
                "background: #E8F5E9;"
            )
            self._connect_btn.setEnabled(False)
            self._disconnect_btn.setEnabled(True)
        else:
            self._status_label.setText("未连接")
            self._status_label.setStyleSheet(
                "color: #757575; font-weight: bold; padding: 6px 12px;"
                "border: 2px solid #BDBDBD; border-radius: 6px;"
                "background: #F5F5F5;"
            )
            self._connect_btn.setEnabled(True)
            self._disconnect_btn.setEnabled(False)

    def set_scanning(self, scanning: bool) -> None:
        self._start_scan_btn.setEnabled(not scanning)
        self._stop_scan_btn.setEnabled(scanning)
        # 扫描期间锁定次数控件：本轮批次的参数在启动时已经取走
        self._scan_spins["repeat"].setEnabled(not scanning)

    @property
    def home_speed(self) -> float:
        """电机控制卡片里的归零速度，多次扫描自动归零时沿用该值。"""
        return self._home_speed.value()

    def set_defect_checked(self, checked: bool) -> None:
        """回写暗伤模式勾选状态(不触发 toggled 信号),用于未连接时回弹"""
        self._defect_check.blockSignals(True)
        self._defect_check.setChecked(checked)
        self._defect_check.blockSignals(False)

    def update_serial_ports(self, ports: list[tuple[str, str]]) -> None:
        """刷新串口下拉：显示“设备名 — 描述”，选中项按设备名恢复。"""
        current = self._current_serial_port()
        self._serial_port_combo.clear()
        for device, label in ports:
            self._serial_port_combo.addItem(label, userData=device)
        if not current:
            return
        index = self._serial_port_combo.findData(current)
        if index >= 0:
            self._serial_port_combo.setCurrentIndex(index)
        else:
            # 端口已消失/用户手输：保留文本但不再作为列表项，避免残留裸设备名条目
            self._serial_port_combo.setText(current)

    def _current_serial_port(self) -> str:
        """当前串口：优先取下拉条目的设备名，手输文本时回退到文本。"""
        device = self._serial_port_combo.currentData()
        if device:
            return str(device)
        return self._serial_port_combo.currentText().strip()
