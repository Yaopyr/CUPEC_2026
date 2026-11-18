import time
from pathlib import Path

import pytest

from app.ui.main_window import MainWindow
from app.ui.status_bar import StatusBar
from app.utils.protocol import ScanPoint

DEMO = Path(__file__).resolve().parents[1] / "scan_data_demo.csv"


@pytest.fixture
def window(qapp, monkeypatch):
    w = MainWindow()
    monkeypatch.setattr(w, "_start_async_defect_detection", lambda *a, **k: None)
    return w


def test_four_pages_exist(window):
    assert window._measurement is not None
    assert window._data_analysis is not None
    assert window._agent is not None
    assert window._settings is not None
    assert window.stackedWidget.count() == 4


def test_scan_point_and_done(window):
    window._on_data("10.0,0.523,0.340,0.055,20.0")
    assert window._store.scan_count == 1
    window._on_data("SCAN,DONE")
    assert window._scanning is False


def test_import_demo_csv_without_serial(window):
    window._on_import_csv(str(DEMO))
    assert window._store.scan_count > 0
    assert window._data_analysis.heatmap._img_item.image is not None


def test_import_empty_csv_keeps_state(window, tmp_path):
    empty = tmp_path / "empty.csv"
    empty.write_text("", encoding="utf-8")
    window._on_import_csv(str(empty))
    assert window._store.scan_count == 0


def test_write_export_has_three_sections(window, tmp_path):
    window._on_import_csv(str(DEMO))
    out = tmp_path / "out.csv"
    window._write_export(str(out))
    text = out.read_text(encoding="utf-8-sig")
    assert "# === CALIBRATION ===" in text
    assert "# === DEFECTS ===" in text
    assert "# === SCAN DATA ===" in text


def test_clear_resets_views(window):
    window._on_import_csv(str(DEMO))
    window._on_clear()
    assert window._store.scan_count == 0
    assert window._data_analysis.heatmap._img_item.image is None


def test_close_sends_stop(window):
    class FakeComm:
        is_connected = True
        def __init__(self):
            self.sent = []
        def send(self, cmd):
            self.sent.append(cmd)
        def disconnect(self):
            pass

    fake = FakeComm()
    window._active_comm = fake
    window._scanning = True
    window.close()
    assert '{"cmd":"stop"}' in fake.sent
    assert window._scanning is False


def test_late_defects_do_not_duplicate_scan_points(window):
    """新扫描已有点时收到迟到的缺陷结果，不能把分析面板点列表别名回 store。"""
    window._scanning = True
    window._handle_scan_point(
        ScanPoint(angle=1.0, b1=1.0, b2=2.0, b3=3.0, screw_mm=0.0))
    window._on_defects_found([])
    window._handle_scan_point(
        ScanPoint(angle=2.0, b1=1.0, b2=2.0, b3=3.0, screw_mm=0.0))
    assert window._store.scan_count == 2
    assert len(window._store.scan_points) == 2


def test_history_import_stops_active_serial_scan(window):
    """串口扫描中导入历史数据：先发 stop，再复位状态与进度条。"""
    class FakeComm:
        is_connected = True
        def __init__(self):
            self.sent = []
        def send(self, cmd):
            self.sent.append(cmd)
        def disconnect(self):
            pass

    fake = FakeComm()
    window._active_comm = fake
    window._scanning = True
    window._measurement.control.set_scan_progress(42, True)
    window._on_history_data_imported({
        "points": [ScanPoint(angle=1.0, b1=1.0, b2=2.0, b3=3.0, screw_mm=0.0)],
        "defects": [],
        "offsets": {},
    })
    assert '{"cmd":"stop"}' in fake.sent
    assert window._scanning is False
    assert window._measurement.control.bar_progress.value() == 0


def test_status_message_timeout_does_not_clear_newer_message(qapp):
    bar = StatusBar()
    bar.show_message("a", 100)
    bar.show_message("b")

    deadline = time.monotonic() + 0.25
    while time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)

    assert bar.message_text == "b"


def test_sensor_switch_during_scan_does_not_duplicate_points(window):
    """扫描中切换传感器触发 refresh，不能把分析面板点列表别名回 store。"""
    combo = window._data_analysis._sensor_combo
    if combo.currentIndex() == 1:
        # 确保随后切到 SEN2 时真的触发 currentIndexChanged
        combo.setCurrentIndex(0)
    window._on_data("10.0,0.523,0.340,0.055,20.0")
    window._scanning = True
    combo.setCurrentIndex(1)
    window._handle_scan_point(ScanPoint(20.0, 1.0, 2.0, 3.0, 20.0))
    assert window._store.scan_count == len(window._store.scan_points) == 2


def test_import_csv_stops_active_serial_scan(window):
    """串口扫描中导入 CSV：先向设备发 stop，且不产生重复采样点。"""
    class FakeComm:
        is_connected = True
        def __init__(self):
            self.sent = []
        def send(self, cmd):
            self.sent.append(cmd)
        def disconnect(self):
            pass

    fake = FakeComm()
    window._active_comm = fake
    window._scanning = True
    window._measurement.control.set_scan_progress(42, True)

    window._on_import_csv(str(DEMO))

    assert '{"cmd":"stop"}' in fake.sent
    assert window._scanning is False
    assert window._store.scan_count == len(window._store.scan_points)


def test_export_failure_is_reported(window, tmp_path, monkeypatch):
    """导出写入失败（目录不存在）时不应抛出异常，而是通知用户。"""
    import app.ui.main_window as mw
    from PyQt6.QtWidgets import QFileDialog

    window._on_import_csv(str(DEMO))
    target = tmp_path / "no_such_dir" / "out.csv"
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName",
        staticmethod(lambda *a, **k: (str(target), "")))
    errors = []
    monkeypatch.setattr(mw, "notify_error",
                        lambda *a, **k: errors.append(a))

    window._on_export()

    assert errors
