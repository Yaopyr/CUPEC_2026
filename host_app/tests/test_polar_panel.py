from app.ui.panels.polar_panel import PolarPanel
from app.utils.protocol import ScanPoint


def _ring(screw, spike=None):
    return [ScanPoint(angle=float(a), b1=(20.0 if a == spike else 5.0),
                      b2=5.0, b3=5.0, screw_mm=screw) for a in range(360)]


def test_anomaly_detection_finds_spike(qapp):
    p = PolarPanel()
    p.set_scan_data(_ring(10.0, 100))
    assert any(round(a) == 100 for a, *_ in p._anomalies[1])


def test_offsets_and_clear(qapp):
    p = PolarPanel()
    p.set_scan_data(_ring(10.0, 100))
    p.set_sensor_offsets({1: 0.0, 2: 180.0, 3: 90.0})
    assert p._sensor_offsets[2] == 180.0
    p.reset_sensor_offsets()
    assert p._sensor_offsets == PolarPanel.SENSOR_ANGLE_OFFSETS
    p.clear()
    assert p._scan_points == []
    assert p._max_gs == 10.0


def test_empty_data_does_not_crash(qapp):
    p = PolarPanel()
    p.set_scan_data([])
    p.clear()


def test_annotations_off_by_default(qapp):
    p = PolarPanel()
    assert p._show_anomalies is False
    assert p._show_defects is False
