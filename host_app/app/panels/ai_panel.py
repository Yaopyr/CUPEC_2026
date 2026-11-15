"""AI 分析面板：API 配置 + 分析触发 + Markdown 结果 + 多轮对话 + .docx 导出。"""

import json
import time
from pathlib import Path
from typing import Optional

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGroupBox, QLabel,
    QPushButton, QComboBox, QLineEdit, QTextBrowser,
    QFileDialog, QMessageBox, QApplication, QProgressBar,
)
from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QKeyEvent

from app.ai import BaseAIClient, OpenAICompatClient, AIWorker, PromptBuilder
from app.ai.ai_worker import ChatWorker
from app.ai.openai_compat_client import PROVIDER_PRESETS
from app.ai.prompt_builder import CHAT_SYSTEM_PROMPT
from app.models.data_store import DataStore
from app.utils.docx_exporter import DocxExporter
from app.utils.logger import logger
from app.utils.protocol import CsvImporter


CONFIG_DIR = Path.home() / ".cupec_2026"
CONFIG_FILE = CONFIG_DIR / "ai_config.json"
CONFIG_DIR.mkdir(parents=True, exist_ok=True)


def _xor_obfuscate(text: str, key: int = 0x5A) -> str:
    return "".join(chr(ord(c) ^ key) for c in text)


def _encode_key(plain: str) -> str:
    import base64
    return base64.b64encode(_xor_obfuscate(plain).encode()).decode()


def _decode_key(encoded: str) -> str:
    import base64
    try:
        return _xor_obfuscate(base64.b64decode(encoded).decode())
    except Exception:
        return ""


class AIPanel(QWidget):
    """AI 分析面板。

    功能：
      - 服务商选择（预设 base_url + model）
      - API Key 配置（持久化加密存储）
      - 测试连接
      - AI 分析触发（异步 QThread）
      - 导入历史 CSV 数据直接分析
      - Markdown 结果渲染
      - 多轮对话：分析完成后可继续追问
      - 导出报告 / 复制到剪贴板
    """

    # 导入历史数据成功时发出（dict: points/defects/offsets/file_path）
    data_imported = pyqtSignal(object)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._client: BaseAIClient = OpenAICompatClient()
        self._store = None
        self._scan_overview: dict = {}
        self._stats: dict = {}
        self._defects: list = []
        self._calibration: dict = {}
        self._load_offsets: dict = {}   # 最近一次导入 CSV 的标定偏移（缺陷检测复用）

        # 多轮对话上下文
        self._chat_messages: list[dict] = []
        self._report_text: str = ""       # 完整报告（1-4固定 + 5-6 AI）
        self._ai_chapters_5_6: str = ""   # 仅 AI 生成的 5~6 章

        # 异步线程
        self._thread: QThread | None = None
        self._worker = None   # AIWorker | ChatWorker
        self._analysis_start_time: float = 0.0

        self._build_ui()
        # 默认收起 智能体配置（测试连接/开始分析按钮不受影响，始终可见）
        self._config_content.setVisible(False)
        self._btn_collapse.setText("▶ 智能体配置")
        self._load_config()
        self._update_provider()
        self._apply_config()   # 已保存配置时自动启用分析按钮

    def set_data_store(self, store) -> None:
        self._store = store

    def clear_result(self) -> None:
        """清空分析结果与对话上下文（导入新数据时调用）。"""
        self._ai_chapters_5_6 = ""
        self._report_text = ""
        self._chat_messages = []
        self._result_view.clear()
        self._edt_chat.setEnabled(False)
        self._btn_send.setEnabled(False)
        self._btn_export.setEnabled(False)

    # ── UI ──

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)
        layout.addWidget(self._build_config_group())
        layout.addWidget(self._build_result_group(), 1)

    def _build_config_group(self) -> QWidget:
        container = QWidget()
        outer = QVBoxLayout(container)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ── 折叠头部 ──
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        self._btn_collapse = QPushButton("▼ 智能体配置")
        self._btn_collapse.setFlat(True)
        self._btn_collapse.setStyleSheet(
            "QPushButton{text-align:left;font-weight:bold;font-size:13px;"
            "padding:6px 8px;border:1px solid #3a3a5c;border-radius:4px;"
            "background:#252540;color:#e0e0e0;}"
            "QPushButton:hover{background:#2a2a4a;}"
        )
        self._btn_collapse.clicked.connect(self._on_toggle_config)
        header.addWidget(self._btn_collapse)
        outer.addLayout(header)

        # ── 始终可见操作区（不随配置折叠隐藏） ──
        actions = QHBoxLayout()
        actions.setContentsMargins(4, 2, 4, 2)
        self._btn_test = QPushButton("测试连接")
        self._btn_test.clicked.connect(self._on_test_connection)
        actions.addWidget(self._btn_test)

        self._btn_analyze = QPushButton("开始分析")
        self._btn_analyze.setStyleSheet(
            "QPushButton{background:#1a73e8;color:white;font-weight:bold;"
            "padding:6px 16px}"
            "QPushButton:disabled{background:#555;color:#999;font-weight:normal;}")
        self._btn_analyze.clicked.connect(self._on_start_analysis)
        self._btn_analyze.setEnabled(False)
        actions.addWidget(self._btn_analyze, 1)
        outer.addLayout(actions)

        # ── 可折叠内容 ──
        self._config_content = QWidget()
        v = QVBoxLayout(self._config_content)
        v.setContentsMargins(4, 6, 4, 4)
        v.setSpacing(4)

        row1 = QHBoxLayout()
        row1.addWidget(QLabel("服务商:"))
        self._cmb_provider = QComboBox()
        self._cmb_provider.addItems(list(PROVIDER_PRESETS.keys()))
        self._cmb_provider.currentTextChanged.connect(self._on_provider_changed)
        row1.addWidget(self._cmb_provider, 1)
        v.addLayout(row1)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("Base URL:"))
        self._edt_base_url = QLineEdit()
        self._edt_base_url.setPlaceholderText("https://api.deepseek.com")
        self._edt_base_url.textChanged.connect(self._on_params_changed)
        row2.addWidget(self._edt_base_url, 1)
        v.addLayout(row2)

        row3 = QHBoxLayout()
        row3.addWidget(QLabel("API Key:"))
        self._edt_api_key = QLineEdit()
        self._edt_api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self._edt_api_key.setPlaceholderText("sk-...")
        self._edt_api_key.textChanged.connect(self._on_params_changed)
        row3.addWidget(self._edt_api_key, 1)
        self._btn_show_key = QPushButton("👁")
        self._btn_show_key.setFixedWidth(30)
        self._btn_show_key.setCheckable(True)
        self._btn_show_key.toggled.connect(self._on_toggle_key_visibility)
        row3.addWidget(self._btn_show_key)
        v.addLayout(row3)

        row4 = QHBoxLayout()
        row4.addWidget(QLabel("模型:"))
        self._cmb_model = QComboBox()
        self._cmb_model.setEditable(True)
        self._cmb_model.setMinimumWidth(120)
        self._cmb_model.currentTextChanged.connect(self._on_params_changed)
        row4.addWidget(self._cmb_model, 1)
        v.addLayout(row4)

        self._lbl_status = QLabel("就绪 — 请先配置 API 参数")
        self._lbl_status.setStyleSheet("color: #888; font-size: 11px;")
        v.addWidget(self._lbl_status)

        self._bar_progress = QProgressBar()
        self._bar_progress.setRange(0, 0)
        self._bar_progress.setVisible(False)
        v.addWidget(self._bar_progress)

        outer.addWidget(self._config_content)
        return container

    def _on_toggle_config(self):
        collapsed = self._config_content.isVisible()
        self._config_content.setVisible(not collapsed)
        self._btn_collapse.setText(
            "▶ 智能体配置" if collapsed else "▼ 智能体配置"
        )

    def _build_result_group(self) -> QGroupBox:
        g = QGroupBox("分析报告")
        v = QVBoxLayout(g)
        v.setSpacing(4)

        # 工具栏
        toolbar = QHBoxLayout()
        self._btn_import = QPushButton("导入历史数据")
        self._btn_import.setToolTip("导入之前导出的 CSV 扫描数据，直接进行智能体分析")
        self._btn_import.clicked.connect(self._on_import_history)
        toolbar.addWidget(self._btn_import)

        self._btn_export = QPushButton("导出报告 (.docx)")
        self._btn_export.clicked.connect(self._on_export)
        self._btn_export.setEnabled(False)
        toolbar.addWidget(self._btn_export)

        toolbar.addStretch()
        v.addLayout(toolbar)

        # 结果渲染区
        self._result_view = QTextBrowser()
        self._result_view.setOpenExternalLinks(True)
        self._result_view.setPlaceholderText("分析结果将在此显示...")
        v.addWidget(self._result_view, 1)

        # ── 多轮对话输入区 ──
        chat_bar = QHBoxLayout()
        chat_bar.setSpacing(4)
        self._edt_chat = QLineEdit()
        self._edt_chat.setPlaceholderText("针对分析结果提问...")
        self._edt_chat.setEnabled(False)
        self._edt_chat.returnPressed.connect(self._on_send_chat)
        chat_bar.addWidget(self._edt_chat, 1)

        self._btn_send = QPushButton("发送")
        self._btn_send.setEnabled(False)
        self._btn_send.clicked.connect(self._on_send_chat)
        chat_bar.addWidget(self._btn_send)
        v.addLayout(chat_bar)

        return g

    # ── 服务商切换 ──

    def _on_provider_changed(self, name: str):
        self._update_provider()

    def _update_provider(self):
        name = self._cmb_provider.currentText()
        preset = PROVIDER_PRESETS.get(name, {})
        base_url = preset.get("base_url", "")
        models = preset.get("models", [])
        default_model = preset.get("default_model", "")

        if base_url:
            self._edt_base_url.setText(base_url)
        self._cmb_model.clear()
        if models:
            self._cmb_model.addItems(models)
            if default_model:
                idx = self._cmb_model.findText(default_model)
                if idx >= 0:
                    self._cmb_model.setCurrentIndex(idx)
        elif default_model:
            self._cmb_model.setEditText(default_model)

    # ── API Key 可见性 ──

    def _on_toggle_key_visibility(self, show: bool):
        self._edt_api_key.setEchoMode(
            QLineEdit.EchoMode.Normal if show else QLineEdit.EchoMode.Password
        )
        self._btn_show_key.setText("🔒" if show else "👁")

    # ── 配置持久化 ──

    def _load_config(self):
        try:
            if not CONFIG_FILE.exists():
                return
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            provider = cfg.get("provider", "DeepSeek")
            idx = self._cmb_provider.findText(provider)
            if idx >= 0:
                self._cmb_provider.setCurrentIndex(idx)
            if cfg.get("base_url", ""):
                self._edt_base_url.setText(cfg["base_url"])
            if cfg.get("model", ""):
                self._cmb_model.setEditText(cfg["model"])
            encrypted = cfg.get("api_key_encrypted", "")
            if encrypted:
                key = _decode_key(encrypted)
                if key:
                    self._edt_api_key.setText(key)
            logger.info("AI config loaded")
        except Exception as e:
            logger.warning(f"Failed to load AI config: {e}")

    def _save_config(self):
        try:
            cfg = {
                "provider": self._cmb_provider.currentText(),
                "base_url": self._edt_base_url.text().strip(),
                "model": self._cmb_model.currentText().strip(),
                "api_key_encrypted": _encode_key(
                    self._edt_api_key.text().strip()),
            }
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
            logger.info("AI config saved")
        except Exception as e:
            logger.warning(f"Failed to save AI config: {e}")

    def _on_params_changed(self, *args):
        """API 参数变化时刷新按钮状态（无需测试连接即可启用分析）。"""
        self._apply_config(save=False)

    def _apply_config(self, save: bool = True):
        base_url = self._edt_base_url.text().strip()
        api_key = self._edt_api_key.text().strip()
        model = self._cmb_model.currentText().strip()
        if base_url and api_key and model:
            self._client.configure(base_url, api_key, model)
            self._btn_analyze.setEnabled(True)
            self._lbl_status.setText("已配置 — 可开始分析")
            self._lbl_status.setStyleSheet("color: #2E7D32; font-size: 11px;")
            if save:
                self._save_config()
        else:
            self._btn_analyze.setEnabled(False)

    # ── 测试连接 ──

    def _on_test_connection(self):
        self._apply_config()
        if not self._client.is_configured():
            QMessageBox.warning(self, "未配置", "请填写完整 API 参数")
            return
        self._btn_test.setEnabled(False)
        self._btn_test.setText("连接中...")
        self._lbl_status.setText("正在测试连接...")
        QApplication.processEvents()

        try:
            reply = self._client.test_connection()
            QMessageBox.information(self, "连接成功",
                                    f"API 连通性测试通过！\n模型回复: {reply}")
            self._lbl_status.setText("连接成功 — 可开始分析")
            self._lbl_status.setStyleSheet("color: #2E7D32; font-size: 11px;")
        except Exception as e:
            QMessageBox.warning(self, "连接失败", str(e))
            self._lbl_status.setText(f"连接失败 — {e}")
            self._lbl_status.setStyleSheet("color: #C62828; font-size: 11px;")
        finally:
            self._btn_test.setEnabled(True)
            self._btn_test.setText("测试连接")

    # ── AI 分析 ──

    def _on_import_history(self):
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
            QMessageBox.warning(self, "导入失败", f"解析 CSV 出错:\n{e}")
            return

        if not data["points"]:
            QMessageBox.information(self, "无数据", "CSV 中未找到扫描数据节 (SCAN DATA)。")
            return

        self.load_history_data(data, path)

    def load_history_data(self, data: dict, file_path: str = "") -> None:
        """加载历史扫描数据（供面板按钮与离线分析窗口复用）。

        Args:
            data: CsvImporter.parse 的返回 {"points": [...], "defects": [...], "offsets": {...}}
            file_path: 源文件路径，用于状态栏显示
        """
        pts = data.get("points") or []
        if not pts:
            return

        # 确保有 DataStore（离线窗口内嵌时可能未注入主 store）
        if self._store is None:
            self._store = DataStore()
        self._store.load_points(pts)

        # 标定偏移由主窗口 _on_history_data_imported 统一通过实例方法设置（不污染类变量）
        offsets = data.get("offsets") or {}
        self._load_offsets = offsets

        # 缓存 CSV 中预计算的缺陷结果（供 AI 分析使用）
        defects = data.get("defects") or []
        if defects:
            self._store.set_defects(defects)

        # 清空上一次分析结果，避免与新数据混淆
        self.clear_result()

        # 通知主界面刷新（极坐标图/热力图/缺陷列表同步）
        self.data_imported.emit(data)

        # API 已配置时允许直接开始分析
        if self._client.is_configured():
            self._btn_analyze.setEnabled(True)

        fname = Path(file_path).name if file_path else ""
        self._lbl_status.setText(
            f"已导入 {len(pts)} 个采样点{f' ({fname})' if fname else ''} — 可开始分析")
        self._lbl_status.setStyleSheet("color: #2E7D32; font-size: 11px;")
        logger.info(f"历史数据已导入: {len(pts)} 点, {len(defects)} 缺陷, "
                    f"offsets={offsets}")

    def _on_start_analysis(self):
        logger.info(f"AI analysis requested: "
                    f"configured={self._client.is_configured()}, "
                    f"store={self._store is not None}, "
                    f"points={len(self._store.scan_points) if self._store else 0}")

        self._apply_config()
        if not self._client.is_configured():
            QMessageBox.warning(self, "未配置", "请先填写完整的 API 参数")
            return
        if self._store is None or not self._store.scan_points:
            QMessageBox.information(self, "无数据", "请先完成扫描或导入 CSV")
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
            self._lbl_status.setText("智能体分析中...")
            self._lbl_status.setStyleSheet(
                "color: #F57C00; font-size: 11px; font-weight: bold;")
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
            QMessageBox.warning(self, "启动失败", str(e))

    def _on_analysis_done(self, ai_output: str):
        elapsed = time.monotonic() - self._analysis_start_time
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
            self._lbl_status.setText(
                "分析完成（⚠ 缺少第 6 章，可能被截断，建议重新分析）")
            self._lbl_status.setStyleSheet(
                "color: #F57C00; font-size: 11px; font-weight: bold;")
        else:
            self._lbl_status.setText(
                f"分析完成 — 耗时 {elapsed:.1f}s")
            self._lbl_status.setStyleSheet(
                "color: #2E7D32; font-size: 11px;")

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

    def _on_analysis_error(self, msg: str):
        self._lbl_status.setText(f"分析失败 — {msg}")
        self._lbl_status.setStyleSheet("color: #C62828; font-size: 11px;")
        self._bar_progress.setVisible(False)
        self._btn_analyze.setEnabled(True)
        self._btn_test.setEnabled(True)
        self._result_view.setPlainText(f"# 分析失败\n\n```\n{msg}\n```")
        QMessageBox.warning(self, "智能体分析失败", msg)

    # ── 多轮对话 ──

    def _on_send_chat(self):
        """发送聊天消息到 AI。"""
        question = self._edt_chat.text().strip()
        if not question:
            return
        if not self._chat_messages:
            QMessageBox.information(self, "无上下文", "请先完成智能体分析")
            return

        self._edt_chat.clear()
        self._edt_chat.setEnabled(False)
        self._btn_send.setEnabled(False)
        self._btn_analyze.setEnabled(False)
        self._lbl_status.setText("AI 思考中...")
        self._lbl_status.setStyleSheet(
            "color: #F57C00; font-size: 11px; font-weight: bold;")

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

    def _on_chat_done(self, reply: str):
        self._lbl_status.setText("就绪 — 可以继续提问")
        self._lbl_status.setStyleSheet("color: #2E7D32; font-size: 11px;")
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

    def _on_chat_error(self, msg: str):
        self._lbl_status.setText(f"对话失败 — {msg}")
        self._lbl_status.setStyleSheet("color: #C62828; font-size: 11px;")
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
        QMessageBox.warning(self, "AI 对话失败", msg)

    # ── 线程清理 ──

    def _cleanup_thread(self):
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
        html = (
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
        return html

    @staticmethod
    def _simple_md_to_html(md: str) -> str:
        import re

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

    # ── 导出 / 复制 ──

    def _on_export(self):
        if not self._ai_chapters_5_6:
            QMessageBox.information(self, "无内容", "请先完成智能体分析")
            return

        default_name = f"cupec_report_{time.strftime('%Y%m%d_%H%M%S')}.docx"
        path, _ = QFileDialog.getSaveFileName(
            self, "导出实验报告", default_name,
            "Word 文档 (*.docx)"
        )
        if not path:
            return

        try:
            exporter = DocxExporter()
            exporter.export(self._ai_chapters_5_6, path)
            QMessageBox.information(self, "导出成功", f"报告已保存到:\n{path}")
            self._lbl_status.setText(f"已导出 — {Path(path).name}")
            self._lbl_status.setStyleSheet("color: #2E7D32; font-size: 11px;")
        except Exception as e:
            QMessageBox.warning(self, "导出失败", str(e))
            logger.error(f"Docx export failed: {e}")

    # ── 清理 ──

    def clear(self):
        self._result_view.clear()
        self._btn_export.setEnabled(False)
        self._edt_chat.setEnabled(False)
        self._btn_send.setEnabled(False)
        self._chat_messages = []
