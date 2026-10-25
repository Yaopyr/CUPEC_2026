"""AI 助手一体悬浮面板 — 数据分析页面内的纸飞机浮层。

FloatingAssistant：收起态为 112×112 圆形纸飞机球，点击展开为气泡聊天面板
（展开/收起均在同一位置锚定，视觉上纸飞机不动）。头部整体为拖动手柄，
拖动范围钳制在父页面内；拖动与点击用 startDragDistance 阈值区分。
拖动采用 mapFromGlobal 直接重算目标位置（无增量累加、DPI 安全）。
思考过程（reasoning）不显示，流式正文到达前显示"正在思考中…"指示。
线程约定与项目一致：daemon threading.Thread + Qt 信号自动队列投递。
"""

import json
import threading
from typing import Optional

from PyQt6.QtCore import QObject, QPoint, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel,
    QScrollArea, QStackedLayout, QVBoxLayout, QWidget,
)

from qfluentwidgets import (
    FluentIcon, IndeterminateProgressRing, LineEdit, PrimaryPushButton,
    PushButton,
)
from qfluentwidgets.components.widgets.button import TransparentToolButton

from app import ai_manager
from app.notifications import notify_warning
from app.theme import THEME_COLOR
from app.utils.logger import logger


_STYLE = f"""
#assistantBall {{
    background: rgba(255, 255, 255, 0.92);
    border: 1px solid #E0E0E0;
    border-radius: 56px;
}}
#assistantBall:hover {{ background: rgba(235, 245, 255, 0.98); }}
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
"""

# 全屏态：后追加规则覆盖字号（QSS 同选择器后写者胜）
_STYLE_FULL = _STYLE + """
#headerTitle { font-size: 28px; }
#bubbleUser { font-size: 24px; }
#bubbleAI { font-size: 24px; }
#bubbleError { font-size: 24px; }
#thinkingText { font-size: 24px; }
"""


class _StreamSignals(QObject):
    """工作线程 → GUI 线程的信号桥。"""

    chunk = pyqtSignal(str)
    finished = pyqtSignal()
    error = pyqtSignal(str)


class _PlaneIcon(QLabel):
    """头部纸飞机图标 — 唯一收起/展开触发点，兼拖动手柄。"""

    def __init__(self, owner: "FloatingAssistant", pixmap) -> None:
        super().__init__(owner)
        self._owner = owner
        self.setPixmap(pixmap)

    def mousePressEvent(self, event) -> None:
        self._owner._press(event)
        event.accept()  # 阻止向 header 冒泡

    def mouseMoveEvent(self, event) -> None:
        self._owner._move(event)
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if self._owner._release(event):
            self._owner._toggle()  # 只有纸飞机图标可收起/展开
        event.accept()


class _HeaderBar(QWidget):
    """面板头部 — 纸飞机图标 + 标题，整体为拖动手柄（转发鼠标事件）。"""

    def __init__(self, owner: "FloatingAssistant", icon_path: str) -> None:
        super().__init__(owner)
        self._owner = owner
        self.setObjectName("assistantHeader")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedHeight(44)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 0, 10, 0)
        layout.setSpacing(8)
        icon = _PlaneIcon(self._owner, QPixmap(icon_path).scaled(
            28, 28,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        ))
        title = QLabel("AI 助手", self)
        title.setObjectName("headerTitle")
        layout.addWidget(icon)
        layout.addWidget(title)
        layout.addStretch(1)
        self._fullscreen_btn = TransparentToolButton(FluentIcon.FULL_SCREEN, self)
        self._fullscreen_btn.setFixedSize(28, 28)
        self._fullscreen_btn.setIconSize(QSize(16, 16))
        self._fullscreen_btn.setToolTip("全屏")
        self._fullscreen_btn.clicked.connect(owner._toggle_fullscreen)
        layout.addWidget(self._fullscreen_btn)

    def set_fullscreen_state(self, fullscreen: bool) -> None:
        self._fullscreen_btn.setIcon(
            FluentIcon.ZOOM_OUT if fullscreen else FluentIcon.FULL_SCREEN
        )
        self._fullscreen_btn.setToolTip("退出全屏" if fullscreen else "全屏")

    def mousePressEvent(self, event) -> None:
        self._owner._press(event)

    def mouseMoveEvent(self, event) -> None:
        self._owner._move(event)

    def mouseReleaseEvent(self, event) -> None:
        self._owner._release(event)  # 头部点击不收起，仅图标可收起


class FloatingAssistant(QWidget):
    """一体悬浮面板：收起 = 纸飞机球，展开 = 气泡聊天面板。"""

    PANEL_SIZE = QSize(560, 420)
    SIZE = 112
    MARGIN = 20
    BOTTOM_RESERVE = 28  # 数据页底部状态栏高度
    BUBBLE_MAX_WIDTH = 360
    BUBBLE_MAX_WIDTH_FULL = 560
    MAX_HISTORY = 20

    def __init__(self, data_analysis, data_store) -> None:
        super().__init__(data_analysis)  # 父控件即数据分析页面
        self._data_analysis = data_analysis
        self._data_store = data_store

        self.setObjectName("floatingAssistant")
        self.setStyleSheet(_STYLE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("AI 助手")
        self._stack = QStackedLayout(self)

        # ── 收起态：圆形纸飞机球 ──
        ball = QWidget(self)
        ball.setObjectName("assistantBall")
        ball.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        ball.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        ball_layout = QVBoxLayout(ball)
        ball_layout.setContentsMargins(0, 0, 0, 0)
        ball_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon = QLabel(ball)
        icon.setPixmap(QPixmap(ai_manager.resource_path("纸飞机.png")).scaled(
            80, 80,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        ))
        ball_layout.addWidget(icon, alignment=Qt.AlignmentFlag.AlignCenter)
        self._stack.addWidget(ball)

        # ── 展开态：聊天面板 ──
        body = QWidget(self)
        body.setObjectName("assistantPanel")
        body.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        self._header = _HeaderBar(self, ai_manager.resource_path("纸飞机.png"))
        body_layout.addWidget(self._header)

        # 聊天区
        self._scroll = QScrollArea(body)
        self._scroll.setObjectName("chatScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._scroll.viewport().setAutoFillBackground(False)
        container = QWidget()
        container.setObjectName("chatContainer")
        self._chat_layout = QVBoxLayout(container)
        self._chat_layout.setContentsMargins(12, 8, 12, 8)
        self._chat_layout.setSpacing(8)
        self._chat_layout.addStretch(1)
        self._scroll.setWidget(container)
        body_layout.addWidget(self._scroll, 1)

        # 输入行
        self._analyze_btn = PushButton("一键分析扫描数据", body)
        self._input = LineEdit(body)
        self._input.setPlaceholderText("输入消息，Enter 发送")
        self._send_btn = PrimaryPushButton("发送", body)
        input_row = QHBoxLayout()
        input_row.setContentsMargins(10, 6, 10, 10)
        input_row.setSpacing(8)
        input_row.addWidget(self._analyze_btn)
        input_row.addWidget(self._input, 1)
        input_row.addWidget(self._send_btn)
        body_layout.addLayout(input_row)
        self._stack.addWidget(body)

        # 阴影
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(24)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(0, 0, 0, 40))
        self.setGraphicsEffect(shadow)

        # 状态
        self._expanded = False
        self._placed = False
        self._fullscreen = False
        self._saved_pos: Optional[QPoint] = None  # 全屏前位置，退出时恢复
        self._bubbles: list[QLabel] = []  # 气泡标签，全屏切换时改最大宽度
        self._dragging = False
        self._press_offset: Optional[QPoint] = None
        self._history: list[dict] = []
        self._busy = False
        self._reply_text = ""
        self._ai_bubble: Optional[QLabel] = None
        self._thinking_row: Optional[QWidget] = None
        self._stop_event: Optional[threading.Event] = None

        self.setFixedSize(QSize(self.SIZE, self.SIZE))
        self._stack.setCurrentIndex(0)

        self._input.returnPressed.connect(self._on_send)
        self._send_btn.clicked.connect(self._on_send)
        self._analyze_btn.clicked.connect(self._on_scan_analysis)

        self._append_bubble(
            "你好！我是 CUPEC 2026 的 AI 分析助手。\n"
            "可以随意提问，或点击下方「一键分析扫描数据」。", "ai",
        )

    # ── 拖动与切换（DPI 安全：mapFromGlobal 直接重算，无增量累加） ──

    def _press(self, event) -> None:
        if self._fullscreen:  # 全屏态不可拖动
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            self._press_offset = self.mapFromGlobal(
                event.globalPosition().toPoint()
            )

    def _move(self, event) -> None:
        if self._fullscreen:
            return
        if not (event.buttons() & Qt.MouseButton.LeftButton):
            return
        if self._press_offset is None:
            return
        local = self.mapFromGlobal(event.globalPosition().toPoint())
        if not self._dragging:
            if (local - self._press_offset).manhattanLength() \
                    < QApplication.startDragDistance():
                return
            self._dragging = True
        target = self.parentWidget().mapFromGlobal(
            event.globalPosition().toPoint()
        ) - self._press_offset
        self.move(self._clamp_pos(target))
        self.raise_()

    def _release(self, event) -> bool:
        """结束拖动；返回是否为未超阈值的干净点击（是否 toggle 由调用方决定）。"""
        clean = False
        if event.button() == Qt.MouseButton.LeftButton:
            clean = not self._dragging
            self._press_offset = None
            self._dragging = False
        return clean

    def mousePressEvent(self, event) -> None:
        if not self._expanded:  # 收起态：球面整体可点/可拖；展开态忽略冒泡点击
            self._press(event)

    def mouseMoveEvent(self, event) -> None:
        if not self._expanded:
            self._move(event)

    def mouseReleaseEvent(self, event) -> None:
        if not self._expanded and self._release(event):
            self._toggle()  # 收起态点击球面 → 展开

    def _clamp_pos(self, pos: QPoint) -> QPoint:
        p = self.parentWidget()
        if p is None:
            return pos
        # 内层 max(0, …)：页面比面板小时钉在左上角（允许溢出右下）
        return QPoint(
            max(0, min(pos.x(), max(0, p.width() - self.width()))),
            max(0, min(
                pos.y(), max(0, p.height() - self.height() - self.BOTTOM_RESERVE)
            )),
        )

    def clamp_to_parent(self) -> None:
        """窗口缩放时保持面板在页面内（全屏态始终填满页面）。"""
        p = self.parentWidget()
        if p is None:
            return
        if self._fullscreen:
            self.setFixedSize(p.size())
            self.move(0, 0)
        else:
            self.move(self._clamp_pos(self.pos()))

    def _toggle(self) -> None:
        if self._fullscreen:  # 全屏态先恢复，再正常收起
            self._toggle_fullscreen()
        self._expanded = not self._expanded
        anchor = QPoint(2, 6)  # 展开/收起时图标中心的视觉偏差
        pos = self.pos() + (anchor if self._expanded else -anchor)
        self.setFixedSize(
            self.PANEL_SIZE if self._expanded else QSize(self.SIZE, self.SIZE)
        )
        self._stack.setCurrentIndex(1 if self._expanded else 0)
        self.move(self._clamp_pos(pos))
        self.raise_()
        if self._expanded:
            self._input.setFocus()

    def _toggle_fullscreen(self) -> None:
        """全屏：填满数据分析页面并放大字号；再点恢复。"""
        self._fullscreen = not self._fullscreen
        self.setStyleSheet(_STYLE_FULL if self._fullscreen else _STYLE)
        width = self._bubble_max_width()
        for bubble in self._bubbles:
            bubble.setMaximumWidth(width)
        self._header.set_fullscreen_state(self._fullscreen)
        if self._fullscreen:
            self._saved_pos = self.pos()
            self.setFixedSize(self.parentWidget().size())
            self.move(0, 0)
        else:
            self.setFixedSize(self.PANEL_SIZE)
            self.move(self._clamp_pos(self._saved_pos))
        self.raise_()

    def showEvent(self, event) -> None:
        if not self._placed:
            self._placed = True
            p = self.parentWidget()
            # 默认左下角（右侧 3D GL 表面可能遮挡悬浮球）
            self.move(
                self.MARGIN,
                max(0, p.height() - self.height()
                    - self.MARGIN - self.BOTTOM_RESERVE),
            )
        else:
            self.clamp_to_parent()
        super().showEvent(event)

    # ── 聊天逻辑 ──

    def _on_send(self) -> None:
        if self._busy:
            return
        text = self._input.text().strip()
        if not text:
            return
        self._input.clear()
        self._send(text)

    def _on_scan_analysis(self) -> None:
        if self._busy:
            return
        # 数据源自动选择：优先页面导入的 CSV，否则实时扫描数据
        columns = self._data_analysis._columns
        if columns:
            digest = ai_manager.build_csv_digest(
                columns, self._data_analysis._file_path
            )
        else:
            digest = ai_manager.build_live_digest(self._data_store)
        if digest is None or digest.get("field") is None:
            notify_warning(
                self, "无有效数据",
                "当前数据无法构成二维网格（单行/单列扫描或整列为 NaN）。"
                "请完成一次至少两行的扫描，或检查传感器是否有有效读数。",
            )
            return

        cfg = ai_manager.load_config()
        digest_json = json.dumps(digest, ensure_ascii=False)
        logger.info(
            f"AI 分析摘要: source={digest['source']} size={len(digest_json)} bytes"
        )
        message = ai_manager.build_analysis_message(
            cfg["analysis_prompt"], digest_json
        )
        self._append_bubble("（一键分析扫描数据）", "user")
        self._send(message, display=False)

    def _send(self, text: str, display: bool = True) -> None:
        if self._busy:
            return
        if display:
            self._append_bubble(text, "user")
        self._history.append({"role": "user", "content": text})

        cfg = ai_manager.load_config()
        messages = (
            [{"role": "system", "content": cfg["system_prompt"]}]
            + self._history[-self.MAX_HISTORY:]
        )

        self._set_busy(True)
        self._reply_text = ""
        self._ai_bubble = None
        self._show_thinking()
        self._stop_event = threading.Event()

        signals = _StreamSignals(self)
        signals.chunk.connect(self._on_chunk)
        signals.finished.connect(self._on_finished)
        signals.error.connect(self._on_error)
        threading.Thread(
            target=self._run, args=(messages, signals), daemon=True,
        ).start()

    def _run(self, messages: list[dict], signals: _StreamSignals) -> None:
        try:
            for chunk in ai_manager.stream_chat(messages, self._stop_event):
                signals.chunk.emit(chunk)
            signals.finished.emit()
        except ai_manager.AIError as e:
            signals.error.emit(str(e))
        except Exception as e:
            logger.error(f"AI worker error: {e}")
            signals.error.emit(f"AI 请求异常: {e}")

    # ── 气泡与思考指示 ──

    def _append_bubble(self, text: str, kind: str) -> QLabel:
        """插入气泡（末尾 stretch 之前），返回文本标签。"""
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(0)
        label = QLabel(text)
        label.setWordWrap(True)
        label.setMaximumWidth(self._bubble_max_width())
        self._bubbles.append(label)
        label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        label.setObjectName(
            {"user": "bubbleUser", "ai": "bubbleAI", "error": "bubbleError"}[kind]
        )
        if kind == "user":
            row_layout.addStretch(1)
            row_layout.addWidget(label)
        else:
            row_layout.addWidget(label)
            row_layout.addStretch(1)
        self._chat_layout.insertWidget(self._chat_layout.count() - 1, row)
        self._scroll_bottom()
        return label

    def _bubble_max_width(self) -> int:
        return self.BUBBLE_MAX_WIDTH_FULL if self._fullscreen else self.BUBBLE_MAX_WIDTH

    def _show_thinking(self) -> None:
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(6)
        ring = IndeterminateProgressRing(row)
        ring.setFixedSize(18, 18)
        label = QLabel("正在思考中…", row)
        label.setObjectName("thinkingText")
        row_layout.addWidget(ring)
        row_layout.addWidget(label)
        row_layout.addStretch(1)
        self._chat_layout.insertWidget(self._chat_layout.count() - 1, row)
        self._thinking_row = row
        self._scroll_bottom()

    def _clear_thinking(self) -> None:
        if self._thinking_row is None:
            return
        row = self._thinking_row
        self._thinking_row = None
        row.hide()
        row.setParent(None)  # 立即移出布局；deleteLater 会留一帧幽灵行
        row.deleteLater()

    def _on_chunk(self, text: str) -> None:
        if self._ai_bubble is None:
            self._clear_thinking()
            self._ai_bubble = self._append_bubble("", "ai")
        self._ai_bubble.setText(self._ai_bubble.text() + text)
        self._reply_text += text
        self._scroll_bottom()

    def _on_finished(self) -> None:
        if not self._reply_text:
            self._clear_thinking()
            self._append_bubble("AI 未返回内容，请重试", "error")
        else:
            self._history.append({"role": "assistant", "content": self._reply_text})
            self._history = self._history[-self.MAX_HISTORY:]
        self._ai_bubble = None
        self._set_busy(False)

    def _on_error(self, msg: str) -> None:
        self._clear_thinking()
        self._append_bubble(msg, "error")
        self._ai_bubble = None
        self._set_busy(False)

    def _scroll_bottom(self) -> None:
        # 布局更新后才滚底（scrollbar maximum 延迟一帧）
        QTimer.singleShot(0, lambda: self._scroll.verticalScrollBar().setValue(
            self._scroll.verticalScrollBar().maximum()
        ))

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._input.setEnabled(not busy)
        self._send_btn.setEnabled(not busy)
        self._analyze_btn.setEnabled(not busy)
        if not busy:
            self._input.setFocus()

    def shutdown(self) -> None:
        """应用退出时中止在途请求。"""
        if self._stop_event is not None:
            self._stop_event.set()
