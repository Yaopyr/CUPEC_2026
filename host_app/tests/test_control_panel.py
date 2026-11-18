import pytest
from app.ui.panels.control_panel import ControlPanel


@pytest.fixture
def panel(qapp):
    return ControlPanel()


def test_default_speeds_are_500(panel):
    assert panel.sp_rotary_speed.value() == 500
    assert panel.sp_scan_speed.value() == 500


def test_motor_commands(panel):
    got = []
    panel.sig_send_command.connect(got.append)
    panel._on_zero()
    panel._on_home()
    panel._on_stop()
    assert got == ['{"cmd":"zero"}', '{"cmd":"home"}', '{"cmd":"stop"}']


def test_move_and_rotate(panel):
    got = []
    panel.sig_send_command.connect(got.append)
    panel.sp_screw.setValue(12.5)
    panel.sp_linear_speed.setValue(1000)
    panel._on_move()
    panel.sp_rotate.setValue(90)
    panel.sp_rotary_speed.setValue(100)
    panel._on_rotate()
    assert got == [
        '{"cmd":"move","x":12.5,"speed":1000}',
        '{"cmd":"rotate","angle":90,"speed":100}',
    ]


def test_scan_emits_config_then_scan(panel):
    got = []
    panel.sig_send_command.connect(got.append)
    panel.sp_travel.setValue(180)
    panel.sp_step.setValue(1)
    panel.sp_scan_speed.setValue(100)
    panel.chk_home_first.setChecked(False)
    panel._on_scan()
    assert got == ['{"cmd":"config","x":180}', '{"cmd":"scan","step":1,"speed":100}']


def test_filter_params_emitted(panel):
    got = []
    panel.sig_filter_params.connect(lambda *a: got.append(a))
    panel.sp_deadzone.setValue(1.0)
    panel.sp_spike.setValue(15.0)
    panel.sp_alpha.setValue(0.4)
    panel._on_filter_apply()
    assert got == [(1.0, 15.0, 0.4)]


def test_fake_connection_and_progress(panel):
    panel.show_fake_connection("COM3")
    assert panel.btn_serial_connect.text() == "已连接"
    panel.set_scan_progress(37.6, True)
    assert panel.bar_progress.format() == "扫描中 - 37%"
    panel.clear_fake_connection()
    assert panel.btn_serial_connect.text() == "连接串口"


def test_export_and_clear_signals(panel):
    got = []
    panel.sig_export.connect(lambda: got.append("export"))
    panel.sig_clear.connect(lambda: got.append("clear"))
    panel._on_export()
    panel._on_clear()
    assert got == ["export", "clear"]
