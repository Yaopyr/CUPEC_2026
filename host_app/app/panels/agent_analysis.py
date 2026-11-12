"""Offline intelligent-analysis page with a DOCX report preview."""

from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QSize, Qt, QTimer
from PyQt6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QLabel, QScrollArea,
    QSizePolicy, QTextBrowser, QVBoxLayout, QWidget,
)

from qfluentwidgets import (
    IndeterminateProgressRing, PushButton,
)

from app.notifications import notify_error, notify_success, notify_warning
from app.theme import THEME_COLOR
from app.utils.csv_io import read_csv_columns, resolve_field_columns
from app.utils.docx_preview import (
    DocxPreview,
    PreparedReportError,
    extract_docx_preview,
    find_prepared_report,
)
from app.utils.logger import logger


_STYLE = f"""
#assistantPanel {{
    background: #FFFFFF;
    border: 1px solid #E3E3E3;
    border-radius: 12px;
}}
#assistantHeader {{
    background: #FAFAFA;
    border-top-left-radius: 12px;
    border-top-right-radius: 12px;
    border-bottom: 1px solid #EEEEEE;
}}
#headerTitle {{ font-size: 14px; font-weight: 600; color: #1A1A1A; }}
#chatScroll {{ background: transparent; border: none; }}
#chatContainer {{ background: transparent; }}
#bubbleUser {{
    background: {THEME_COLOR};
    color: #FFFFFF;
    font-size: 12px;
    border-radius: 12px;
    padding: 8px 12px;
}}
#bubbleAI {{
    background: #F2F2F2;
    color: #1A1A1A;
    font-size: 12px;
    border-radius: 12px;
    padding: 8px 12px;
}}
#bubbleError {{
    background: #FFF3E0;
    color: #B45309;
    font-size: 12px;
    border: 1px solid #F5C89A;
    border-radius: 12px;
    padding: 8px 12px;
}}
#thinkingText {{ color: #808080; font-size: 12px; }}
#reportCard {{
    background: #F7F9FC;
    border: 1px solid #DCE5F0;
    border-radius: 12px;
}}
#reportTitle {{ font-size: 13px; font-weight: 600; color: #174A78; }}
#reportHint {{ font-size: 11px; color: #687786; }}
"""


class OfflineReportAssistant(QWidget):
    """AI-like local report workflow; contains no chat or network calls."""

    REPORT_DELAY_MS = 6000
    BUBBLE_MAX_WIDTH = 900

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("floatingAssistant")
        self.setStyleSheet(_STYLE)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(0)

        self._busy = False
        self._bubbles: list[QLabel] = []
        self._thinking_row: QWidget | None = None
        self._report_cards: list[QFrame] = []
        self._report_views: list[QTextBrowser] = []
        self._preview: DocxPreview | None = None
        self._source_path: Path | None = None
        self._data_path: Path | None = None

        self._load_timer = QTimer(self)
        self._load_timer.setSingleShot(True)
        self._load_timer.timeout.connect(self._load_report)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        body = QWidget(self)
        body.setObjectName("assistantPanel")
        body.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        header = QWidget(body)
        header.setObjectName("assistantHeader")
        header.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        header.setFixedHeight(44)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(14, 0, 10, 0)
        title = QLabel("智能体分析", header)
        title.setObjectName("headerTitle")
        header_layout.addWidget(title)
        header_layout.addStretch(1)
        body_layout.addWidget(header)

        action_row = QHBoxLayout()
        action_row.setContentsMargins(10, 6, 10, 6)
        action_row.setSpacing(8)
        self._import_btn = PushButton("导入数据", body)
        self._report_btn = PushButton("实验报告", body)
        self._report_btn.setToolTip("读取程序目录 ai 文件夹中的预制实验报告")
        self._report_btn.setEnabled(False)
        action_row.addWidget(self._import_btn)
        action_row.addWidget(self._report_btn)
        action_row.addStretch(1)
        body_layout.addLayout(action_row)

        self._scroll = QScrollArea(body)
        self._scroll.setObjectName("chatScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setMinimumHeight(0)
        self._scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.viewport().setAutoFillBackground(False)
        container = QWidget()
        container.setObjectName("chatContainer")
        self._chat_layout = QVBoxLayout(container)
        self._chat_layout.setContentsMargins(12, 8, 12, 8)
        self._chat_layout.setSpacing(8)
        self._chat_layout.addStretch(1)
        self._scroll.setWidget(container)
        body_layout.addWidget(self._scroll, 1)

        root.addWidget(body, 1)
        self._import_btn.clicked.connect(self._on_import_data)
        self._report_btn.clicked.connect(self._on_open_report)
        self._append_bubble("智能体已就绪", "ai")

    def minimumSizeHint(self) -> QSize:
        # The report preview scrolls internally; its content height must not
        # enlarge the top-level page and push the action row below the window.
        return QSize(480, 360)

    def _bubble_max_width(self) -> int:
        return max(360, min(self.BUBBLE_MAX_WIDTH, self.width() - 72))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        width = self._bubble_max_width()
        for bubble in getattr(self, "_bubbles", []):
            bubble.setMaximumWidth(width)
        for card in getattr(self, "_report_cards", []):
            card.setMaximumWidth(width)
        for view in getattr(self, "_report_views", []):
            view.setMaximumWidth(width)

    def _scroll_bottom(self) -> None:
        QTimer.singleShot(
            0,
            lambda: self._scroll.verticalScrollBar().setValue(
                self._scroll.verticalScrollBar().maximum()),
        )

    def _append_bubble(self, text: str, kind: str) -> QLabel:
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(0)
        label = QLabel(text, row)
        label.setWordWrap(True)
        label.setMaximumWidth(self._bubble_max_width())
        label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        label.setObjectName(
            {"user": "bubbleUser", "ai": "bubbleAI",
             "error": "bubbleError"}[kind]
        )
        self._bubbles.append(label)
        if kind == "user":
            row_layout.addStretch(1)
            row_layout.addWidget(label)
        else:
            row_layout.addWidget(label)
            row_layout.addStretch(1)
        self._chat_layout.insertWidget(self._chat_layout.count() - 1, row)
        self._scroll_bottom()
        return label

    def _show_thinking(self, text: str) -> None:
        self._clear_thinking()
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        ring = IndeterminateProgressRing(row)
        ring.setFixedSize(18, 18)
        label = QLabel(text, row)
        label.setObjectName("thinkingText")
        layout.addWidget(ring)
        layout.addWidget(label)
        layout.addStretch(1)
        self._chat_layout.insertWidget(self._chat_layout.count() - 1, row)
        self._thinking_row = row
        self._scroll_bottom()

    def _clear_thinking(self) -> None:
        if self._thinking_row is None:
            return
        row = self._thinking_row
        self._thinking_row = None
        row.setParent(None)
        row.deleteLater()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._import_btn.setEnabled(not busy)
        self._report_btn.setEnabled(not busy and self._data_path is not None)

    def _on_import_data(self) -> None:
        if self._busy:
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            "导入实验数据",
            str(Path.home()),
            "CSV 文件 (*.csv);;所有文件 (*)",
        )
        if not path:
            return
        try:
            csv_data = read_csv_columns(path)
            fields = resolve_field_columns(csv_data.columns)
            if not fields["x"] or not fields["y"] or not fields["bz"]:
                raise ValueError("数据必须包含 X、Y 和 BZ 列")
            if csv_data.n_rows < 2:
                raise ValueError("数据行数不足，至少需要 2 行测量数据")
        except Exception as exc:
            logger.warning(f"智能体分析导入数据失败: {exc}")
            self._append_bubble(f"数据导入失败：{exc}", "error")
            return

        self._data_path = Path(path)
        self._report_btn.setEnabled(True)

    def _on_open_report(self) -> None:
        if self._busy:
            return
        if self._data_path is None:
            self._append_bubble("请先导入实验数据，再生成实验报告。", "error")
            return
        self._append_bubble("（生成实验报告）", "user")
        self._show_thinking("正在整理实验数据并生成报告…")
        self._set_busy(True)
        self._load_timer.start(self.REPORT_DELAY_MS)

    def _load_report(self) -> None:
        try:
            source = find_prepared_report()
            preview = extract_docx_preview(source)
        except PreparedReportError as exc:
            self._clear_thinking()
            self._append_bubble(str(exc), "error")
            self._set_busy(False)
            return
        except Exception as exc:
            logger.error(f"离线实验报告读取失败: {exc}", exc_info=True)
            self._clear_thinking()
            self._append_bubble(f"实验报告读取失败：{exc}", "error")
            self._set_busy(False)
            return

        self._clear_thinking()
        self._preview = preview
        self._source_path = source
        self._append_report_card(preview, source)
        self._set_busy(False)

    def _append_report_card(self, preview: DocxPreview, source: Path) -> None:
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(0)

        card = QFrame(row)
        card.setObjectName("reportCard")
        card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        card.setMaximumWidth(self._bubble_max_width())
        card.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._report_cards.append(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(7)

        title = QLabel("实验报告已生成", card)
        title.setObjectName("reportTitle")
        layout.addWidget(title)
        hint = QLabel("可查看报告内容并导出副本。", card)
        hint.setObjectName("reportHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        view = QTextBrowser(card)
        view.setOpenExternalLinks(False)
        view.setHtml(preview.html)
        view.setMinimumHeight(0)
        view.setMaximumHeight(520)
        view.setMaximumWidth(self._bubble_max_width())
        view.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        view.setStyleSheet(
            "QTextBrowser { background:#FFFFFF; border:1px solid #E2E8F0;"
            " border-radius:8px; padding:8px; color:#1A1A1A; }"
        )
        layout.addWidget(view)
        self._report_views.append(view)

        export_btn = PushButton("导出报告副本", card)
        export_btn.setObjectName("reportExportButton")
        export_btn.clicked.connect(self._export_report_copy)
        layout.addWidget(export_btn, alignment=Qt.AlignmentFlag.AlignLeft)

        row_layout.addWidget(card, 1)
        self._chat_layout.insertWidget(self._chat_layout.count() - 1, row)
        self._scroll_bottom()

    def _export_report_copy(self) -> None:
        if self._source_path is None or not self._source_path.is_file():
            notify_warning(self, "无报告", "请先生成实验报告")
            return
        default_name = (
            Path.home()
            / f"{self._source_path.stem}_副本_"
              f"{datetime.now():%Y%m%d}.docx"
        )
        target, _ = QFileDialog.getSaveFileName(
            self,
            "导出实验报告副本",
            str(default_name),
            "Word 文档 (*.docx)",
        )
        if not target:
            return
        try:
            shutil.copy2(self._source_path, target)
            notify_success(self, "导出完成", target)
        except Exception as exc:
            logger.error(f"复制实验报告失败: {exc}", exc_info=True)
            notify_error(self, "导出失败", str(exc))

    def shutdown(self) -> None:
        self._load_timer.stop()


class AgentAnalysisInterface(QWidget):
    """Top-level page matching the final CUPEC navigation."""

    NAV_TITLE = "智能体分析"

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("AgentAnalysisInterface")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(0)
        self.assistant = OfflineReportAssistant(self)
        layout.addWidget(self.assistant, 1)

    def shutdown(self) -> None:
        self.assistant.shutdown()
