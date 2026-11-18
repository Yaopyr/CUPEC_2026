"""智能体分析页 —— 完全离线的预制 DOCX 实验报告查看器。

左侧：实验流程 / 运行状态 / 报告信息 三张卡片
右侧：占满剩余空间的文档预览卡
"""

from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QSize, Qt, QTimer
from PyQt6.QtGui import QFontMetrics
from PyQt6.QtWidgets import (
    QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QScrollArea, QSizePolicy, QStackedWidget, QTextBrowser,
    QVBoxLayout, QWidget,
)

from qfluentwidgets import (
    IndeterminateProgressRing, PrimaryPushButton, PushButton,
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
from app.widgets import create_card_section


_STYLE = f"""
#assistantSidebar, #sideContainer {{ background: transparent; }}
#sideScroll {{ background: transparent; border: none; }}

#stepBadge {{
    background: {THEME_COLOR};
    color: #FFFFFF;
    border-radius: 11px;
    font-size: 12px;
    font-weight: 600;
}}
#stepBadge[state="done"] {{
    background: #E8F5E9;
    color: #2E7D32;
}}
#stepTitle {{ font-size: 13px; font-weight: 600; color: #1A1A1A; }}
#stepStatus {{ font-size: 11px; color: #9E9E9E; }}
#stepStatus[state="done"] {{ font-size: 11px; color: #2E7D32; }}
#stepHint {{ font-size: 11px; color: #8A8A8A; }}

#statusMessage {{
    background: #F5F5F5;
    color: #1A1A1A;
    font-size: 12px;
    border-radius: 10px;
    padding: 7px 10px;
}}
#statusMessageError {{
    background: #FFF3E0;
    color: #B45309;
    font-size: 12px;
    border: 1px solid #F5C89A;
    border-radius: 10px;
    padding: 7px 10px;
}}
#thinkingText {{ color: #808080; font-size: 12px; }}

#reportInfoKey {{ font-size: 12px; color: #9E9E9E; }}
#reportInfoValue {{ font-size: 12px; color: #1A1A1A; }}

#previewCard {{
    background: #FFFFFF;
    border: 1px solid #E3E3E3;
    border-radius: 12px;
}}
#previewHeader {{
    background: #FAFAFA;
    border-top-left-radius: 12px;
    border-top-right-radius: 12px;
    border-bottom: 1px solid #EEEEEE;
}}
#previewTitle {{ font-size: 14px; font-weight: 600; color: #1A1A1A; }}
#previewName {{ font-size: 11px; color: #8A8A8A; }}
#previewView {{
    background: #FFFFFF;
    border: none;
    border-bottom-left-radius: 12px;
    border-bottom-right-radius: 12px;
    font-size: 13px;
    color: #1A1A1A;
}}
#emptyStage {{
    background: #FFFFFF;
    border-bottom-left-radius: 12px;
    border-bottom-right-radius: 12px;
}}
#emptyTitle {{ font-size: 16px; font-weight: 600; color: #8C8C8C; }}
#emptyHint {{ font-size: 12px; color: #A0A0A0; }}
"""


class OfflineReportAssistant(QWidget):
    """预制报告工作流；无聊天输入、无网络请求。"""

    REPORT_DELAY_MS = 6000
    SIDEBAR_WIDTH = 300

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("offlineReportAssistant")
        self.setStyleSheet(_STYLE)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self._busy = False
        self._bubbles: list[QLabel] = []
        self._report_cards: list[QFrame] = []
        self._report_views: list[QTextBrowser] = []
        self._preview: DocxPreview | None = None
        self._source_path: Path | None = None
        self._data_path: Path | None = None

        self._load_timer = QTimer(self)
        self._load_timer.setSingleShot(True)
        self._load_timer.timeout.connect(self._load_report)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        root.addWidget(self._build_sidebar())
        root.addWidget(self._build_preview(), 1)

    def minimumSizeHint(self) -> QSize:
        # 保证 1280×720 下侧栏与预览都不会被挤爆
        return QSize(760, 420)

    # ── 左侧栏 ──

    def _build_sidebar(self) -> QWidget:
        sidebar = QWidget(self)
        sidebar.setObjectName("assistantSidebar")
        sidebar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        sidebar.setFixedWidth(self.SIDEBAR_WIDTH)
        sidebar.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)

        outer = QVBoxLayout(sidebar)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea(sidebar)
        scroll.setObjectName("sideScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.viewport().setAutoFillBackground(False)

        container = QWidget()
        container.setObjectName("sideContainer")
        container.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 2, 0)
        layout.setSpacing(10)

        layout.addWidget(self._build_workflow_card())
        layout.addWidget(self._build_status_card())
        layout.addWidget(self._build_info_card())
        layout.addStretch(1)

        scroll.setWidget(container)
        outer.addWidget(scroll)
        return sidebar

    def _build_workflow_card(self) -> QWidget:
        card, layout = create_card_section("实验流程")

        self._import_btn = PushButton("导入数据")
        self._import_badge, self._import_status = self._add_step(
            layout, 1, "导入实验数据",
            "选择测量导出的 CSV（需包含 X、Y、BZ 列）",
            "未导入", self._import_btn)

        layout.addSpacing(6)
        self._report_btn = PrimaryPushButton("实验报告")
        self._report_btn.setToolTip("读取程序目录 ai 文件夹中的预制实验报告")
        self._report_btn.setEnabled(False)
        self._report_badge, self._report_status = self._add_step(
            layout, 2, "生成实验报告",
            "读取程序目录 ai 文件夹中的预制实验报告",
            "待生成", self._report_btn)

        self._import_btn.clicked.connect(self._on_import_data)
        self._report_btn.clicked.connect(self._on_open_report)
        return card

    def _add_step(
        self,
        layout: QVBoxLayout,
        index: int,
        title: str,
        hint: str,
        status_text: str,
        button: QWidget,
    ) -> tuple[QLabel, QLabel]:
        """一行步骤：圆形徽标 + 标题 + 右侧状态，下方提示与整行按钮。"""
        head = QHBoxLayout()
        head.setSpacing(8)

        badge = QLabel(str(index))
        badge.setObjectName("stepBadge")
        badge.setProperty("state", "idle")
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setFixedSize(22, 22)

        name = QLabel(title)
        name.setObjectName("stepTitle")

        status = QLabel(status_text)
        status.setObjectName("stepStatus")
        status.setProperty("state", "idle")

        head.addWidget(badge)
        head.addWidget(name)
        head.addStretch(1)
        head.addWidget(status)
        layout.addLayout(head)

        hint_label = QLabel(hint)
        hint_label.setObjectName("stepHint")
        hint_label.setWordWrap(True)
        layout.addWidget(hint_label)
        layout.addWidget(button)
        return badge, status

    @staticmethod
    def _set_step_state(badge: QLabel, status: QLabel, done: bool) -> None:
        # 动态属性切换样式，避免为完成态维护第二套 objectName
        state = "done" if done else "idle"
        for widget in (badge, status):
            widget.setProperty("state", state)
            widget.style().unpolish(widget)
            widget.style().polish(widget)
            widget.update()

    def _build_status_card(self) -> QWidget:
        card, layout = create_card_section("运行状态")

        self._thinking_row = QWidget(card)
        thinking = QHBoxLayout(self._thinking_row)
        thinking.setContentsMargins(0, 0, 0, 0)
        thinking.setSpacing(6)
        ring = IndeterminateProgressRing(self._thinking_row)
        ring.setFixedSize(18, 18)
        self._thinking_label = QLabel("思考中", self._thinking_row)
        self._thinking_label.setObjectName("thinkingText")
        thinking.addWidget(ring)
        thinking.addWidget(self._thinking_label)
        thinking.addStretch(1)
        self._thinking_row.setVisible(False)
        layout.addWidget(self._thinking_row)

        layout.addStretch(1)
        self._status_layout = layout
        self._append_bubble("智能体已就绪", "ai")
        return card

    def _build_info_card(self) -> QWidget:
        card, layout = create_card_section("报告信息")

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)

        self._info_values: dict[str, QLabel] = {}
        for row, key in enumerate(("文件", "标题", "段落", "表格")):
            key_label = QLabel(key)
            key_label.setObjectName("reportInfoKey")
            key_label.setAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
            value = QLabel("—")
            value.setObjectName("reportInfoValue")
            value.setWordWrap(True)
            grid.addWidget(key_label, row, 0)
            grid.addWidget(value, row, 1)
            self._info_values[key] = value

        layout.addLayout(grid)
        self._info_card = card
        card.setVisible(False)
        return card

    # ── 右侧预览卡 ──

    def _build_preview(self) -> QWidget:
        card = QFrame(self)
        card.setObjectName("previewCard")
        card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        card.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._preview_card = card

        layout = QVBoxLayout(card)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        header = QWidget(card)
        header.setObjectName("previewHeader")
        header.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        header.setFixedHeight(48)
        head_layout = QHBoxLayout(header)
        head_layout.setContentsMargins(14, 0, 10, 0)
        head_layout.setSpacing(8)

        title = QLabel("文档预览", header)
        title.setObjectName("previewTitle")
        self._preview_name = QLabel("", header)
        self._preview_name.setObjectName("previewName")
        self._preview_name.setMaximumWidth(360)

        self._export_btn = PushButton("导出副本", header)
        self._export_btn.setEnabled(False)
        self._export_btn.clicked.connect(self._export_report_copy)

        head_layout.addWidget(title)
        head_layout.addWidget(self._preview_name)
        head_layout.addStretch(1)
        head_layout.addWidget(self._export_btn)
        layout.addWidget(header)

        self._stack = QStackedWidget(card)
        self._stack.addWidget(self._build_empty_page())
        self._stack.addWidget(self._build_preview_page())
        layout.addWidget(self._stack, 1)
        return card

    def _build_empty_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("emptyStage")
        page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)

        layout = QVBoxLayout(page)
        layout.setContentsMargins(32, 24, 32, 24)
        layout.setSpacing(8)
        layout.addStretch(1)

        self._empty_title = QLabel("尚无实验报告", page)
        self._empty_title.setObjectName("emptyTitle")
        self._empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_title.setWordWrap(True)

        self._empty_hint = QLabel(
            "导入数据后点击左侧「实验报告」，报告将在此处预览", page)
        self._empty_hint.setObjectName("emptyHint")
        self._empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_hint.setWordWrap(True)

        layout.addWidget(self._empty_title)
        layout.addWidget(self._empty_hint)
        layout.addStretch(1)
        return page

    def _build_preview_page(self) -> QWidget:
        self._preview_view = QTextBrowser()
        self._preview_view.setObjectName("previewView")
        self._preview_view.setOpenExternalLinks(False)
        self._preview_view.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        # QTextBrowser 的样式表 padding 不作用于文档视口，用文档边距实现内缩
        self._preview_view.document().setDocumentMargin(20)
        return self._preview_view

    def _set_empty_state(self, title: str, hint: str) -> None:
        self._empty_title.setText(title)
        self._empty_hint.setText(hint)

    # ── 运行状态消息 ──

    def _append_bubble(self, text: str, kind: str) -> QLabel:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        label.setObjectName(
            "statusMessageError" if kind == "error" else "statusMessage")
        self._bubbles.append(label)
        self._status_layout.insertWidget(self._status_layout.count() - 1, label)
        return label

    def _show_thinking(self, text: str) -> None:
        self._thinking_label.setText(text)
        self._thinking_row.setVisible(True)

    def _clear_thinking(self) -> None:
        self._thinking_row.setVisible(False)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._import_btn.setEnabled(not busy)
        self._report_btn.setEnabled(not busy and self._data_path is not None)

    # ── 业务流程 ──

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
        self._import_status.setText("已导入")
        self._set_step_state(self._import_badge, self._import_status, True)
        self._report_btn.setEnabled(True)

    def _on_open_report(self) -> None:
        if self._busy:
            return
        if self._data_path is None:
            self._append_bubble("请先导入实验数据，再生成实验报告。", "error")
            return
        self._show_thinking("正在整理实验数据并生成报告…")
        self._set_busy(True)
        self._set_empty_state("正在生成报告…", "正在整理实验数据，请稍候")
        self._stack.setCurrentIndex(0)
        self._load_timer.start(self.REPORT_DELAY_MS)

    def _load_report(self) -> None:
        try:
            source = find_prepared_report()
            preview = extract_docx_preview(source)
        except PreparedReportError as exc:
            self._clear_thinking()
            self._append_bubble(str(exc), "error")
            self._set_empty_state("报告生成失败", str(exc))
            self._stack.setCurrentIndex(0)
            self._set_busy(False)
            return
        except Exception as exc:
            logger.error(f"离线实验报告读取失败: {exc}", exc_info=True)
            self._clear_thinking()
            self._append_bubble(f"实验报告读取失败：{exc}", "error")
            self._set_empty_state("报告生成失败", str(exc))
            self._stack.setCurrentIndex(0)
            self._set_busy(False)
            return

        self._clear_thinking()
        self._preview = preview
        self._source_path = source

        # 预览卡与预览视图常驻，只在首次成功时登记一次
        if self._preview_card not in self._report_cards:
            self._report_cards.append(self._preview_card)
        if self._preview_view not in self._report_views:
            self._report_views.append(self._preview_view)

        self._preview_view.setHtml(preview.html)
        self._stack.setCurrentIndex(1)
        self._export_btn.setEnabled(True)
        self._report_status.setText("已生成")
        self._set_step_state(self._report_badge, self._report_status, True)
        self._show_report_info(preview, source)
        self._set_busy(False)

    def _show_report_info(self, preview: DocxPreview, source: Path) -> None:
        fm = QFontMetrics(self._preview_name.font())
        elided = fm.elidedText(
            source.name, Qt.TextElideMode.ElideMiddle, 320)

        self._preview_name.setText(elided)
        self._preview_name.setToolTip(str(source))

        self._info_values["文件"].setText(elided)
        self._info_values["文件"].setToolTip(str(source))
        self._info_values["标题"].setText(preview.title)
        self._info_values["段落"].setText(f"{preview.paragraph_count} 段")
        self._info_values["表格"].setText(
            f"{preview.table_count} 个表格 · {preview.image_count} 张图片")
        self._info_card.setVisible(True)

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
