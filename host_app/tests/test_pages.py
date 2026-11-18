from app.core import ai_config
from app.models.data_store import DataStore
from app.ui.pages.agent import AgentPage
from app.ui.pages.data_analysis import DataAnalysisPage
from app.ui.pages.measurement import MeasurementPage
from app.ui.pages.settings import SettingsPage
from app.ui.status_bar import StatusBar
from app.utils.protocol import ScanPoint


def test_measurement_page_composition(qapp):
    page = MeasurementPage(StatusBar())
    assert page.control is not None
    assert page.polar is not None
    assert page.waveform is not None


def test_data_analysis_page_sensor_and_refresh(qapp):
    store = DataStore()
    store.load_points([
        ScanPoint(angle=0.0, b1=1.0, b2=2.0, b3=3.0, screw_mm=0.0),
        ScanPoint(angle=0.0, b1=1.0, b2=2.0, b3=3.0, screw_mm=10.0),
    ])
    page = DataAnalysisPage(store)
    page._sensor_combo.setCurrentIndex(1)
    assert page.sensor_index == 2
    assert page.analysis.sensor_index == 2
    page.refresh()
    assert page.heatmap._img_item.image is not None


def test_agent_page_has_ai_panel(qapp):
    page = AgentPage()
    assert page.ai_panel is not None


def test_data_analysis_page_empty_refresh(qapp):
    page = DataAnalysisPage(DataStore())
    page.refresh()
    assert page.heatmap._img_item.image is None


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
