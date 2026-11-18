"""可复用的 Fluent 辅助控件。"""

from PyQt6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import CardWidget, SubtitleLabel


def create_card_section(title: str, parent: QWidget | None = None
                        ) -> tuple[CardWidget, QVBoxLayout]:
    """创建带标题的 Fluent Card 区域。

    返回 (card, inner_layout)，调用者向 inner_layout 添加业务控件。
    """
    card = CardWidget(parent)
    layout = QVBoxLayout(card)
    layout.setContentsMargins(12, 8, 12, 12)
    layout.setSpacing(6)
    layout.addWidget(SubtitleLabel(title))
    return card, layout
