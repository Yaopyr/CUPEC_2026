"""智能体页：AI 分析面板容器。"""

from PyQt6.QtWidgets import QVBoxLayout, QWidget

from app.ui.panels.ai_panel import AIPanel


class AgentPage(QWidget):
    """智能体页 — 整页承载 AIPanel。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)

        self.ai_panel = AIPanel()
        layout.addWidget(self.ai_panel)
