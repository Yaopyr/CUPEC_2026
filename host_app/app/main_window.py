from typing import Optional
import csv
from datetime import datetime
from pathlib import Path

from PyQt6.QtWidgets import (
    QSplitter, QMessageBox, QLabel, QFileDialog,
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
)
from PyQt6.QtCore import Qt, QTimer

from qfluentwidgets import (
    FluentWindow, NavigationItemPosition, FluentIcon as FIF,
    SubtitleLabel, BodyLabel, CardWidget,
    LineEdit, PasswordLineEdit, TextEdit, PushButton, PrimaryPushButton,
)

from app import ai_manager
from app.notifications import notify_error, notify_warning, notify_info, notify_success
from app.communication.serial_comm import SerialComm
from app.communication.wifi_comm import WifiComm
from app.communication.base import BaseComm, CommunicationError
from app.models.data_store import DataStore, FIELD_B, FIELD_BX
from app.panels.control_panel import ControlPanel
from app.panels.heatmap_panel import HeatmapPanel
from app.panels.analysis_panel import AnalysisPanel
from app.panels.data_analysis import DataAnalysisInterface
from app.panels.ai_chat import FloatingAssistant
from app.widgets import create_card_section
from app.utils.protocol import (
    DataParser, CommandBuilder, ScanConfig, ScanPoint, PlatformConfig,
    IdleData, FirmwareMessage, OverflowWarning,
)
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
        control_panel.setMinimumWidth(480)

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
        splitter.setStretchFactor(0, 36)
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

        # AI 助手设置
        ai_card, ai_layout = create_card_section("AI 助手")
        form = QFormLayout()
        form.setSpacing(10)
        self._ai_url_edit = LineEdit()
        self._ai_url_edit.setPlaceholderText("https://.../v1/chat/completions")
        self._ai_key_edit = PasswordLineEdit()
        self._ai_key_edit.setPlaceholderText("sk-...")
        self._ai_model_edit = LineEdit()
        self._ai_model_edit.setPlaceholderText("模型名称")
        self._ai_system_prompt = TextEdit()
        self._ai_system_prompt.setFixedHeight(110)
        self._ai_analysis_prompt = TextEdit()
        self._ai_analysis_prompt.setFixedHeight(150)
        form.addRow("请求地址", self._ai_url_edit)
        form.addRow("API Key", self._ai_key_edit)
        form.addRow("模型", self._ai_model_edit)
        form.addRow("系统提示词", self._ai_system_prompt)
        form.addRow("分析提示词", self._ai_analysis_prompt)
        ai_layout.addLayout(form)
        ai_layout.addWidget(BodyLabel(
            "提示：分析提示词中的 {data_summary} 将被替换为扫描数据统计摘要"
        ))
        btn_row = QHBoxLayout()
        self._ai_reset_btn = PushButton("恢复默认")
        self._ai_save_btn = PrimaryPushButton("保存")
        btn_row.addStretch(1)
        btn_row.addWidget(self._ai_reset_btn)
        btn_row.addWidget(self._ai_save_btn)
        ai_layout.addLayout(btn_row)
        layout.addWidget(ai_card)

        self._ai_reset_btn.clicked.connect(self._on_ai_reset)
        self._ai_save_btn.clicked.connect(self._on_ai_save)
        self._load_ai_settings()

        layout.addStretch()

    # ── AI 设置 ──

    def _load_ai_settings(self) -> None:
        cfg = ai_manager.load_config()
        self._ai_url_edit.setText(cfg.get("api_url", ""))
        self._ai_key_edit.setText(cfg.get("api_key", ""))
        self._ai_model_edit.setText(cfg.get("model", ""))
        self._ai_system_prompt.setPlainText(cfg.get("system_prompt", ""))
        self._ai_analysis_prompt.setPlainText(cfg.get("analysis_prompt", ""))

    def _on_ai_reset(self) -> None:
        """恢复默认：只回填控件，不保存。"""
        self._ai_url_edit.clear()
        self._ai_key_edit.clear()
        self._ai_model_edit.clear()
        self._ai_system_prompt.setPlainText(ai_manager.DEFAULT_SYSTEM_PROMPT)
        self._ai_analysis_prompt.setPlainText(ai_manager.DEFAULT_ANALYSIS_PROMPT)

    def _on_ai_save(self) -> None:
        cfg = {
            "api_url": self._ai_url_edit.text().strip(),
            "api_key": self._ai_key_edit.text().strip(),
            "model": self._ai_model_edit.text().strip(),
            "system_prompt": self._ai_system_prompt.toPlainText(),
            "analysis_prompt": self._ai_analysis_prompt.toPlainText(),
        }
        try:
            ai_manager.save_config(cfg)
            notify_success(self, "已保存", "AI 设置已保存")
        except PermissionError as e:
            notify_error(self, "保存失败", str(e))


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

        # 多次扫描状态：_batch_cfg 非 None 表示一轮批量扫描正在推进。
        # 每轮完成的数据单独存一份，导出时按轮写成 _1次/_2次... 文件。
        self._batch_cfg: Optional[ScanConfig] = None
        self._batch_total: int = 0
        self._batch_index: int = 0
        self._batch_runs: list[list[ScanPoint]] = []
        self._awaiting_home: bool = False
        self._home_done_timer = QTimer(self)
        self._home_done_timer.setSingleShot(True)
        self._home_done_timer.timeout.connect(self._on_home_wait_timeout)

        logger.info("Application started")

    def switchTo(self, interface: QWidget) -> None:
        """切到测量控制页时禁用过渡动画——5 个 pyqtgraph 场景（热力图1 + 截面2 + 趋势2）每帧重绘导致抽动。"""
        if interface is self._measurement:
            self.stackedWidget.setAnimationEnabled(False)
            self.stackedWidget.setCurrentWidget(interface, popOut=False)
            self.stackedWidget.setAnimationEnabled(True)
        else:
            super().switchTo(interface)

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

        # 导航栏展开时以悬浮菜单覆盖内容（MENU 模式），不挤压页面
        self.navigationInterface.setMinimumExpandWidth(1_000_000)

        self._status_widget.show_message("就绪 — 请选择连接方式并连接设备", 5000)

        # AI 助手：数据分析页面的悬浮纸飞机一体面板（点击切换展开/收起）
        self._assistant = FloatingAssistant(self._data_analysis, self._data_store)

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
        if self._batch_cfg is not None:
            notify_warning(self, "扫描进行中", "请先终止当前扫描")
            return

        self._batch_cfg = cfg
        self._batch_total = max(1, int(cfg.repeat))
        self._batch_index = 0
        self._batch_runs = []
        self._control_panel.set_scanning(True)
        self._analysis_panel.set_follow_latest(True)
        logger.info(f"Scan batch started: {cfg}, repeat={self._batch_total}")
        if self._batch_total > 1:
            self._status_widget.show_message(
                f"多次扫描启动 — 共 {self._batch_total} 次，"
                f"第 2 次起自动归零"
            )
            notify_warning(
                self, "多次扫描",
                "第 2 次起每次扫描前会自动归零，"
                "请确认探针归零路径上不会与样品/夹具干涉",
            )
        self._begin_next_run()

    def _begin_next_run(self) -> None:
        """推进到下一轮：首轮直接扫描，后续轮先归零、收到 HOME,DONE 再扫描。"""
        cfg = self._batch_cfg
        if cfg is None:
            return
        if not self._comm or not self._comm.is_connected:
            self._abort_batch("连接已断开，扫描中止")
            return

        self._batch_index += 1
        if self._batch_index <= 1:
            self._start_current_run()
            return

        # 重新扫描前归零：固件归零成功后会输出 HOME,DONE（新固件经 WiFi 也能收到）
        self._awaiting_home = True
        self._status_widget.show_message(
            f"第 {self._batch_index}/{self._batch_total} 次扫描前归零，"
            f"等待 HOME,DONE..."
        )
        self._home_done_timer.start(self._home_wait_timeout_ms())
        try:
            self._comm.send(CommandBuilder.home(speed=self._control_panel.home_speed))
            logger.info(
                f"Home before run {self._batch_index}/{self._batch_total} "
                f"(speed={self._control_panel.home_speed} mm/s)"
            )
        except CommunicationError as e:
            self._abort_batch(f"归零命令发送失败: {e}")

    def _start_current_run(self) -> None:
        cfg = self._batch_cfg
        if cfg is None:
            return
        if not self._comm or not self._comm.is_connected:
            self._abort_batch("连接已断开，扫描中止")
            return

        try:
            self._data_store.start_scan()
            self._comm.send(CommandBuilder.scan(cfg))
            self._analysis_panel.set_follow_latest(True)
            if self._batch_total > 1:
                msg = (
                    f"第 {self._batch_index}/{self._batch_total} 次扫描进行中: "
                    f"X={cfg.x0_mm:.0f}-{cfg.x1_mm:.0f} "
                    f"Y={cfg.y0_mm:.0f}-{cfg.y1_mm:.0f}mm"
                )
            else:
                msg = (
                    f"扫描已启动: X={cfg.x0_mm:.0f}-{cfg.x1_mm:.0f} "
                    f"Y={cfg.y0_mm:.0f}-{cfg.y1_mm:.0f}mm"
                )
            self._status_widget.show_message(msg)
            logger.info(
                f"Scan run {self._batch_index}/{self._batch_total} started: {cfg}"
            )
        except CommunicationError as e:
            # 命令没能发出去(写超时等):必须把本地状态回滚，否则界面会永远停在
            # "扫描中"、开始按钮一直禁用(没有 SCAN,DONE 超时兜底)。
            self._data_store.stop_scan()
            self._abort_batch(f"扫描启动失败: {e}")

    def _home_wait_timeout_ms(self) -> int:
        """按归零速度与平台行程估算 HOME,DONE 等待上限（速度越慢等待越久）。"""
        pc = self._data_store.platform_config
        speed = max(0.5, self._control_panel.home_speed)
        margin = 20.0  # 固件 MOTOR_HOME_MARGIN_MM
        y_travel = abs(pc.y_max_mm - pc.y_min_mm) + margin
        search = max(pc.x_mm + margin, y_travel, pc.z_mm + margin)
        # Y 命中正止点后还要退回软件零点；用全程作保守估计（固件回退距离为 130mm）
        est_ms = int((search + y_travel) / speed * 1000.0 * 1.5) + 10_000
        return max(60_000, est_ms)

    def _on_home_done(self) -> None:
        if not self._awaiting_home:
            self._status_widget.show_message("归零完成", 3000)
            return
        self._home_done_timer.stop()
        self._awaiting_home = False
        logger.info(f"Home done, starting scan run {self._batch_index}/{self._batch_total}")
        self._start_current_run()

    def _on_home_wait_timeout(self) -> None:
        if not self._awaiting_home:
            return
        self._awaiting_home = False
        self._abort_batch(
            "等待归零完成超时，多次扫描已中止。"
            "WiFi 连接需固件支持向网络上报 HOME,DONE。"
        )

    def _archive_current_run(self) -> None:
        """中止/停止时把当前未完成的这一轮也保留下来，便于导出已采数据。"""
        if self._data_store.is_scanning and self._data_store.scan_points:
            self._batch_runs.append(list(self._data_store.scan_points))

    def _abort_batch(self, message: str) -> None:
        was_active = self._batch_cfg is not None
        self._home_done_timer.stop()
        self._awaiting_home = False
        self._archive_current_run()
        self._batch_cfg = None
        self._batch_total = 0
        self._batch_index = 0
        self._data_store.stop_scan()
        self._control_panel.set_scanning(False)
        self._analysis_panel.set_follow_latest(False)
        self._status_widget.show_message(message, 5000)
        logger.warning(f"Scan batch aborted: {message}")
        if was_active:
            notify_error(self, "扫描中止", message)

    def _on_stop_scan(self) -> None:
        self._home_done_timer.stop()
        self._awaiting_home = False
        if self._comm:
            try:
                self._comm.send(CommandBuilder.stop())
            except CommunicationError:
                pass
        self._archive_current_run()
        self._batch_cfg = None
        self._batch_total = 0
        self._batch_index = 0
        self._data_store.stop_scan()
        self._control_panel.set_scanning(False)
        self._analysis_panel.set_follow_latest(False)
        self._status_widget.show_message("扫描已终止")
        logger.info("Scan stopped by user")

    def _on_apply_config(self, cfg: PlatformConfig) -> None:
        self._data_store.update_platform_config(cfg)
        if self._comm and self._comm.is_connected:
            try:
                self._comm.send(CommandBuilder.config(cfg))
                self._status_widget.show_message(
                    f"平台配置已应用: X={cfg.x_mm} Y={cfg.y_min_mm:.0f}~{cfg.y_max_mm:.0f} Z={cfg.z_mm}", 3000
                )
            except CommunicationError as e:
                notify_error(self, "配置失败", str(e))
        else:
            self._status_widget.show_message("未连接设备，配置仅保存在本地", 3000)

    def _on_data_received(self, line: str) -> None:
        logger.debug(f"RX: {line}")

        if DataParser.is_home_done(line):
            self._on_home_done()
            return

        if DataParser.is_scan_done(line):
            self._finish_scan_run()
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
            # 固件扫描/归零失败时只报 ERROR、不一定发 SCAN,DONE；批量流程必须
            # 据此中止，否则会一直停在"扫描中"等待下一轮。
            if self._batch_cfg is not None and parsed.level == "ERROR":
                self._abort_batch(f"固件报错，扫描中止: {parsed.text}")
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

    def _finish_scan_run(self) -> None:
        """一轮扫描收到 SCAN,DONE：归档本轮数据并决定继续下一轮还是收尾。"""
        self._data_store.complete_scan()
        self._refresh_heatmap()
        self._refresh_analysis()

        if self._batch_cfg is None:
            # 批量流程已经中止（例如用户终止后迟到的 DONE）：只做界面收尾
            self._control_panel.set_scanning(False)
            self._analysis_panel.set_follow_latest(False)
            self._status_widget.show_message(
                f"扫描完成 — 共 {self._data_store.scan_count} 个数据点", 5000
            )
            return

        # 归档本轮（即使 0 点也保留，导出时按轮次对齐文件名）
        self._batch_runs.append(list(self._data_store.scan_points))
        points = self._data_store.scan_count
        total = self._batch_total
        idx = self._batch_index
        logger.info(f"Scan run {idx}/{total} completed: {points} points")

        if idx < total:
            self._status_widget.show_message(
                f"第 {idx}/{total} 次扫描完成（{points} 点），准备下一次", 5000
            )
            # 注意：这里不清空 DataStore，让上一轮热力图保留到归零结束；
            # 下一轮真正启动前 _start_current_run() 才 start_scan() 清空。
            self._begin_next_run()
            return

        total_points = sum(len(r) for r in self._batch_runs)
        self._batch_cfg = None
        self._batch_total = 0
        self._batch_index = 0
        self._control_panel.set_scanning(False)
        # 先做最后一次刷新(仍跟随 → 跳到最终最新切片),再恢复手动浏览
        self._analysis_panel.set_follow_latest(False)
        if total > 1:
            msg = f"{total} 次扫描全部完成 — 共 {total_points} 个数据点"
        else:
            msg = f"扫描完成 — 共 {points} 个数据点"
        self._status_widget.show_message(msg, 5000)
        logger.info(f"Scan batch completed: {total} run(s), {total_points} points")

    def _on_scan_point_added(self, point) -> None:
        total = self._data_store.scan_count
        if total % 20 == 0:
            self._refresh_heatmap()
            self._refresh_analysis()
            if self._batch_cfg is not None and self._batch_total > 1:
                msg = (f"第 {self._batch_index}/{self._batch_total} 次扫描中... "
                       f"{total} 点")
            else:
                msg = f"扫描中... {total} 点"
            self._status_widget.show_message(msg)

    def _refresh_heatmap(self) -> None:
        if self._data_store.baseline_enabled:
            x, y, grid_b = self._data_store.get_corrected_heatmap_data(FIELD_B)
            _, _, grid_bx = self._data_store.get_corrected_heatmap_data(FIELD_BX)
        else:
            x, y, grid_b = self._data_store.get_heatmap_data(FIELD_B)
            _, _, grid_bx = self._data_store.get_heatmap_data(FIELD_BX)
        if grid_b.size > 0:
            # 基线关闭时不显示上次拟合残留的 R²
            quality_b = (self._data_store.baseline_quality_for(FIELD_B)
                         if self._data_store.baseline_enabled else None)
            quality_bx = (self._data_store.baseline_quality_for(FIELD_BX)
                          if self._data_store.baseline_enabled else None)
            self._heatmap_panel.update_heatmaps(
                x, y, grid_b, grid_bx, quality_b, quality_bx)

    def _refresh_analysis(self) -> None:
        if self._data_store.baseline_enabled:
            stats_b = self._data_store.get_corrected_statistics(FIELD_B)
            stats_bx = self._data_store.get_corrected_statistics(FIELD_BX)
        else:
            stats_b = self._data_store.get_statistics(FIELD_B)
            stats_bx = self._data_store.get_statistics(FIELD_BX)
        self._analysis_panel.update_stats(stats_b, stats_bx)

        x, y, grid_raw_b = self._data_store.get_heatmap_data(FIELD_B)
        _, _, grid_raw_bx = self._data_store.get_heatmap_data(FIELD_BX)
        if grid_raw_b.size > 0:
            if self._data_store.baseline_enabled:
                _, _, corr_b = self._data_store.get_corrected_heatmap_data(FIELD_B)
                _, _, corr_bx = self._data_store.get_corrected_heatmap_data(FIELD_BX)
                self._analysis_panel.update_scan_data(
                    x, y, grid_raw_b, grid_raw_bx,
                    corrected_b=corr_b, corrected_bx=corr_bx,
                )
            else:
                self._analysis_panel.update_scan_data(x, y, grid_raw_b, grid_raw_bx)

        recent = self._data_store.scan_points[-self.MAX_TREND_POINTS:]
        bs = [p.b for p in recent]
        bxs = [p.bx for p in recent]
        if bs:
            self._analysis_panel.update_trend(bs, bxs)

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
            f"BZ: {data.field_gs:.3f} Gs | BX: {data.bx_gs:.3f} Gs | 滤波: {'开' if data.filter_on else '关'} | 窗口: {data.window_size}"
        )

    def _on_connection_changed(self, connected: bool) -> None:
        self._control_panel.set_connection_status(connected)
        if connected:
            self._status_widget.set_connection_text("已连接")
            self._status_widget.show_message("设备已连接", 3000)
        else:
            self._status_widget.set_connection_text("未连接")
            self._status_widget.show_message("设备已断开", 3000)
            # 归零等待期间 data_store.is_scanning 为 False,但批量流程仍在推进,
            # 因此同时检查 _batch_cfg，避免断线后界面卡在"扫描中"。
            if self._batch_cfg is not None or self._data_store.is_scanning:
                self._on_stop_scan()
                logger.warning("Auto-stopped scan due to disconnect")

    def _on_comm_error(self, msg: str) -> None:
        self._status_widget.show_message(f"错误: {msg}", 5000)
        logger.error(f"Communication error: {msg}")

    def _runs_for_export(self) -> list[list[ScanPoint]]:
        """导出用的按轮数据：已完成轮次 + 当前正在扫描的未归档轮次。"""
        runs = [list(r) for r in self._batch_runs]
        if (self._batch_cfg is not None and self._data_store.is_scanning
                and self._data_store.scan_points):
            runs.append(list(self._data_store.scan_points))
        if not runs and self._data_store.scan_points:
            runs = [list(self._data_store.scan_points)]
        return runs

    def _write_csv_file(self, path: Path, points: list[ScanPoint]) -> None:
        # 每轮独立拟合并映射，避免不同轮次共用同一张校正网格
        corrected_b = self._data_store.get_corrected_point_values_for(
            points, FIELD_B)
        corrected_bx = self._data_store.get_corrected_point_values_for(
            points, FIELD_BX)
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            # 主传感器列名用 BZ(旧版为 B):旧分析脚本需按新列名取值
            writer.writerow(["X(mm)", "Y(mm)", "Z(mm)", "BZ(Gs)", "BZ_corrected(Gs)",
                             "BX(Gs)", "BX_corrected(Gs)"])
            for i, p in enumerate(points):
                writer.writerow([
                    f"{p.x:.3f}", f"{p.y:.3f}", f"{p.z:.3f}",
                    f"{p.b:.3f}", f"{corrected_b[i]:.3f}",
                    f"{p.bx:.3f}", f"{corrected_bx[i]:.3f}",
                ])

    def _on_export_csv(self) -> None:
        runs = self._runs_for_export()
        if not runs or not any(runs):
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
            base = Path(path)
            # 单轮保持原文件名；多轮在文件名末尾追加 _1次/_2次...
            multi = len(runs) > 1
            suffix = base.suffix or ".csv"
            targets = [
                base.with_name(f"{base.stem}_{idx}次{suffix}") if multi else base
                for idx in range(1, len(runs) + 1)
            ]
            # QFileDialog 只确认了用户选中的那个路径；多轮文件名由后缀派生，
            # 已存在时需要单独确认，避免静默覆盖历史数据。
            if multi:
                existing = [p for p in targets if p.exists()]
                if existing and QMessageBox.question(
                    self, "文件已存在",
                    "以下文件已存在，是否覆盖？\n"
                    + "\n".join(p.name for p in existing),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                ) != QMessageBox.StandardButton.Yes:
                    return

            written: list[Path] = []
            for idx, (out_path, points) in enumerate(zip(targets, runs), start=1):
                self._write_csv_file(out_path, points)
                written.append(out_path)
                logger.info(
                    f"Data exported: {out_path} ({len(points)} points, run {idx})"
                )

            if multi:
                self._status_widget.show_message(
                    f"已导出 {len(written)} 个文件到: {written[0].parent}", 8000
                )
                notify_success(
                    self, "导出完成",
                    f"已按扫描次数导出 {len(written)} 个 CSV 文件到:\n"
                    f"{written[0].parent}\n"
                    f"文件名后缀: _1次 ~ _{len(written)}次",
                )
            else:
                self._status_widget.show_message(
                    f"数据已导出: {written[0]}", 5000
                )
        except Exception as e:
            notify_error(self, "导出失败", str(e))
            logger.error(f"Export failed: {e}")

    def _on_defect_mode_toggled(self, enabled: bool) -> None:
        if not self._comm or not self._comm.is_connected:
            # 未连接时命令无法下发,回弹勾选保持 UI 与固件状态一致
            self._control_panel.set_defect_checked(not enabled)
            self._status_widget.show_message("未连接设备，暗伤模式未生效", 3000)
            return
        try:
            cmd = CommandBuilder.defect_mode(enabled)
            self._comm.send(cmd)
            mode = "ON" if enabled else "OFF"
            self._status_widget.show_message(f"暗伤模式: {mode}", 3000)
            logger.info(f"Defect mode {mode}")
        except CommunicationError as e:
            notify_error(self, "发送失败", str(e))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_assistant"):
            self._assistant.clamp_to_parent()

    def closeEvent(self, event) -> None:
        if hasattr(self, "_assistant"):
            self._assistant.shutdown()  # 中止在途 AI 请求
        if self._comm and self._comm.is_connected:
            try:
                self._comm.send(CommandBuilder.stop())
            except Exception:
                pass
            self._comm.disconnect()
        logger.info("Application closed")
        super().closeEvent(event)
