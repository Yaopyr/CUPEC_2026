from app.ui.panels.waveform_panel import WaveformPanel
from app.utils.protocol import ScanPoint


def test_realtime_append_and_clear(qapp):
    p = WaveformPanel()
    for i in range(60):
        p.append(1.0, 2.0, 3.0, True, float(i))
    assert len(p._buffers[1]) > 0
    p.clear()
    assert p._buffers[1] == []
    assert p._static_mode is False


def test_show_full_enters_static(qapp):
    p = WaveformPanel()
    pts = [ScanPoint(angle=0.0, b1=1.0, b2=2.0, b3=3.0, screw_mm=0.0)
           for _ in range(50)]
    p.show_full(pts)
    assert p._static_mode is True
    p.append(9, 9, 9, True, 0.0)
    assert len(p._buffers[1]) == 50


def test_plot_background_is_white(qapp):
    p = WaveformPanel()
    assert p._plot.backgroundBrush().color().name() == "#ffffff"
