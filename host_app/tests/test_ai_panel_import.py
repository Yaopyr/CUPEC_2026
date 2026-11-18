import app.core.ai_config as ai_config
from app.models.data_store import DataStore
from app.ui.panels.ai_panel import AIPanel
from app.utils.protocol import ScanPoint


def test_unconfigured_disables_analyze(qapp, monkeypatch):
    monkeypatch.setattr(ai_config, "load_config",
                        lambda: {"provider": "", "base_url": "",
                                 "model": "", "api_key": ""})
    p = AIPanel()
    p.reload_config()
    assert not p._btn_analyze.isEnabled()


def test_configured_enables_analyze(qapp, monkeypatch):
    monkeypatch.setattr(ai_config, "load_config",
                        lambda: {"provider": "DeepSeek", "base_url": "https://x",
                                 "model": "m", "api_key": "sk"})
    p = AIPanel()
    p.reload_config()
    assert p._btn_analyze.isEnabled()


def test_load_history_emits_and_fills_store(qapp):
    p = AIPanel()
    store = DataStore()
    p.set_data_store(store)
    got = []
    p.data_imported.connect(got.append)
    data = {"points": [ScanPoint(0.0, 1.0, 2.0, 3.0, 4.0)],
            "defects": [], "offsets": {}}
    p.load_history_data(data, "demo.csv")
    assert len(store.scan_points) == 1
    assert got == [data]
    assert "已导入 1 个采样点" in p._lbl_status.text()


def test_config_becoming_incomplete_disables_analyze(qapp, monkeypatch):
    complete = {"provider": "DeepSeek", "base_url": "https://x",
                "model": "m", "api_key": "sk"}
    incomplete = {"provider": "", "base_url": "", "model": "", "api_key": ""}
    monkeypatch.setattr(ai_config, "load_config", lambda: complete)
    p = AIPanel()
    p.reload_config()
    assert p._btn_analyze.isEnabled()

    monkeypatch.setattr(ai_config, "load_config", lambda: incomplete)
    p.reload_config()
    assert not p._btn_analyze.isEnabled()
    assert not p._client.is_configured()

    p.load_history_data({"points": [ScanPoint(0.0, 1.0, 2.0, 3.0, 4.0)],
                         "defects": [], "offsets": {}})
    assert not p._btn_analyze.isEnabled()
