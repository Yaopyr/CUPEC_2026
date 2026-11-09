from app.communication.serial_comm import format_port_label
from app.panels.control_panel import ControlPanel

def test_label_with_description():
    assert format_port_label("COM3", "USB-SERIAL CH340") == "COM3 — USB-SERIAL CH340"

def test_label_without_description():
    assert format_port_label("COM9", None) == "COM9"
    assert format_port_label("COM9", "n/a") == "COM9"

def test_manual_port_text_is_used(qapp):
    cp = ControlPanel()
    cp.update_serial_ports([("COM3", "COM3 — USB-SERIAL CH340")])
    cp._serial_port_combo.setCurrentText("COM9")
    assert cp._current_serial_port() == "COM9"

def test_selected_port_uses_device_name(qapp):
    cp = ControlPanel()
    cp.update_serial_ports([("COM3", "COM3 — USB-SERIAL CH340")])
    cp._serial_port_combo.setCurrentIndex(0)
    assert cp._current_serial_port() == "COM3"
