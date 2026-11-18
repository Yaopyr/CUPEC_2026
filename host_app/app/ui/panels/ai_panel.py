"""智能体面板：分析触发、历史数据导入与报告展示。"""

from pathlib import Path
from typing import Optional

from PyQt6.QtWidgets import (
    QApplication, QFileDialog, QHBoxLayout, QLabel, QVBoxLayout, QWidget,
)
from PyQt6.QtCore import pyqtSignal
from qfluentwidgets import (
    IndeterminateProgressRing, LineEdit, PrimaryPushButton, PushButton,
    TextBrowser,
)

from app.ai import OpenAICompatClient
from app.core import ai_config
from app.models.data_store import DataStore
from app.ui.notifications import (
    notify_error, notify_info, notify_success, notify_warning,
)
from app.ui.widgets import create_card_section
from app.utils.logger import logger
from app.utils.protocol import CsvImporter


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
        self._chat_messages: list[dict] = []
        self._report_text: str = ""
        self._ai_chapters_5_6: str = ""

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
        if base_url and api_key and model:
            self._client.configure(base_url, api_key, model)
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
        row.addWidget(self._btn_analyze)

        self._btn_export = PushButton("导出报告 (.docx)")
        self._btn_export.setEnabled(False)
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
        chat_bar.addWidget(self._edt_chat, 1)

        self._btn_send = PushButton("发送")
        self._btn_send.setEnabled(False)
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
        """加载历史扫描数据（供面板按钮与离线分析窗口复用）。

        Args:
            data: CsvImporter.parse 的返回 {"points": [...], "defects": [...], "offsets": {...}}
            file_path: 源文件路径，用于状态栏显示
        """
        pts = data.get("points") or []
        if not pts:
            return

        # 离线窗口内嵌时可能未注入主 store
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

        if self._client.is_configured():
            self._btn_analyze.setEnabled(True)

        fname = Path(file_path).name if file_path else ""
        self._set_status(
            f"已导入 {len(pts)} 个采样点{f' ({fname})' if fname else ''} — 可开始分析",
            "#2E7D32")
        logger.info(f"历史数据已导入: {len(pts)} 点, {len(defects)} 缺陷, "
                    f"offsets={offsets}")

    # ── 测试连接 ──

    def _on_test_connection(self) -> None:
        self.reload_config()
        if not self._client.is_configured():
            notify_warning(self, "未配置", "请先在设置页填写完整 API 参数")
            return

        self._btn_test.setEnabled(False)
        self._set_status("正在测试连接...", "#F57C00")
        QApplication.processEvents()

        try:
            reply = self._client.test_connection()
        except Exception as e:
            self._set_status(f"连接失败 — {e}", "#C62828")
            notify_error(self, "连接失败", str(e))
        else:
            self._set_status("连接成功 — 可开始分析", "#2E7D32")
            notify_success(self, "连接成功",
                           f"API 连通性测试通过！\n模型回复: {reply}")
        finally:
            self._btn_test.setEnabled(True)
