def _build_interface():
    from app.main_window import MeasurementInterface, _StatusWidget
    from app.panels.analysis_panel import AnalysisPanel
    from app.panels.control_panel import ControlPanel
    from app.panels.heatmap_panel import HeatmapPanel

    cp = ControlPanel()
    iface = MeasurementInterface(cp, HeatmapPanel(), AnalysisPanel(), _StatusWidget())
    return iface, cp


def _find_scroll(iface):
    from PyQt6.QtWidgets import QScrollArea

    return iface.findChild(QScrollArea, "controlColumnScroll")


def test_left_column_is_scroll_wrapped(qapp):
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QScrollArea

    iface, cp = _build_interface()
    scroll = _find_scroll(iface)

    assert scroll is not None
    assert scroll.widget() is cp
    assert scroll.widgetResizable()
    assert scroll.frameShape() == QScrollArea.Shape.NoFrame
    assert scroll.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    assert scroll.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAsNeeded
    assert cp.minimumWidth() == 480


def test_scrollbar_appears_when_height_is_tight(qapp):
    iface, cp = _build_interface()
    scroll = _find_scroll(iface)
    scroll.setFixedHeight(250)
    iface.resize(900, 500)
    iface.show()
    qapp.processEvents()
    assert scroll.verticalScrollBar().maximum() > 0
    # 出条后内容可用宽度仍不小于左栏最小宽度，且不出现横向滚动条
    assert scroll.viewport().width() >= cp.minimumWidth()
    assert scroll.horizontalScrollBar().maximum() == 0
    iface.close()


def test_no_scrollbar_when_content_fits(qapp):
    iface, cp = _build_interface()
    scroll = _find_scroll(iface)
    scroll.setFixedHeight(cp.sizeHint().height() + 50)
    iface.show()
    qapp.processEvents()
    assert scroll.verticalScrollBar().maximum() == 0
    # 视口足够高时内容撑满视口，不留空白
    assert cp.height() >= scroll.viewport().height()
    iface.close()
