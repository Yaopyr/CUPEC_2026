"""主窗口：布局 + 数据路由"""

import time

from PyQt6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout,
    QSplitter, QTabWidget, QMenuBar, QMenu, QFileDialog,
    QStatusBar, QMessageBox
)
from PyQt6.QtCore import Qt, pyqtSignal, QThread
from PyQt6.QtGui import QAction, QColor

from app.panels.control_panel import ControlPanel
from app.panels.waveform_panel import WaveformPanel
from app.panels.polar_panel import PolarPanel
from app.panels.analysis_panel import AnalysisPanel
from app.panels.import_viewer import ImportViewerDialog
from app.panels.ai_panel import AIPanel
from app.communication.serial_comm import SerialComm
from app.communication.base import BaseComm, CommunicationError
from app.models.data_store import DataStore, AnalysisWorker
from app.utils.logger import logger
from app.utils.protocol import DataParser, CsvImporter
from app.simulation.player import SimulationPlayer


class MainWindow(QMainWindow):

    WINDOW_TITLE = "CUPEC 2026 - 3通道 TMR 磁场扫描上位机"

    # B3 修复：扫描完成切回 GUI 线程
    _sig_scan_done = pyqtSignal()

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
        self._theme_dark = False  # 默认浅色

        # 核心组件
        self._store = DataStore()
        self._parser = DataParser()

        # 通信模块
        self._serial = SerialComm(self)
        self._active_comm: BaseComm | None = None

        # 扫描状态
        self._scanning = False
        self._scan_start_time = 0.0  # B4: 扫描开始时刻
        self._filter_on = True        # B7: 跟踪滤波状态,扫描期间使用
        self._import_viewer: ImportViewerDialog | None = None

        # 异步分析线程（缺陷检测 + 传感器标定）
        self._analysis_thread: QThread | None = None
        self._analysis_worker: AnalysisWorker | None = None

        # 模拟回放
        self._sim_player: SimulationPlayer | None = None
        self._sim_defects: list = []       # CSV 中预计算的缺陷结果
        self._sim_data: dict = {}          # 当前/最近一次模拟扫描的完整解析结果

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

        # 中间：波形 + 极坐标
        mid = QVBoxLayout()

        self._waveform = WaveformPanel()
        mid.addWidget(self._waveform, 2)

        self._polar = PolarPanel()
        self._polar.set_dark_theme(self._theme_dark)
        mid.addWidget(self._polar, 3)

        root.addLayout(mid, 3)

        # 右侧：数据分析 + AI 分析标签页
        self._right_tabs = QTabWidget()

        self._analysis = AnalysisPanel()
        self._analysis.set_request_callback(self._on_section_request)
        self._analysis.set_calibrate_callback(self._on_calibrate_sensors)
        self._right_tabs.addTab(self._analysis, "数据分析")

        self._ai_panel = AIPanel()
        self._ai_panel.set_data_store(self._store)
        self._right_tabs.addTab(self._ai_panel, "智能体")

        root.addWidget(self._right_tabs, 2)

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
        self._act_theme = QAction("深色模式", self)
        self._act_theme.triggered.connect(self._on_toggle_theme)
        vm.addAction(self._act_theme)
        vm.addSeparator()
        act_clear = QAction("清除图表", self)
        act_clear.triggered.connect(self._on_clear)
        vm.addAction(act_clear)
        vm.addSeparator()
        act_import = QAction("导入CSV分析", self)
        act_import.triggered.connect(self._on_import_csv_viewer)
        vm.addAction(act_import)

    # ── 信号 ──

    def _wire_signals(self):
        # 控制面板
        self._ctrl.sig_serial_connect.connect(self._on_serial_connect)
        self._ctrl.sig_serial_disconnect.connect(self._on_serial_disconnect)
        self._ctrl.sig_send_command.connect(self._on_send_command)
        self._ctrl.sig_filter_params.connect(self._on_filter_params)
        self._ctrl.sig_import_csv.connect(self._on_import_csv)
        self._ctrl.sig_sim_stop.connect(self._on_sim_stop)
        self._ctrl.sig_sim_scan.connect(self._on_sim_scan)
        self._ctrl.sig_sim_speed.connect(self._on_sim_speed)

        # AI 面板导入历史数据 → 主界面同步刷新
        self._ai_panel.data_imported.connect(self._on_history_data_imported)

        # 串口
        self._serial.data_received.connect(self._on_data)
        self._serial.connection_changed.connect(lambda v: self._on_conn_changed('serial', v))
        self._serial.error_occurred.connect(self._on_error)

        # 数据存储 — 缺陷检测结果由 AnalysisWorker 在工作线程完成后回传，
        # 不再直接连接 _store.defect_detected，避免主线程阻塞

        # B3: 扫描完成切回 GUI 线程
        self._sig_scan_done.connect(self._scan_complete)

    # ── 连接处理 ──

    def _on_serial_connect(self, port):
        try:
            self._serial.connect(port=port)
            self._active_comm = self._serial
            # 连接时重置波形面板：清掉历史数据(show_full)残留的聚焦视图范围，
            # 否则新实时数据会被旧 Y 轴范围压缩到贴边，看起来"波形不显示"
            self._waveform.clear()
        except CommunicationError as e:
            QMessageBox.warning(self, "串口连接失败", str(e))

    def _on_serial_disconnect(self):
        self._serial.disconnect()
        self._active_comm = None
        self._ctrl.set_connection_state('serial', False)

    def _on_conn_changed(self, conn_type, connected):
        self._ctrl.set_connection_state(conn_type, connected)
        if connected:
            self._status.showMessage(f"串口已连接 - 等待设备启动...")
        else:
            self._status.showMessage("已断开")

    def _on_refresh_ports(self):
        """手动刷新串口列表（视图菜单触发）"""
        self._ctrl.refresh_ports()

    def _on_send_command(self, cmd):
        if not self._active_comm:
            QMessageBox.warning(self, "未连接", "请先连接串口")
            return
        # 真实扫描启动：清除旧图表 + 恢复物理默认传感器偏移
        # （模拟导入只影响实例偏移，不污染后续真实扫描）
        if '"cmd":"scan' in cmd:
            self._on_sim_stop()  # 停止进行中的模拟回放，避免双写
            self._on_clear()
            self._polar.reset_sensor_offsets()
        try:
            self._active_comm.send(cmd)
        except CommunicationError as e:
            self._status.showMessage(f"发送失败: {e}")
            QMessageBox.warning(self, "发送失败", str(e))

    def _on_error(self, msg):
        self._status.showMessage(f"错误: {msg}")

    def _on_filter_params(self, deadzone, spike, alpha):
        """发送滤波器参数到 MCU"""
        from app.utils.protocol import CommandBuilder
        cmd = CommandBuilder.filter_params(deadzone=deadzone, spike=spike, alpha=alpha)
        self._on_send_command(cmd)

    # ── 数据解析与路由 ──

    def _on_data(self, line: str):
        result = self._parser.parse_line(line)
        if result is None:
            return

        typ, data = result

        if typ == 'boot_ready':
            if self._scanning:
                self._status.showMessage("警告: 设备在扫描中重启, 数据可能不完整")
            else:
                self._status.showMessage("设备就绪 - System ready")
                self._store.clear_scan()
                self._on_clear()
            return

        elif typ == 'idle':
            logger.debug(
                f"idle: B1={data.b1:.3f} B2={data.b2:.3f} B3={data.b3:.3f} "
                f"F={int(data.filter_on)} T={data.uptime_s}s"
            )
            self._store.add_idle(data)
            self._waveform.append(data.b1, data.b2, data.b3, data.filter_on, data.uptime_s)
            self._ctrl.set_filter_state(data.filter_on)
            self._filter_on = data.filter_on  # B7: 记录滤波状态,扫描时使用

        elif typ == 'scan':
            self._handle_scan_point(data)

        elif typ == 'scan_done':
            self._scanning = False
            self._sig_scan_done.emit()  # B3: 切回 GUI 线程

        elif typ == 'status':
            is_running = data.state == "Running"
            self._ctrl.set_scan_progress(data.scan_progress, is_running)
            self._status.showMessage(
                f"{data.state} "
                f"L={data.screw_mm:.1f}mm R={data.rotary_deg:.1f}deg "
                f"进度={data.scan_progress}%"
            )

    def _handle_scan_point(self, pt):
        """单个扫描点入库 + 实时推送（串口扫描与模拟回放共用管线）"""
        self._scanning = True
        self._waveform.enter_realtime()  # 若处于静态导入视图，切回实时模式
        if self._scan_start_time == 0.0:
            self._scan_start_time = time.monotonic()
        self._store.add_scan_point(pt)
        self._polar.add_point(pt)
        self._analysis.add_point(pt)  # 实时推送截面曲线
        elapsed = time.monotonic() - self._scan_start_time
        self._waveform.append(pt.b1, pt.b2, pt.b3, self._filter_on, elapsed)

    def _scan_complete(self):
        """扫描结束"""
        self._scan_start_time = 0.0  # B4: 重置计时
        self._status.showMessage(f"扫描完成 - 共 {len(self._store.scan_points)} 个采样点")

        # 更新极坐标图 (完整数据)
        self._polar.set_scan_data(self._store.scan_points)

        # 更新分析面板
        self._analysis.update_scan_data(self._store.scan_points)
        self._analysis.update_stats(self._store.compute_stats(self._analysis.current_sensor))

        # 缺陷检测 — 异步执行，避免阻塞 GUI
        self._start_async_defect_detection()

        self._ctrl.set_scan_progress(100, False)

    # ── 模拟模式 ──

    def _on_import_csv(self, path: str):
        """导入 CSV → 解析 → 直接显示完整结果（不再逐点模拟回放）"""
        try:
            data = CsvImporter.parse(path)
        except Exception as e:
            QMessageBox.warning(self, "导入失败", f"解析 CSV 出错:\n{e}")
            return

        points = data["points"]
        if not points:
            QMessageBox.information(self, "无数据", "CSV 中未找到扫描数据")
            return

        # 停止正在进行的模拟或扫描，并清除旧图表（开始模拟自动清空）
        self._on_sim_stop()
        if self._scanning:
            self._scanning = False
        self._on_clear()

        # 演示模式：真实未连接时伪装显示串口已连接（仅界面，不打开串口）
        if self._active_comm is None:
            self._ctrl.show_fake_connection("COM3")

        # 缓存预计算缺陷结果
        self._sim_defects = data["defects"]

        # 直接出结果：完整数据刷新 + 缺陷显示（与历史数据导入同一路径）
        self._on_history_data_imported(data)

        self._ctrl.set_scan_progress(100, False)
        self._status.showMessage(f"模拟完成 - 共 {len(points)} 个采样点")

    def _on_sim_stop(self):
        """停止模拟回放"""
        if self._sim_player:
            was_running = self._sim_player.is_running
            self._sim_player.stop()
            self._sim_player = None
            if was_running:
                self._scanning = False
                self._scan_start_time = 0.0
                self._ctrl.set_scan_progress(0, False)
                self._status.showMessage("已停止")
        self._ctrl.clear_fake_connection()

    # ── 模拟扫描（逐点回放，走真实扫描相同管线） ──

    def _on_sim_scan(self, path: str):
        """模拟扫描：加载 CSV 后按倍速逐点回放，模拟真实扫描过程"""
        try:
            data = CsvImporter.parse(path)
        except Exception as e:
            QMessageBox.warning(self, "模拟扫描失败", f"解析 CSV 出错:\n{e}")
            return

        points = data["points"]
        if not points:
            QMessageBox.information(self, "无数据", "CSV 中未找到扫描数据")
            return

        # 停止旧回放并清除旧图表（开始模拟自动清空）
        self._on_sim_stop()
        self._on_clear()

        # 演示模式：真实未连接时伪装显示串口已连接（仅界面，不打开串口）
        if self._active_comm is None:
            self._ctrl.show_fake_connection("COM3")

        self._sim_data = data
        self._sim_defects = data["defects"]

        # 应用 CSV 标定偏移（预补偿数据为全 0，仅影响当前极坐标实例）
        offsets = data.get("offsets") or {}
        if offsets:
            self._polar.set_sensor_offsets(offsets)

        self._sim_player = SimulationPlayer(points, speed=self._ctrl.sim_speed)
        self._sim_player.point_emitted.connect(self._handle_scan_point)
        self._sim_player.progress.connect(self._on_sim_progress)
        self._sim_player.finished.connect(self._on_sim_finished)
        self._sim_player.start()
        self._status.showMessage(
            f"模拟扫描中 - 共 {len(points)} 点 | 倍速 {self._ctrl.sim_speed}x")

    def _on_sim_progress(self, current: int, total: int):
        """回放进度 → 进度条"""
        self._ctrl.set_scan_progress(current / total * 100.0, True)

    def _on_sim_speed(self, speed: float):
        """回放中实时调倍速"""
        if self._sim_player:
            self._sim_player.set_speed(speed)
            self._status.showMessage(f"模拟回放倍速: {speed}x")

    def _on_sim_finished(self):
        """回放结束 → 与导入完成相同的收尾（全量刷新 + 缺陷显示/检测）"""
        self._sim_player = None
        self._scanning = False
        self._scan_start_time = 0.0
        # time_axis=True：波形横坐标用时间(s) 显示全程，与真实扫描保持一致
        self._on_history_data_imported(self._sim_data, time_axis=True)
        self._ctrl.set_scan_progress(100, False)
        self._status.showMessage(
            f"模拟扫描完成 - 共 {len(self._store.scan_points)} 个采样点")

    # ── 分析请求 ──

    def _on_section_request(self, sensor_idx, screw_target):
        """用户选择截面丝杆位置 → 发送 move_to 绝对定位命令"""
        from app.utils.protocol import CommandBuilder
        self._on_send_command(CommandBuilder.move_to(screw_target))

    def _on_calibrate_sensors(self) -> dict:
        """传感器互相关标定 — 异步执行，结果通过 _on_calibration_async_done 回传"""
        if not self._store.scan_points:
            return {
                "offsets": {1: 0.0, 2: 240.0, 3: 120.0},
                "quality": {2: 0.0, 3: 0.0},
            }
        self._start_async_calibration()
        # 立即返回占位值，实际结果由 set_calibration_result() 异步投递
        return {
            "offsets": {1: 0.0, 2: 240.0, 3: 120.0},
            "quality": {2: -1.0, 3: -1.0},  # -1 表示"计算中"
        }

    def _on_defects_found(self, defects: list):
        """交叉验证缺陷检测完成 → 分发结果到各面板"""
        self._polar.set_defects(defects)
        self._analysis.update_defects(defects)
        high = sum(1 for d in defects if d.confidence == "high")
        mid = sum(1 for d in defects if d.confidence == "medium")
        self._status.showMessage(
            f"扫描完成 - 共 {len(self._store.scan_points)} 点 | "
            f"缺陷: {len(defects)} ({high}高/{mid}中)"
        )

    # ── 异步分析（QThread） ──

    def _start_async_defect_detection(self, sensor_offsets: dict | None = None):
        """启动异步缺陷检测线程

        sensor_offsets: 传感器角度偏移。None=真实设备物理默认 {1:0,2:240,3:120}；
                        预补偿数据（CSV 导入）时传入 CSV 标定偏移（全 0）。
        """
        self._cleanup_analysis_thread()

        self._analysis_thread = QThread()
        self._analysis_worker = AnalysisWorker(self._store, sensor_offsets)
        self._analysis_worker.moveToThread(self._analysis_thread)

        self._analysis_thread.started.connect(self._analysis_worker.run_defects)
        self._analysis_worker.defects_done.connect(self._on_defects_found)
        self._analysis_worker.defects_done.connect(self._analysis_thread.quit)
        self._analysis_worker.defects_done.connect(self._analysis_worker.deleteLater)
        self._analysis_thread.finished.connect(self._analysis_thread.deleteLater)
        self._analysis_thread.finished.connect(lambda: setattr(self, '_analysis_thread', None))
        self._analysis_thread.finished.connect(lambda: setattr(self, '_analysis_worker', None))

        self._status.showMessage("缺陷检测中...")
        self._analysis_thread.start()

    def _start_async_calibration(self):
        """启动异步传感器标定线程"""
        self._cleanup_analysis_thread()

        self._analysis_thread = QThread()
        self._analysis_worker = AnalysisWorker(self._store)
        self._analysis_worker.moveToThread(self._analysis_thread)

        self._analysis_thread.started.connect(self._analysis_worker.run_calibration)
        self._analysis_worker.calibration_done.connect(self._on_calibration_async_done)
        self._analysis_worker.calibration_done.connect(self._analysis_thread.quit)
        self._analysis_worker.calibration_done.connect(self._analysis_worker.deleteLater)
        self._analysis_thread.finished.connect(self._analysis_thread.deleteLater)
        self._analysis_thread.finished.connect(lambda: setattr(self, '_analysis_thread', None))
        self._analysis_thread.finished.connect(lambda: setattr(self, '_analysis_worker', None))

        self._analysis_thread.start()

    def _on_calibration_async_done(self, result: dict):
        """异步标定完成 → 将结果投递给 AnalysisPanel"""
        self._analysis.set_calibration_result(result)

    def _cleanup_analysis_thread(self):
        """清理上一次分析线程（若仍在运行则等待完成）"""
        if self._analysis_thread and self._analysis_thread.isRunning():
            self._analysis_thread.quit()
            self._analysis_thread.wait(3000)  # 最多等 3 秒
        self._analysis_thread = None
        self._analysis_worker = None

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

        import csv

        # 标定数据（导出时同步执行：用户主动操作，阻塞可接受）
        calib = self._store.calibrate_sensor_offsets()

        # 缺陷数据 — 优先使用异步缓存的结��，无缓存时同步兜底
        defects = self._store.defect_results
        if not defects:
            defects = self._store.run_defect_detection()

        theory = {1: 0.0, 2: 240.0, 3: 120.0}

        with open(path, 'w', newline='', encoding='utf-8-sig') as f:
            w = csv.writer(f)

            # ── 标定节 ──
            w.writerow(["# === CALIBRATION ==="])
            w.writerow(["sensor_id", "offset_deg", "quality", "theory_offset", "delta"])
            for sid in (1, 2, 3):
                off = calib["offsets"].get(sid, 0.0)
                qual = calib["quality"].get(sid, None)
                t = theory[sid]
                w.writerow([sid, f"{off:.2f}",
                            f"{qual:.3f}" if isinstance(qual, (int, float)) else "-",
                            f"{t:.1f}", f"{off - t:.2f}"])

            # ── 缺陷节 ──
            w.writerow([])
            w.writerow(["# === DEFECTS ==="])
            w.writerow(["screw_start_mm", "screw_end_mm", "span_mm",
                        "angle_start_deg", "angle_end_deg", "span_deg",
                        "shape", "peak_gs", "confirming",
                        "confirming_sensors", "confidence", "sub_points"])
            for d in defects:
                w.writerow([f"{d.screw_start_mm:.2f}", f"{d.screw_end_mm:.2f}",
                            f"{d.span_mm:.2f}", f"{d.angle_start_deg:.1f}",
                            f"{d.angle_end_deg:.1f}", f"{d.span_deg:.1f}",
                            d.shape, f"{d.max_gs:.3f}", d.confirming,
                            "|".join(str(s) for s in d.confirming_sensors),
                            d.confidence, d.sub_points])

            # ── 扫描数据节 ──
            w.writerow([])
            w.writerow(["# === SCAN DATA ==="])
            w.writerow(["angle", "b1(Gs)", "b2(Gs)", "b3(Gs)", "screw_mm",
                        "s1_spike", "s2_spike", "s3_spike"])
            for row in arr:
                w.writerow([f"{row[0]:.3f}", f"{row[1]:.3f}",
                            f"{row[2]:.3f}", f"{row[3]:.3f}", f"{row[4]:.3f}",
                            f"{int(row[5])}", f"{int(row[6])}", f"{int(row[7])}"])

        self._status.showMessage(f"已导出: {path}")

    def _on_clear(self):
        self._store.clear_scan()
        self._scanning = False
        self._sim_defects = []  # 清空预计算缺陷缓存，避免复用旧数据
        self._waveform.clear()
        self._polar.clear()
        self._analysis.clear()
        self._ctrl.set_scan_progress(0, False)
        self._status.showMessage("已清除")

    def _on_import_csv_viewer(self):
        """打开导入CSV离线分析窗口"""
        if self._import_viewer is None:
            self._import_viewer = ImportViewerDialog(
                dark_theme=self._theme_dark,
                parent=self,
            )
            # 离线窗口导入历史数据 → 主界面同步刷新
            self._import_viewer.data_imported.connect(self._on_history_data_imported)
        self._import_viewer.show()
        self._import_viewer.raise_()
        self._import_viewer.activateWindow()

    def _on_history_data_imported(self, data: dict, time_axis: bool = False):
        """AI 面板 / 离线窗口导入历史数据后，同步刷新主界面。

        极坐标图、分析面板、缺陷列表与导入数据保持一致。
        time_axis=True 时波形 X 轴用时间(s) 显示全程（模拟扫描结束后使用），
        默认用采样点序号（导入历史数据时使用）。
        """
        pts = data.get("points") or []
        if not pts:
            return
        logger.info(f"[导入同步] 刷新主界面: {len(pts)} 点")

        # 清空并填充主 DataStore
        self._store.load_points(pts)
        defects = data.get("defects") or []
        if defects:
            self._store.set_defects(defects)

        # 应用标定偏移（与导入 CSV 逻辑一致，仅影响当前极坐标实例）
        offsets = data.get("offsets") or {}
        if offsets:
            self._polar.set_sensor_offsets(offsets)

        # 刷新极坐标图
        self._polar.set_scan_data(pts)
        if defects:
            self._polar.set_defects(defects)

        # 波形显示完整数据（模拟结束用时间轴，与真实扫描横坐标一致）
        self._waveform.show_full(pts, time_axis=time_axis)

        # 刷新分析面板
        self._analysis.update_scan_data(pts)
        self._analysis.update_stats(self._store.compute_stats(self._analysis.current_sensor))
        if defects:
            self._analysis.update_defects(defects)

        # CSV 无预计算缺陷时重新运行缺陷检测（传入 CSV 标定偏移，预补偿数据为全 0）
        if not defects:
            self._start_async_defect_detection(offsets or None)

        self._status.showMessage(f"已导入历史数据 - 共 {len(pts)} 个采样点")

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
        # 关闭前发送 stop 命令, 防止设备继续扫描
        if self._active_comm:
            try:
                self._active_comm.send('{"cmd":"stop"}')
            except Exception:
                pass
        self._serial.disconnect()
        self._on_sim_stop()  # 停止模拟回放定时器
        # 清理异步分析线程（quit 不等待，deleteLater 由事件循环处理）
        if self._analysis_thread and self._analysis_thread.isRunning():
            self._analysis_thread.quit()
        super().closeEvent(event)  # M: 确保 Qt 内部清理机制执行
        event.accept()
