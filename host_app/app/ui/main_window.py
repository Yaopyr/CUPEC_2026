"""主窗口：四页导航 + 业务路由（串口、模拟回放、分析、导出）。"""

import csv
import time

from PyQt6.QtCore import QSize, QThread, QTimer
from PyQt6.QtWidgets import QFileDialog, QVBoxLayout, QWidget
from qfluentwidgets import FluentIcon as FIF, FluentWindow, NavigationItemPosition

from app.communication.base import BaseComm, CommunicationError
from app.communication.serial_comm import SerialComm
from app.models.data_store import AnalysisWorker, DataStore
from app.simulation.player import SimulationPlayer
from app.ui.notifications import (
    notify_error, notify_info, notify_success, notify_warning,
)
from app.ui.pages.agent import AgentPage
from app.ui.pages.data_analysis import DataAnalysisPage
from app.ui.pages.measurement import MeasurementPage
from app.ui.pages.settings import SettingsPage
from app.ui.status_bar import StatusBar
from app.utils.logger import logger
from app.utils.protocol import CommandBuilder, CsvImporter, DataParser


class MainWindow(FluentWindow):
    """Fluent 主窗口 — 四个页面共享同一条数据管线。"""

    MIN_WINDOW_SIZE = QSize(1280, 720)
    WINDOW_TITLE = "CUPEC 2026 — 三通道 TMR 磁场扫描控制台"
    ANALYSIS_REFRESH_MS = 1000

    def __init__(self) -> None:
        super().__init__()
        self.setMicaEffectEnabled(False)
        self.setWindowTitle(self.WINDOW_TITLE)
        self.resize(1600, 900)
        self.setMinimumSize(self.MIN_WINDOW_SIZE)

        # 核心组件
        self._store = DataStore()
        self._parser = DataParser()

        # 通信模块
        self._serial = SerialComm(self)
        self._active_comm: BaseComm | None = None

        # 扫描状态
        self._scanning = False
        self._scan_start_time = 0.0
        self._filter_on = True

        # 模拟回放
        self._sim_player: SimulationPlayer | None = None
        self._sim_data: dict = {}

        # 异步分析线程（缺陷检测 + 传感器标定）
        self._analysis_thread: QThread | None = None
        self._analysis_worker: AnalysisWorker | None = None

        # 扫描中 1s 节流刷新数据分析页
        self._scan_refresh_timer = QTimer(self)
        self._scan_refresh_timer.setInterval(self.ANALYSIS_REFRESH_MS)
        self._scan_refresh_timer.timeout.connect(self._refresh_scan_views)

        self._build_pages()
        self._wire_signals()
        self._status.show_message("就绪 - 请连接设备")

    # ── UI ──

    def _build_pages(self) -> None:
        self._status = StatusBar()
        self._measurement = MeasurementPage(self._status)
        self._data_analysis = DataAnalysisPage(self._store)
        self._agent = AgentPage()
        self._settings = SettingsPage()

        self._agent.ai_panel.set_data_store(self._store)

        self._measurement.setObjectName("measurementInterface")
        self._data_analysis.setObjectName("dataAnalysisInterface")
        self._agent.setObjectName("agentInterface")
        self._settings.setObjectName("settingsInterface")

        self.addSubInterface(self._measurement, FIF.IOT, "测量控制")
        self.addSubInterface(self._data_analysis, FIF.DOCUMENT, "数据分析")
        self.addSubInterface(self._agent, FIF.ROBOT, "智能体")
        self.addSubInterface(self._settings, FIF.SETTING, "设置",
                             NavigationItemPosition.BOTTOM)

        self._install_status_bar()

    def _install_status_bar(self) -> None:
        """FluentWindow 没有 QStatusBar，把状态栏放在内容区底部。"""
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.widgetLayout.removeWidget(self.stackedWidget)
        layout.addWidget(self.stackedWidget, 1)
        layout.addWidget(self._status)
        self.widgetLayout.addWidget(container)

    # ── 信号 ──

    def _wire_signals(self) -> None:
        ctrl = self._measurement.control
        ctrl.sig_serial_connect.connect(self._on_serial_connect)
        ctrl.sig_serial_disconnect.connect(self._on_serial_disconnect)
        ctrl.sig_send_command.connect(self._on_send_command)
        ctrl.sig_filter_params.connect(self._on_filter_params)
        ctrl.sig_import_csv.connect(self._on_import_csv)
        ctrl.sig_sim_stop.connect(self._on_sim_stop)
        ctrl.sig_sim_scan.connect(self._on_sim_scan)
        ctrl.sig_sim_speed.connect(self._on_sim_speed)
        ctrl.sig_export.connect(self._on_export)
        ctrl.sig_clear.connect(self._on_clear)

        # 数据分析页请求
        self._data_analysis.analysis.set_request_callback(self._on_section_request)
        self._data_analysis.analysis.set_calibrate_callback(self._on_calibrate_sensors)
        self._data_analysis.import_requested.connect(self._on_import_requested)

        # 智能体 / 设置
        self._agent.ai_panel.data_imported.connect(self._on_history_data_imported)
        self._settings.config_saved.connect(self._agent.ai_panel.reload_config)

        # 串口
        self._serial.data_received.connect(self._on_data)
        self._serial.connection_changed.connect(
            lambda v: self._on_conn_changed("serial", v))
        self._serial.error_occurred.connect(self._on_error)

    # ── 连接处理 ──

    def _on_serial_connect(self, port: str) -> None:
        try:
            self._serial.connect(port=port)
        except CommunicationError as e:
            notify_error(self, "串口连接失败", str(e))
            return
        self._active_comm = self._serial
        # 清掉历史数据残留的聚焦视图范围，避免新实时数据被旧 Y 轴范围压缩
        self._measurement.waveform.clear()

    def _on_serial_disconnect(self) -> None:
        self._serial.disconnect()
        self._active_comm = None
        self._measurement.control.set_connection_state("serial", False)
        self._status.set_connection_text("未连接")

    def _on_conn_changed(self, conn_type: str, connected: bool) -> None:
        self._measurement.control.set_connection_state(conn_type, connected)
        self._status.set_connection_text("串口已连接" if connected else "未连接")
        self._status.show_message(
            "串口已连接 - 等待设备启动..." if connected else "已断开")

    def _on_send_command(self, cmd: str) -> None:
        if not self._active_comm:
            notify_warning(self, "未连接", "请先连接串口")
            return
        # 真实扫描启动：停止回放、清除旧图表、恢复物理默认传感器偏移
        if '"cmd":"scan' in cmd:
            self._on_sim_stop()
            self._on_clear()
            self._measurement.polar.reset_sensor_offsets()
        try:
            self._active_comm.send(cmd)
        except CommunicationError as e:
            self._status.show_message(f"发送失败: {e}")
            notify_error(self, "发送失败", str(e))

    def _on_error(self, msg: str) -> None:
        self._status.show_message(f"错误: {msg}")

    def _on_filter_params(self, deadzone: float, spike: float, alpha: float) -> None:
        """发送滤波器参数到 MCU"""
        self._on_send_command(CommandBuilder.filter_params(
            deadzone=deadzone, spike=spike, alpha=alpha))

    # ── 数据解析与路由 ──

    def _on_data(self, line: str) -> None:
        result = self._parser.parse_line(line)
        if result is None:
            return

        typ, data = result

        if typ == "boot_ready":
            if self._scanning:
                self._status.show_message("警告: 设备在扫描中重启, 数据可能不完整")
            else:
                self._status.show_message("设备就绪 - System ready")
                self._store.clear_scan()
                self._on_clear()
            return

        if typ == "idle":
            logger.debug(
                f"idle: B1={data.b1:.3f} B2={data.b2:.3f} B3={data.b3:.3f} "
                f"F={int(data.filter_on)} T={data.uptime_s}s"
            )
            self._store.add_idle(data)
            self._measurement.waveform.append(
                data.b1, data.b2, data.b3, data.filter_on, data.uptime_s)
            self._measurement.control.set_filter_state(data.filter_on)
            self._filter_on = data.filter_on
            self._status.set_connection_text(
                f"B1={data.b1:.3f} B2={data.b2:.3f} B3={data.b3:.3f} "
                f"滤波={'开' if data.filter_on else '关'}")

        elif typ == "scan":
            self._handle_scan_point(data)

        elif typ == "scan_done":
            self._scanning = False
            self._scan_complete()

        elif typ == "status":
            is_running = data.state == "Running"
            self._measurement.control.set_scan_progress(
                data.scan_progress, is_running)
            self._status.show_message(
                f"{data.state} "
                f"L={data.screw_mm:.1f}mm R={data.rotary_deg:.1f}deg "
                f"进度={data.scan_progress}%"
            )

    def _handle_scan_point(self, pt) -> None:
        """单个扫描点入库 + 实时推送（串口扫描与模拟回放共用管线）"""
        self._scanning = True
        self._measurement.waveform.enter_realtime()
        if self._scan_start_time == 0.0:
            self._scan_start_time = time.monotonic()
        self._store.add_scan_point(pt)
        self._measurement.polar.add_point(pt)
        self._data_analysis.analysis.add_point(pt)  # 实时推送截面曲线
        elapsed = time.monotonic() - self._scan_start_time
        self._measurement.waveform.append(
            pt.b1, pt.b2, pt.b3, self._filter_on, elapsed)
        if not self._scan_refresh_timer.isActive():
            self._scan_refresh_timer.start()

    def _refresh_scan_views(self) -> None:
        """扫描中 1s 节流刷新热力图与统计。

        截面曲线由 AnalysisPanel 自己的 500ms 定时器增量刷新；
        这里不调用 DataAnalysisPage.refresh()，因为它会把面板的点列表
        指向 store 的同一个 list，随后的 add_point 会重复写库。
        """
        if not self._store.scan_points:
            return
        sensor = self._data_analysis.analysis.sensor_index
        grid, angles, screws, _, _ = self._store.get_heatmap_grid(sensor)
        if grid is None:
            return
        self._data_analysis.heatmap.update_heatmap(screws, angles, grid)
        self._data_analysis.analysis.update_stats(
            self._store.compute_stats(sensor))

    def _scan_complete(self) -> None:
        """扫描结束"""
        self._scan_refresh_timer.stop()
        self._scan_start_time = 0.0
        self._status.show_message(
            f"扫描完成 - 共 {len(self._store.scan_points)} 个采样点")

        self._measurement.polar.set_scan_data(self._store.scan_points)
        self._data_analysis.refresh(self._store.defect_results)

        # 缺陷检测 — 异步执行，避免阻塞 GUI
        self._start_async_defect_detection()

        self._measurement.control.set_scan_progress(100, False)

    # ── CSV 导入 / 模拟模式 ──

    def _on_import_requested(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "导入CSV模拟数据", "", "CSV (*.csv)")
        if path:
            self._on_import_csv(path)

    def _on_import_csv(self, path: str) -> None:
        """导入 CSV → 解析 → 直接显示完整结果（不再逐点模拟回放）"""
        try:
            data = CsvImporter.parse(path)
        except Exception as e:
            logger.error(f"CSV 解析失败: {e}")
            notify_error(self, "导入失败", f"解析 CSV 出错:\n{e}")
            return

        points = data["points"]
        if not points:
            notify_info(self, "无数据", "CSV 中未找到扫描数据")
            return

        # 停止正在进行的模拟或扫描，并清除旧图表（开始模拟自动清空）
        self._stop_active_scan()
        self._on_sim_stop()
        self._on_clear()

        # 演示模式：真实未连接时伪装显示串口已连接（仅界面，不打开串口）
        if self._active_comm is None:
            self._measurement.control.show_fake_connection("COM3")

        self._on_history_data_imported(data)

        self._measurement.control.set_scan_progress(100, False)
        self._status.show_message(f"模拟完成 - 共 {len(points)} 个采样点")

    def _stop_active_scan(self) -> None:
        """停止正在进行的真实串口扫描或模拟回放（未在扫描时直接返回）。"""
        if not self._scanning:
            return
        # 真实串口扫描：先让设备停发 scan 行
        if self._active_comm and self._active_comm.is_connected:
            try:
                self._active_comm.send('{"cmd":"stop"}')
            except Exception as e:
                logger.warning(f"停止扫描命令发送失败: {e}")
        self._on_sim_stop()
        self._scanning = False
        self._scan_start_time = 0.0
        self._scan_refresh_timer.stop()
        self._measurement.control.set_scan_progress(0, False)

    def _on_sim_stop(self) -> None:
        """停止模拟回放"""
        if self._sim_player:
            was_running = self._sim_player.is_running
            self._sim_player.stop()
            self._sim_player = None
            if was_running:
                self._scanning = False
                self._scan_start_time = 0.0
                self._scan_refresh_timer.stop()
                self._measurement.control.set_scan_progress(0, False)
                self._status.show_message("已停止")
        self._measurement.control.clear_fake_connection()

    def _on_sim_scan(self, path: str) -> None:
        """模拟扫描：加载 CSV 后按倍速逐点回放，模拟真实扫描过程"""
        try:
            data = CsvImporter.parse(path)
        except Exception as e:
            logger.error(f"CSV 解析失败: {e}")
            notify_error(self, "模拟扫描失败", f"解析 CSV 出错:\n{e}")
            return

        points = data["points"]
        if not points:
            notify_info(self, "无数据", "CSV 中未找到扫描数据")
            return

        # 停止旧回放并清除旧图表（开始模拟自动清空）
        self._on_sim_stop()
        self._on_clear()

        # 演示模式：真实未连接时伪装显示串口已连接（仅界面，不打开串口）
        if self._active_comm is None:
            self._measurement.control.show_fake_connection("COM3")

        self._sim_data = data

        # 应用 CSV 标定偏移（预补偿数据为全 0，仅影响当前极坐标实例）
        offsets = data.get("offsets") or {}
        if offsets:
            self._measurement.polar.set_sensor_offsets(offsets)

        speed = self._measurement.control.sim_speed
        self._sim_player = SimulationPlayer(points, speed=speed)
        self._sim_player.point_emitted.connect(self._handle_scan_point)
        self._sim_player.progress.connect(self._on_sim_progress)
        self._sim_player.finished.connect(self._on_sim_finished)
        self._sim_player.start()
        self._status.show_message(
            f"模拟扫描中 - 共 {len(points)} 点 | 倍速 {speed}x")

    def _on_sim_progress(self, current: int, total: int) -> None:
        """回放进度 → 进度条"""
        if total > 0:
            self._measurement.control.set_scan_progress(
                current / total * 100.0, True)

    def _on_sim_speed(self, speed: float) -> None:
        """回放中实时调倍速"""
        if self._sim_player:
            self._sim_player.set_speed(speed)
            self._status.show_message(f"模拟回放倍速: {speed}x")

    def _on_sim_finished(self) -> None:
        """回放结束 → 与导入完成相同的收尾（全量刷新 + 缺陷显示/检测）"""
        self._sim_player = None
        self._scanning = False
        self._scan_start_time = 0.0
        # time_axis=True：波形横坐标用时间(s) 显示全程，与真实扫描保持一致
        self._on_history_data_imported(self._sim_data, time_axis=True)
        self._measurement.control.set_scan_progress(100, False)
        self._status.show_message(
            f"模拟扫描完成 - 共 {len(self._store.scan_points)} 个采样点")

    # ── 分析请求 ──

    def _on_section_request(self, sensor_idx: int, screw_target: float) -> None:
        """用户选择截面丝杆位置 → 发送 move_to 绝对定位命令"""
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

    def _on_defects_found(self, defects: list) -> None:
        """交叉验证缺陷检测完成 → 分发结果到各面板。

        这里只更新缺陷列表，不做整页 refresh：结果可能迟到（用户已开始下一轮
        扫描），refresh 会把分析面板的点列表重新指向 store 的内部 list，
        导致后续每个扫描点被 store 和面板各 append 一次。
        """
        self._measurement.polar.set_defects(defects)
        self._data_analysis.analysis.update_defects(defects)
        high = sum(1 for d in defects if d.confidence == "high")
        mid = sum(1 for d in defects if d.confidence == "medium")
        self._status.show_message(
            f"扫描完成 - 共 {len(self._store.scan_points)} 点 | "
            f"缺陷: {len(defects)} ({high}高/{mid}中)"
        )

    # ── 异步分析（QThread） ──

    def _start_async_defect_detection(self, sensor_offsets: dict | None = None) -> None:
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
        self._analysis_thread.finished.connect(
            lambda: setattr(self, "_analysis_thread", None))
        self._analysis_thread.finished.connect(
            lambda: setattr(self, "_analysis_worker", None))

        self._status.show_message("缺陷检测中...")
        self._analysis_thread.start()

    def _start_async_calibration(self) -> None:
        """启动异步传感器标定线程"""
        self._cleanup_analysis_thread()

        self._analysis_thread = QThread()
        self._analysis_worker = AnalysisWorker(self._store)
        self._analysis_worker.moveToThread(self._analysis_thread)

        self._analysis_thread.started.connect(self._analysis_worker.run_calibration)
        self._analysis_worker.calibration_done.connect(
            self._on_calibration_async_done)
        self._analysis_worker.calibration_done.connect(self._analysis_thread.quit)
        self._analysis_worker.calibration_done.connect(
            self._analysis_worker.deleteLater)
        self._analysis_thread.finished.connect(self._analysis_thread.deleteLater)
        self._analysis_thread.finished.connect(
            lambda: setattr(self, "_analysis_thread", None))
        self._analysis_thread.finished.connect(
            lambda: setattr(self, "_analysis_worker", None))

        self._analysis_thread.start()

    def _on_calibration_async_done(self, result: dict) -> None:
        """异步标定完成 → 将结果投递给分析面板"""
        self._data_analysis.set_calibration_result(result)

    def _cleanup_analysis_thread(self) -> None:
        """清理上一次分析线程（若仍在运行则等待完成）"""
        if self._analysis_thread and self._analysis_thread.isRunning():
            self._analysis_thread.quit()
            self._analysis_thread.wait(3000)  # 最多等 3 秒
        self._analysis_thread = None
        self._analysis_worker = None

    # ── 导出 ──

    def _write_export(self, path: str) -> None:
        """把当前扫描数据写成三节 CSV（标定 / 缺陷 / 扫描数据）。"""
        arr = self._store.get_scan_numpy()

        # 标定数据（导出时同步执行：用户主动操作，阻塞可接受）
        calib = self._store.calibrate_sensor_offsets()

        # 缺陷数据 — 优先使用异步缓存的结果，无缓存时同步兜底
        defects = self._store.defect_results
        if not defects:
            defects = self._store.run_defect_detection()

        theory = {1: 0.0, 2: 240.0, 3: 120.0}

        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)

            # ── 标定节 ──
            w.writerow(["# === CALIBRATION ==="])
            w.writerow(["sensor_id", "offset_deg", "quality",
                        "theory_offset", "delta"])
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

    def _on_export(self) -> None:
        if self._store.get_scan_numpy().size == 0:
            notify_info(self, "无数据", "暂无扫描数据可导出")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出CSV", "scan_data.csv", "CSV (*.csv)")
        if not path:
            return
        try:
            self._write_export(path)
        except Exception as e:
            logger.error(f"导出失败: {e}", exc_info=True)
            notify_error(self, "导出失败", str(e))
            return
        self._status.show_message(f"已导出: {path}")
        notify_success(self, "导出成功", f"已保存到:\n{path}")

    # ── 清除 / 历史数据 ──

    def _on_clear(self) -> None:
        self._scan_refresh_timer.stop()
        self._store.clear_scan()
        self._scanning = False
        self._measurement.waveform.clear()
        self._measurement.polar.clear()
        self._data_analysis.clear_views()
        self._measurement.control.set_scan_progress(0, False)
        self._status.show_message("已清除")

    def _on_history_data_imported(self, data: dict,
                                  time_axis: bool = False) -> None:
        """历史数据（CSV 导入 / 模拟回放结束）导入后，同步刷新主界面。

        极坐标图、分析面板、缺陷列表与导入数据保持一致。
        time_axis=True 时波形 X 轴用时间(s) 显示全程（模拟扫描结束后使用），
        默认用采样点序号（导入历史数据时使用）。
        """
        pts = data.get("points") or []
        if not pts:
            return

        # 扫描/回放中导入会打乱数据管线，先停止当前扫描再继续
        if self._scanning:
            self._stop_active_scan()
            self._status.show_message("已停止当前扫描 - 正在导入历史数据")

        logger.info(f"[导入同步] 刷新主界面: {len(pts)} 点")

        self._scan_refresh_timer.stop()
        self._store.load_points(pts)
        defects = data.get("defects") or []
        if defects:
            self._store.set_defects(defects)

        # 应用标定偏移（与导入 CSV 逻辑一致，仅影响当前极坐标实例）
        offsets = data.get("offsets") or {}
        if offsets:
            self._measurement.polar.set_sensor_offsets(offsets)

        self._measurement.polar.set_scan_data(pts)
        if defects:
            self._measurement.polar.set_defects(defects)

        # 波形显示完整数据（模拟结束用时间轴，与真实扫描横坐标一致）
        self._measurement.waveform.show_full(pts, time_axis=time_axis)

        self._data_analysis.refresh(defects)

        # CSV 无预计算缺陷时重新运行缺陷检测（传入 CSV 标定偏移，预补偿数据为全 0）
        if not defects:
            self._start_async_defect_detection(offsets or None)

        self._status.show_message(f"已导入历史数据 - 共 {len(pts)} 个采样点")

    # ── 生命周期 ──

    def closeEvent(self, event) -> None:
        # 先停止扫描（复位状态/进度条/模拟回放），再执行收尾
        self._stop_active_scan()
        self._scanning = False
        self._scan_refresh_timer.stop()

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
        super().closeEvent(event)
        event.accept()
