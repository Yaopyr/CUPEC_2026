"""AI 服务配置的读写：与旧 ai_panel 的磁盘格式保持兼容。"""

import base64
import json
from pathlib import Path

CONFIG_DIR = Path.home() / ".cupec_2026"
CONFIG_FILE = CONFIG_DIR / "ai_config.json"

DEFAULT_CONFIG = {
    "provider": "DeepSeek",
    "base_url": "",
    "model": "",
    "api_key": "",
}


def _xor_obfuscate(text: str, key: int = 0x5A) -> str:
    return "".join(chr(ord(c) ^ key) for c in text)


def encode_key(plain: str) -> str:
    return base64.b64encode(_xor_obfuscate(plain).encode()).decode()


def decode_key(encoded: str) -> str:
    try:
        return _xor_obfuscate(base64.b64decode(encoded).decode())
    except Exception:
        return ""


def load_config() -> dict:
    """读取配置；文件缺失、JSON 损坏或字段缺失时回落默认值。"""
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, json.JSONDecodeError):
        return cfg
    if not isinstance(raw, dict):
        return cfg
    for key in ("provider", "base_url", "model"):
        if raw.get(key):
            cfg[key] = raw[key]
    cfg["api_key"] = decode_key(raw.get("api_key_encrypted", "") or "")
    return cfg


def save_config(cfg: dict) -> None:
    """保存配置；明文 api_key 落盘为 api_key_encrypted。"""
    merged = {**DEFAULT_CONFIG, **cfg}
    data = {
        "provider": merged["provider"],
        "base_url": merged["base_url"],
        "model": merged["model"],
        "api_key_encrypted": encode_key(merged["api_key"]),
    }
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
