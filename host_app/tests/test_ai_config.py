import json

import app.core.ai_config as ai_config


def test_encode_decode_roundtrip():
    assert ai_config.decode_key(ai_config.encode_key("sk-test")) == "sk-test"


def test_save_and_load_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(ai_config, "CONFIG_FILE", tmp_path / "ai_config.json")
    ai_config.save_config({
        "provider": "DeepSeek", "base_url": "https://x", "model": "m", "api_key": "sk-1",
    })
    cfg = ai_config.load_config()
    assert cfg == {
        "provider": "DeepSeek", "base_url": "https://x", "model": "m", "api_key": "sk-1",
    }


def test_load_legacy_encrypted_file(tmp_path, monkeypatch):
    path = tmp_path / "ai_config.json"
    path.write_text(json.dumps({
        "provider": "Kimi", "base_url": "u", "model": "m",
        "api_key_encrypted": ai_config.encode_key("sk-2"),
    }), encoding="utf-8")
    monkeypatch.setattr(ai_config, "CONFIG_FILE", path)
    assert ai_config.load_config()["api_key"] == "sk-2"


def test_corrupted_file_returns_defaults(tmp_path, monkeypatch):
    path = tmp_path / "ai_config.json"
    path.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(ai_config, "CONFIG_FILE", path)
    cfg = ai_config.load_config()
    assert cfg["api_key"] == "" and cfg["provider"] == "DeepSeek"
