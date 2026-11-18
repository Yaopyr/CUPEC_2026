from app.core import ai_config
from app.ui.pages.agent import AgentPage
from app.ui.pages.measurement import MeasurementPage
from app.ui.pages.settings import SettingsPage
from app.ui.status_bar import StatusBar


def test_measurement_page_composition(qapp):
    page = MeasurementPage(StatusBar())
    assert page.control is not None
    assert page.polar is not None
    assert page.waveform is not None
    assert page.analysis is not None


def test_agent_page_has_ai_panel(qapp):
    page = AgentPage()
    assert page.ai_panel is not None


def test_settings_page_saves_and_signals(qapp, monkeypatch):
    saved = {}
    monkeypatch.setattr(ai_config, "save_config", lambda cfg: saved.update(cfg))
    page = SettingsPage()
    page._provider_combo.setCurrentText("DeepSeek")
    page._base_url_edit.setText("https://x")
    page._api_key_edit.setText("sk-1")
    page._model_combo.setCurrentText("deepseek-v4-flash")
    got = []
    page.config_saved.connect(lambda: got.append(True))
    page._on_save()
    assert saved["api_key"] == "sk-1"
    assert got == [True]


def test_settings_save_failure_reports_and_does_not_emit(qapp, monkeypatch):
    """写入配置失败时通知用户，且不发出 config_saved 信号。"""
    import app.ui.pages.settings as settings_mod

    def boom(cfg):
        raise OSError("read-only")

    monkeypatch.setattr(ai_config, "save_config", boom)
    errors = []
    monkeypatch.setattr(settings_mod, "notify_error",
                        lambda *a, **k: errors.append(a))

    page = SettingsPage()
    got = []
    page.config_saved.connect(lambda: got.append(True))

    page._on_save()

    assert errors
    assert got == []
