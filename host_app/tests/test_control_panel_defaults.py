"""测量控制页默认参数、扫描起始Y 与平台 Y 范围(0~130)的回归测试。"""


def test_scan_defaults(qapp):
    from PyQt6.QtWidgets import QLabel
    from app.panels.control_panel import ControlPanel

    cp = ControlPanel()
    assert cp._home_speed.value() == 20.0
    assert cp._scan_spins["z"].value() == 1.0
    assert cp._scan_spins["resx"].value() == 0.1
    assert cp._scan_spins["resy"].value() == 0.5
    assert cp._scan_spins["speed"].value() == 15.0
    assert cp._line_radio.isChecked() and not cp._point_radio.isChecked()
    assert cp._scan_spins["y0"].value() == 0.0
    assert cp._scan_spins["y1"].value() == 130.0
    assert cp._scan_spins["y0"].maximum() == 130.0
    assert cp._scan_spins["y1"].maximum() == 130.0
    assert any("扫描起始Y" in lb.text() for lb in cp.findChildren(QLabel))


def test_config_group_has_no_y_limits(qapp):
    from app.panels.control_panel import ControlPanel

    cp = ControlPanel()
    assert set(cp._config_spins) == {"x", "z"}


def test_numeric_editors_keep_visible_width(qapp):
    """隐藏微调箭头后，内部文本编辑区不能被压缩到不可见。"""
    from PyQt6.QtWidgets import QLineEdit
    from app.panels.control_panel import ControlPanel

    cp = ControlPanel()
    cp.resize(750, 1200)
    cp.show()
    qapp.processEvents()
    for spin in cp._scan_spins.values():
        spin._fix_text_geometry()
        editor = spin.findChild(QLineEdit)
        assert editor is not None
        assert editor.width() > 30


def test_y_start_must_be_less_than_end(qapp):
    from app.panels.control_panel import ControlPanel

    cp = ControlPanel()
    emitted = []
    cp.scan_start.connect(lambda cfg: emitted.append(cfg))
    cp._scan_spins["y0"].setValue(130.0)
    cp._scan_spins["y1"].setValue(0.0)
    cp._on_start_scan()
    assert emitted == []


def test_y_scan_rejects_equal_start_and_end(qapp):
    from app.panels.control_panel import ControlPanel

    cp = ControlPanel()
    cp._dir_y_radio.setChecked(True)
    emitted = []
    cp.scan_start.connect(lambda cfg: emitted.append(cfg))
    cp._scan_spins["y0"].setValue(130.0)
    cp._scan_spins["y1"].setValue(130.0)
    cp._on_start_scan()
    assert emitted == []


def test_x_scan_allows_equal_start_and_end(qapp):
    from app.panels.control_panel import ControlPanel

    cp = ControlPanel()
    cp._dir_x_radio.setChecked(True)
    emitted = []
    cp.scan_start.connect(lambda cfg: emitted.append(cfg))
    cp._scan_spins["y0"].setValue(50.0)
    cp._scan_spins["y1"].setValue(50.0)
    cp._on_start_scan()
    assert len(emitted) == 1
    assert emitted[0].dir == "x"


def test_protocol_defaults():
    from app.utils.protocol import ScanConfig, PlatformConfig

    c = ScanConfig()
    assert c.cmd == "scan_line" and c.z_mm == 1.0
    assert c.res_x_mm == 0.1 and c.res_y_mm == 0.5
    assert c.speed_mmps == 15.0 and c.y1_mm == 130.0
    p = PlatformConfig()
    assert (p.y_min_mm, p.y_max_mm) == (0.0, 130.0)


def test_valid_scan_params_emit_line_config(qapp):
    from app.panels.control_panel import ControlPanel

    cp = ControlPanel()
    emitted = []
    cp.scan_start.connect(lambda cfg: emitted.append(cfg))
    cp._scan_spins["y0"].setValue(0.0)
    cp._scan_spins["y1"].setValue(130.0)
    cp._on_start_scan()
    assert len(emitted) == 1
    assert emitted[0].cmd == "scan_line"


def test_apply_config_sends_fixed_y_range(qapp):
    from app.panels.control_panel import ControlPanel

    cp = ControlPanel()
    emitted = []
    cp.config_apply.connect(lambda cfg: emitted.append(cfg))
    cp._on_apply_config()
    assert len(emitted) == 1
    assert (emitted[0].y_min_mm, emitted[0].y_max_mm) == (0.0, 130.0)
