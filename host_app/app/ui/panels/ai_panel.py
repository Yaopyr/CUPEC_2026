"""智能体面板：分析触发、历史数据导入、报告展示、多轮对话与导出。"""

import time
from pathlib import Path
from typing import Optional

from PyQt6.QtWidgets import (
    QApplication, QFileDialog, QHBoxLayout, QLabel, QVBoxLayout, QWidget,
)
from PyQt6.QtCore import QObject, QThread, pyqtSignal
from qfluentwidgets import (
    IndeterminateProgressRing, LineEdit, PrimaryPushButton, PushButton,
    TextBrowser,
)

from app.ai import AIWorker, ChatWorker, OpenAICompatClient, PromptBuilder
from app.ai.prompt_builder import CHAT_SYSTEM_PROMPT
from app.core import ai_config
from app.models.data_store import DataStore
from app.ui.notifications import (
    notify_error, notify_info, notify_success, notify_warning,
)
from app.ui.widgets import create_card_section
from app.utils.docx_exporter import DocxExporter
from app.utils.logger import logger
from app.utils.protocol import CsvImporter


class _TestConnectionWorker(QObject):
    """在后台线程执行连通性测试，避免网络请求阻塞 GUI 线程。"""

    done = pyqtSignal(str)
    error = pyqtSignal(str)

    def __init__(self, client) -> None:
        super().__init__()
        self._client = client

    def run(self) -> None:
        try:
            reply = self._client.test_connection()
        except Exception as e:
            self.error.emit(str(e))
        else:
            self.done.emit(reply)


class AIPanel(QWidget):
    """智能体分析面板 — 操作区、状态行、结果视图与聊天栏。

    配置由设置页写入 ``app.core.ai_config``，本面板只读取并启用/禁用分析按钮。
    """

    # 导入历史数据成功时发出（dict: points/defects/offsets）
    data_imported = pyqtSignal(object)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._client: OpenAICompatClient = OpenAICompatClient()
        self._store: DataStore | None = None
        self._load_offsets: dict = {}
        self._scan_overview: dict = {}
        self._stats: dict = {}
        self._defects: list = []
        self._calibration: dict = {}

        # 多轮对话上下文
        self._chat_messages: list[dict] = []
        self._report_text: str = ""       # 完整报告（1-4 固定 + 5-6 AI）
        self._ai_chapters_5_6: str = ""   # 仅 AI 生成的 5~6 章

        # 异步线程
        self._thread: QThread | None = None
        self._worker = None   # AIWorker | ChatWorker
        self._analysis_start_time: float = 0.0
        self._test_thread: QThread | None = None
        self._test_worker: _TestConnectionWorker | None = None

        self._setup_ui()
        self.reload_config()

    # ── 外部接口 ──

    def set_data_store(self, store) -> None:
        self._store = store

    def reload_config(self) -> None:
        """读取 AI 配置；完整时启用"开始分析"，否则禁用并提示。"""
        cfg = ai_config.load_config()
        base_url = (cfg.get("base_url") or "").strip()
        api_key = (cfg.get("api_key") or "").strip()
        model = (cfg.get("model") or "").strip()
        # 配置变更后重建客户端，避免残留上一次的凭据
        self._client = OpenAICompatClient()
        if base_url and api_key and model:
            try:
                self._client.configure(base_url, api_key, model)
            except Exception as e:
                logger.error(f"AI 客户端配置失败: {e}")
                self._btn_analyze.setEnabled(False)
                self._set_status(f"配置无效 — {e}", "#C62828")
                return
            self._btn_analyze.setEnabled(True)
            self._set_status("已配置 — 可开始分析", "#2E7D32")
        else:
            self._btn_analyze.setEnabled(False)
            self._set_status("未配置 — 请在设置页填写 API 参数", "#888")

    def clear_result(self) -> None:
        """清空分析结果与对话上下文（导入新数据时调用）。"""
        self._ai_chapters_5_6 = ""
        self._report_text = ""
        self._chat_messages = []
        self._result_view.clear()
        self._edt_chat.setEnabled(False)
        self._btn_send.setEnabled(False)
        self._btn_export.setEnabled(False)

    def clear(self) -> None:
        self._result_view.clear()
        self._btn_export.setEnabled(False)
        self._edt_chat.setEnabled(False)
        self._btn_send.setEnabled(False)
        self._chat_messages = []

    # ── UI 构建 ──

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(8)
        layout.addWidget(self._create_actions_card())
        layout.addWidget(self._create_report_card(), 1)

    def _create_actions_card(self) -> QWidget:
        card, layout = create_card_section("智能体分析")

        row = QHBoxLayout()
        row.setSpacing(6)
        self._btn_import = PushButton("导入历史数据")
        self._btn_import.setToolTip("导入之前导出的 CSV 扫描数据，直接进行智能体分析")
        self._btn_import.clicked.connect(self._on_import_history)
        row.addWidget(self._btn_import)

        self._btn_test = PushButton("测试连接")
        self._btn_test.clicked.connect(self._on_test_connection)
        row.addWidget(self._btn_test)

        self._btn_analyze = PrimaryPushButton("开始分析")
        self._btn_analyze.setEnabled(False)
        self._btn_analyze.clicked.connect(self._on_start_analysis)
        row.addWidget(self._btn_analyze)

        self._btn_export = PushButton("导出报告 (.docx)")
        self._btn_export.setEnabled(False)
        self._btn_export.clicked.connect(self._on_export)
        row.addWidget(self._btn_export)
        row.addStretch()
        layout.addLayout(row)

        status_row = QHBoxLayout()
        status_row.setSpacing(6)
        self._lbl_status = QLabel("就绪")
        self._lbl_status.setStyleSheet("color: #888; font-size: 11px;")
        status_row.addWidget(self._lbl_status, 1)
        self._bar_progress = IndeterminateProgressRing()
        self._bar_progress.setFixedSize(18, 18)
        self._bar_progress.setVisible(False)
        status_row.addWidget(self._bar_progress)
        layout.addLayout(status_row)

        return card

    def _create_report_card(self) -> QWidget:
        card, layout = create_card_section("分析报告")

        self._result_view = TextBrowser()
        self._result_view.setOpenExternalLinks(True)
        self._result_view.setPlaceholderText("分析结果将在此显示...")
        layout.addWidget(self._result_view, 1)

        chat_bar = QHBoxLayout()
        chat_bar.setSpacing(6)
        self._edt_chat = LineEdit()
        self._edt_chat.setPlaceholderText("针对分析结果提问...")
        self._edt_chat.setEnabled(False)
        self._edt_chat.returnPressed.connect(self._on_send_chat)
        chat_bar.addWidget(self._edt_chat, 1)

        self._btn_send = PushButton("发送")
        self._btn_send.setEnabled(False)
        self._btn_send.clicked.connect(self._on_send_chat)
        chat_bar.addWidget(self._btn_send)
        layout.addLayout(chat_bar)

        return card

    def _set_status(self, text: str, color: str = "#888") -> None:
        self._lbl_status.setText(text)
        self._lbl_status.setStyleSheet(f"color: {color}; font-size: 11px;")

    # ── 历史数据导入 ──

    def _on_import_history(self) -> None:
        """导入历史 CSV 数据，加载到 DataStore 后即可直接 AI 分析。"""
        path, _ = QFileDialog.getOpenFileName(
            self, "导入历史数据 CSV", "",
            "CSV 文件 (*.csv);;所有文件 (*.*)"
        )
        if not path:
            return

        try:
            data = CsvImporter.parse(path)
        except Exception as e:
            logger.error(f"CSV 解析失败: {e}")
            notify_error(self, "导入失败", f"解析 CSV 出错:\n{e}")
            return

        if not data["points"]:
            notify_info(self, "无数据", "CSV 中未找到扫描数据节 (SCAN DATA)。")
            return

        self.load_history_data(data, path)

    def load_history_data(self, data: dict, file_path: str = "") -> None:
        """加载历史扫描数据。

        Args:
            data: CsvImporter.parse 的返回 {"points": [...], "defects": [...], "offsets": {...}}
            file_path: 源文件路径，用于状态栏显示
        """
        pts = data.get("points") or []
        if not pts:
            return

        # 未注入主 store 时使用临时 store
        if self._store is None:
            self._store = DataStore()
        self._store.load_points(pts)

        offsets = data.get("offsets") or {}
        self._load_offsets = offsets

        defects = data.get("defects") or []
        if defects:
            self._store.set_defects(defects)

        self.clear_result()
        self.data_imported.emit(data)

        configured = self._client.is_configured()
        fname = Path(file_path).name if file_path else ""
        self._set_status(
            f"已导入 {len(pts)} 个采样点{f' ({fname})' if fname else ''} — "
            + ("可开始分析" if configured else "请先在设置中配置 AI"),
            "#2E7D32" if configured else "#888",
        )
        logger.info(f"历史数据已导入: {len(pts)} 点, {len(defects)} 缺陷, "
                    f"offsets={offsets}")

    # ── 测试连接 ──

    def _on_test_connection(self) -> None:
        # 配置由设置页保存后经 config_saved → reload_config 同步
        if not self._client.is_configured():
            self.reload_config()
        if not self._client.is_configured():
            notify_warning(self, "未配置", "请先在设置页填写完整 API 参数")
            return

        self._btn_test.setEnabled(False)
        self._btn_analyze.setEnabled(False)
        self._set_status("正在测试连接...", "#F57C00")

        self._cleanup_test_thread()
        self._test_thread = QThread()
        self._test_worker = _TestConnectionWorker(self._client)
        self._test_worker.moveToThread(self._test_thread)
        self._test_thread.started.connect(self._test_worker.run)
        self._test_worker.done.connect(self._on_test_done)
        self._test_worker.error.connect(self._on_test_error)
        self._test_worker.done.connect(self._test_thread.quit)
        self._test_worker.error.connect(self._test_thread.quit)
        self._test_thread.finished.connect(self._test_worker.deleteLater)
        self._test_thread.finished.connect(self._test_thread.deleteLater)
        self._test_thread.finished.connect(self._on_test_thread_finished)
        self._test_thread.start()

    def _on_test_done(self, reply: str) -> None:
        self._btn_test.setEnabled(True)
        self._btn_analyze.setEnabled(self._client.is_configured())
        self._set_status("连接成功 — 可开始分析", "#2E7D32")
        notify_success(self, "连接成功",
                       f"API 连通性测试通过！\n模型回复: {reply}")

    def _on_test_error(self, msg: str) -> None:
        self._btn_test.setEnabled(True)
        self._btn_analyze.setEnabled(self._client.is_configured())
        self._set_status(f"连接失败 — {msg}", "#C62828")
        notify_error(self, "连接失败", msg)

    def _on_test_thread_finished(self) -> None:
        self._test_thread = None
        self._test_worker = None

    def _cleanup_test_thread(self) -> None:
        if self._test_thread:
            if self._test_worker:
                self._test_worker.deleteLater()
                self._test_worker = None
            if not self._test_thread.isFinished():
                self._test_thread.quit()
                self._test_thread.wait(3000)
            self._test_thread.deleteLater()
            self._test_thread = None

    # ── AI 分析 ──

    def _on_start_analysis(self) -> None:
        self.reload_config()
        if not self._client.is_configured():
            notify_warning(self, "未配置", "请先在设置页填写完整 API 参数")
            return
        if self._store is None or not self._store.scan_points:
            notify_info(self, "无数据", "请先完成扫描或导入 CSV")
            return

        try:
            pts = self._store.scan_points
            # 模拟/CSV 模式下估算扫描耗时：总点数 × 10ms（固件主循环周期）
            est_duration_s = len(pts) * 0.01
            self._scan_overview = PromptBuilder.build_scan_overview(
                pts, step_mm=1.0, speed_hz=100.0,
                filter_enabled=True,
                duration_s=est_duration_s,
            )
            self._stats = {
                f"sensor_{i}": self._store.compute_stats(i) for i in (1, 2, 3)
            }
            self._defects = self._store.defect_results
            if not self._defects and pts:
                self._defects = self._store.run_defect_detection(
                    sensor_offsets=self._load_offsets or None)
            self._calibration = self._store.calibrate_sensor_offsets()

            # 重置聊天状态
            self._chat_messages = []
            self._edt_chat.setEnabled(False)
            self._btn_send.setEnabled(False)
            self._result_view.clear()

            self._btn_analyze.setEnabled(False)
            self._btn_test.setEnabled(False)
            self._bar_progress.setVisible(True)
            self._set_status("智能体分析中...", "#F57C00")
            self._analysis_start_time = time.monotonic()

            self._cleanup_thread()
            self._thread = QThread()
            self._worker = AIWorker(
                self._client, self._scan_overview, self._stats,
                self._defects, self._calibration,
            )
            self._worker.moveToThread(self._thread)
            self._thread.started.connect(self._worker.run)
            self._worker.analysis_done.connect(self._on_analysis_done)
            self._worker.analysis_error.connect(self._on_analysis_error)
            self._worker.analysis_done.connect(self._thread.quit)
            self._worker.analysis_error.connect(self._thread.quit)
            self._thread.finished.connect(self._cleanup_thread)
            self._thread.start()
        except Exception as e:
            logger.error(f"AI analysis start failed: {e}", exc_info=True)
            self._btn_analyze.setEnabled(True)
            self._btn_test.setEnabled(True)
            self._bar_progress.setVisible(False)
            notify_error(self, "启动失败", str(e))

    def _on_analysis_done(self, ai_output: str) -> None:
        elapsed = (time.monotonic() - self._analysis_start_time
                   if self._analysis_start_time else 0.0)
        self._bar_progress.setVisible(False)
        self._btn_analyze.setEnabled(True)
        self._btn_test.setEnabled(True)
        self._btn_export.setEnabled(True)

        # 保存 AI 生成的 5~6 章（用于 .docx 导出）
        self._ai_chapters_5_6 = ai_output

        # 拼接完整报告：固定 1~4 章 + AI 5~6 章
        # 注意：AI 输出已包含 "## 五、数据记录" 开头，不能重复添加标题
        fixed = PromptBuilder.get_fixed_chapters()
        ai_output = ai_output.lstrip("\n")
        if not ai_output.startswith("## 五、"):
            ai_output = "## 五、数据记录\n\n" + ai_output
        full_report = fixed + "\n\n" + ai_output
        self._report_text = full_report

        # 校验 AI 是否输出了第 6 章（数据处理）
        if "六、" not in ai_output:
            logger.warning(
                "AI 输出缺少第 6 章（数据处理），可能是报告被截断，"
                "请检查 max_tokens 设置或重新分析")
            self._set_status(
                "分析完成（⚠ 缺少第 6 章，可能被截断，建议重新分析）", "#F57C00")
        else:
            self._set_status(f"分析完成 — 耗时 {elapsed:.1f}s", "#2E7D32")

        # 渲染完整报告到界面
        self._result_view.setHtml(self._markdown_to_html(full_report))

        # 初始化多轮对话上下文（用完整报告 + 报告答疑人设）
        prompts = PromptBuilder.build(
            self._scan_overview, self._stats,
            self._defects, self._calibration,
        )
        self._chat_messages = [
            {"role": "system", "content": CHAT_SYSTEM_PROMPT},
            {"role": "user", "content": prompts["user"]},
            {"role": "assistant", "content": ai_output},
        ]
        self._edt_chat.setEnabled(True)
        self._btn_send.setEnabled(True)
        self._edt_chat.setFocus()
        logger.info(f"Chat context initialized: {len(self._chat_messages)} messages")

    def _on_analysis_error(self, msg: str) -> None:
        self._set_status(f"分析失败 — {msg}", "#C62828")
        self._bar_progress.setVisible(False)
        self._btn_analyze.setEnabled(True)
        self._btn_test.setEnabled(True)
        self._result_view.setPlainText(f"# 分析失败\n\n```\n{msg}\n```")
        notify_error(self, "智能体分析失败", msg)

    # ── 多轮对话 ──

    def _on_send_chat(self) -> None:
        """发送聊天消息到 AI。"""
        question = self._edt_chat.text().strip()
        if not question:
            return
        if not self._chat_messages:
            notify_info(self, "无上下文", "请先完成智能体分析")
            return

        self._edt_chat.clear()
        self._edt_chat.setEnabled(False)
        self._btn_send.setEnabled(False)
        self._btn_analyze.setEnabled(False)
        self._set_status("AI 思考中...", "#F57C00")

        # 追加用户消息到历史
        self._chat_messages.append({"role": "user", "content": question})

        # 追加用户问题气泡到显示区
        self._result_view.append(
            f'<div style="margin:8px 0;padding:6px 10px;'
            f'background:#e3f2fd;border-radius:6px;color:#0d47a1;">'
            f'<strong>你：</strong>{question}</div>'
        )
        QApplication.processEvents()

        # 启动异步线程
        self._cleanup_thread()
        self._thread = QThread()
        self._worker = ChatWorker(self._client, self._chat_messages)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.chat_done.connect(self._on_chat_done)
        self._worker.chat_error.connect(self._on_chat_error)
        self._worker.chat_done.connect(self._thread.quit)
        self._worker.chat_error.connect(self._thread.quit)
        self._thread.finished.connect(self._cleanup_thread)
        self._thread.start()

    def _on_chat_done(self, reply: str) -> None:
        self._set_status("就绪 — 可以继续提问", "#2E7D32")
        self._edt_chat.setEnabled(True)
        self._btn_send.setEnabled(True)
        self._btn_analyze.setEnabled(True)
        self._edt_chat.setFocus()

        # 追加 AI 回复到历史
        self._chat_messages.append({"role": "assistant", "content": reply})

        # 追加 AI 回复气泡到显示区（Markdown 渲染）
        self._result_view.append(
            f'<div style="margin:8px 0;padding:6px 10px;'
            f'background:#f5f5f5;border-radius:6px;color:#000000;">'
            f'<strong style="color:#2e7d32;">AI：</strong><br>'
            f'{self._simple_md_to_html(reply)}'
            f'</div>'
        )

    def _on_chat_error(self, msg: str) -> None:
        self._set_status(f"对话失败 — {msg}", "#C62828")
        self._edt_chat.setEnabled(True)
        self._btn_send.setEnabled(True)
        self._btn_analyze.setEnabled(True)

        # 回滚最后一条用户消息（保持历史干净）
        if self._chat_messages and self._chat_messages[-1]["role"] == "user":
            self._chat_messages.pop()

        self._result_view.append(
            f'<div style="margin:8px 0;padding:6px 10px;'
            f'background:#ffebee;border-radius:6px;color:#c62828;">'
            f'<strong>错误：</strong>{msg}</div>'
        )
        notify_warning(self, "AI 对话失败", msg)

    # ── 线程清理 ──

    def _cleanup_thread(self) -> None:
        if self._thread:
            if self._worker:
                self._worker.deleteLater()
                self._worker = None
            if not self._thread.isFinished():
                self._thread.quit()
                self._thread.wait(3000)
            self._thread.deleteLater()
            self._thread = None

    # ── Markdown 渲染 ──

    @staticmethod
    def _markdown_to_html(md: str) -> str:
        return (
            '<html><head><style>'
            'body{font-family:"Microsoft YaHei",sans-serif;font-size:14px;'
            'line-height:1.7;color:#000000;padding:12px;background:#ffffff;}'
            'h1{color:#1565c0;border-bottom:2px solid #cccccc;padding-bottom:4px;}'
            'h2{color:#2e7d32;margin-top:20px;}'
            'h3{color:#000000;margin-top:16px;}'
            'table{border-collapse:collapse;width:100%;margin:8px 0;}'
            'th{background:#f0f0f0;padding:6px 10px;text-align:left;'
            'border:1px solid #cccccc;}'
            'td{padding:6px 10px;border:1px solid #cccccc;}'
            'code{background:#f5f5f5;padding:2px 6px;border-radius:3px;'
            'font-family:Consolas,monospace;}'
            'pre{background:#f5f5f5;padding:10px;border-radius:4px;overflow-x:auto;}'
            'pre code{background:none;padding:0;}'
            'blockquote{border-left:3px solid #cccccc;padding-left:12px;'
            'color:#666666;margin:8px 0;}'
            'strong{color:#8a4b00;}'
            'a{color:#1565c0;}'
            'hr{border:none;border-top:1px solid #cccccc;margin:16px 0;}'
            'ul,ol{padding-left:20px;}'
            'li{margin:4px 0;}'
            '</style></head><body>'
            + AIPanel._simple_md_to_html(md)
            + '</body></html>'
        )

    @staticmethod
    def _simple_md_to_html(md: str) -> str:
        lines = md.split('\n')
        result = []
        in_code_block = False
        in_table = False
        table_rows = []

        for line in lines:
            if line.strip().startswith('```'):
                if in_code_block:
                    result.append('</pre>')
                    in_code_block = False
                else:
                    result.append('<pre><code>')
                    in_code_block = True
                continue
            if in_code_block:
                result.append(line)
                continue

            if '|' in line and line.strip().startswith('|'):
                if not in_table:
                    in_table = True
                    table_rows = []
                    result.append('<table>')
                table_rows.append(line)
                continue
            else:
                if in_table:
                    in_table = False
                    result.extend(AIPanel._render_table_rows(table_rows))
                    result.append('</table>')
                    table_rows = []

            if line.startswith('#### '):
                result.append(f'<h4>{line[5:]}</h4>')
            elif line.startswith('### '):
                result.append(f'<h3>{line[4:]}</h3>')
            elif line.startswith('## '):
                result.append(f'<h2>{line[3:]}</h2>')
            elif line.startswith('# '):
                result.append(f'<h1>{line[2:]}</h1>')
            elif line.startswith('> '):
                result.append(
                    f'<blockquote>{AIPanel._inline_format(line[2:])}</blockquote>')
            elif line.strip() == '---':
                result.append('<hr>')
            elif line.strip().startswith('- '):
                result.append(
                    f'<li>{AIPanel._inline_format(line.strip()[2:])}</li>')
            elif not line.strip():
                result.append('<br>')
            else:
                result.append(f'<p>{AIPanel._inline_format(line)}</p>')

        if in_table and table_rows:
            result.extend(AIPanel._render_table_rows(table_rows))
            result.append('</table>')

        return '\n'.join(result)

    @staticmethod
    def _render_table_rows(rows: list) -> list:
        result = []
        for i, row in enumerate(rows):
            cells = [c.strip() for c in row.split('|')]
            cells = [c for c in cells if c]
            if all(c.replace('-', '').replace(':', '').strip() == '' for c in cells):
                continue
            tag = 'th' if i == 0 else 'td'
            result.append('<tr>' + ''.join(
                f'<{tag}>{cell}</{tag}>' for cell in cells
            ) + '</tr>')
        return result

    @staticmethod
    def _inline_format(text: str) -> str:
        import re
        text = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', text)
        text = re.sub(r'`(.+?)`', r'<code>\1</code>', text)
        text = re.sub(r'\*(.+?)\*', r'<em>\1</em>', text)
        # OMML 公式占位符：预览时与正文同色（导出 docx 时渲染为 Word 公式）
        text = re.sub(r'【(公式[1-6])】', r'[\1]', text)
        return text

    # ── 导出 ──

    def _on_export(self) -> None:
        if not self._ai_chapters_5_6:
            notify_info(self, "无内容", "请先完成智能体分析")
            return

        default_name = f"cupec_report_{time.strftime('%Y%m%d_%H%M%S')}.docx"
        path, _ = QFileDialog.getSaveFileName(
            self, "导出实验报告", default_name,
            "Word 文档 (*.docx)"
        )
        if not path:
            return

        try:
            DocxExporter().export(self._ai_chapters_5_6, path)
        except Exception as e:
            logger.error(f"Docx export failed: {e}")
            notify_error(self, "导出失败", str(e))
        else:
            self._set_status(f"已导出 — {Path(path).name}", "#2E7D32")
            notify_success(self, "导出成功", f"报告已保存到:\n{path}")
