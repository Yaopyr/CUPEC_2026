from PyQt6.QtCore import Qt
from qfluentwidgets import CardWidget, SubtitleLabel

from app.ui.widgets import create_card_section
from app.ui.status_bar import StatusBar
from app.utils.log_buffer import LogBuffer


def test_force_light_color_scheme_calls_platform_api():
    from app.ui.theme import force_light_color_scheme

    class _Hints:
        value = None
        def setColorScheme(self, value):
            self.value = value

    class _App:
        def __init__(self):
            self.hints = _Hints()
        def styleHints(self):
            return self.hints

    app = _App()
    assert force_light_color_scheme(app) is True
    assert app.hints.value == Qt.ColorScheme.Light


def test_force_light_tolerates_old_qt():
    from app.ui.theme import force_light_color_scheme

    class _App:
        def styleHints(self):
            return object()

    assert force_light_color_scheme(_App()) is False


def test_card_section_contains_title(qapp):
    card, layout = create_card_section("测试标题")
    assert isinstance(card, CardWidget)
    assert layout is not None
    assert any(lb.text() == "测试标题" for lb in card.findChildren(SubtitleLabel))


def test_status_bar_texts(qapp):
    bar = StatusBar()
    bar.show_message("扫描中")
    bar.set_connection_text("已连接")
    assert bar.message_text == "扫描中"
    assert bar.connection_text == "已连接"


def test_log_buffer_since_and_capacity():
    buf = LogBuffer(capacity=3)
    for i in range(5):
        buf.append(f"L{i}")
    lines, cursor = buf.since(0)
    assert lines == ["L2", "L3", "L4"]
    assert cursor == 5
    lines, cursor = buf.since(cursor)
    assert lines == []
