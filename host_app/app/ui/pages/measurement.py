"""测量页：左侧控制面板滚动区 + 右侧极坐标/波形视图。"""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QScrollArea, QSplitter, QWidget,
)

from app.ui.panels.control_panel import ControlPanel
from app.ui.panels.polar_panel import PolarPanel
from app.ui.panels.waveform_panel import WaveformPanel
from app.ui.status_bar import StatusBar

CONTROL_WIDTH = 480
SCROLLBAR_WIDTH = 16


class MeasurementPage(QWidget):
    """测量页 — 控制、极坐标图与波形图三栏组合。"""

    def __init__(self, status: StatusBar, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._status = status
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        self.control = ControlPanel()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(self.control)
        scroll.setMinimumWidth(CONTROL_WIDTH + SCROLLBAR_WIDTH)

        self.polar = PolarPanel()
        self.waveform = WaveformPanel()

        right = QSplitter(Qt.Orientation.Vertical)
        right.addWidget(self.polar)
        right.addWidget(self.waveform)
        right.setStretchFactor(0, 60)
        right.setStretchFactor(1, 40)
        right.setSizes([600, 400])
        right.setChildrenCollapsible(False)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(scroll)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([CONTROL_WIDTH + SCROLLBAR_WIDTH, 1200])
        splitter.setChildrenCollapsible(False)
        layout.addWidget(splitter)
