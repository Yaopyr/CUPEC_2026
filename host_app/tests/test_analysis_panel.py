from app.core.config_manager import ConfigManager
from app.ui.panels.analysis_panel import AnalysisPanel
from app.utils.protocol import DefectRecord, ScanPoint


def _panel(tmp_path):
    return AnalysisPanel(config_manager=ConfigManager(str(tmp_path / "panel.json")))


def test_stats_and_sections(qapp, tmp_path):
    p = _panel(tmp_path)
    p.update_stats({"count": 10, "min": -1.2345, "max": 2.0,
                    "mean": 0.5, "std": 0.1, "p2p": 3.2})
    assert p._stat_labels["点数"].text() == "10"
    assert p._stat_labels["最小值(Gs)"].text() == "-1.234"
    pts = [ScanPoint(angle=0.0, b1=1, b2=1, b3=1, screw_mm=0.0),
           ScanPoint(angle=0.0, b1=1, b2=1, b3=1, screw_mm=10.0)]
    p.update_scan_data(pts)
    assert p._section_pos.count() == 2


def test_defects_table(qapp, tmp_path):
    p = _panel(tmp_path)
    p.update_defects([DefectRecord(
        screw_mm=10, angle_deg=90, max_gs=5.5, confirming=3,
        confirming_sensors=[1, 2, 3], confidence="high", span_mm=2,
        span_deg=10, screw_start_mm=9, screw_end_mm=11,
        angle_start_deg=85, angle_end_deg=95, shape="patch", sub_points=4)])
    assert p._defect_table.rowCount() == 1
    assert p._defect_table.item(0, 7).text() == "HIGH"


def test_sensor_index_persisted(qapp, tmp_path):
    path = tmp_path / "panel.json"
    p = AnalysisPanel(config_manager=ConfigManager(str(path)))
    p.set_sensor_index(2)
    assert p.sensor_index == 2
    assert ConfigManager(str(path)).load_config().sensor_index == 1


def test_empty_data_does_not_crash(qapp, tmp_path):
    p = _panel(tmp_path)
    p.update_scan_data([])
    p.update_defects([])
    p.clear()
