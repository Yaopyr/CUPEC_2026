"""配置管理：面板状态的持久化与恢复"""

import json
import os
from typing import Optional


class Config:
    """面板配置数据"""

    def __init__(
        self,
        saved_section_idx: Optional[dict[int, int]] = None,
        sensor_index: int = 0,
        section_dir_index: int = 0,
    ) -> None:
        self.saved_section_idx: dict[int, int] = saved_section_idx or {0: 0, 1: 0}
        self.sensor_index: int = sensor_index
        self.section_dir_index: int = section_dir_index

    def to_dict(self) -> dict:
        """序列化为字典"""
        return {
            "saved_section_idx": {str(k): v for k, v in self.saved_section_idx.items()},
            "sensor_index": self.sensor_index,
            "section_dir_index": self.section_dir_index,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Config":
        """从字典反序列化"""
        raw_idx = d.get("saved_section_idx", {})
        saved_section_idx = {int(k): v for k, v in raw_idx.items()}
        return cls(
            saved_section_idx=saved_section_idx,
            sensor_index=d.get("sensor_index", 0),
            section_dir_index=d.get("section_dir_index", 0),
        )


class ConfigManager:
    """配置文件的读写管理"""

    DEFAULT_FILENAME = "panel_config.json"

    def __init__(self, filepath: Optional[str] = None) -> None:
        if filepath is None:
            filepath = os.path.join(os.path.dirname(__file__), self.DEFAULT_FILENAME)
        self._filepath = filepath

    @property
    def filepath(self) -> str:
        return self._filepath

    def load_config(self) -> Config:
        """从 JSON 文件加载配置，文件不存在时返回默认 Config"""
        if not os.path.exists(self._filepath):
            return Config()
        try:
            with open(self._filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
            return Config.from_dict(data)
        except (json.JSONDecodeError, KeyError, TypeError):
            return Config()

    def save_config(self, config: Config) -> None:
        """将配置保存为 JSON 文件"""
        with open(self._filepath, "w", encoding="utf-8") as f:
            json.dump(config.to_dict(), f, indent=2, ensure_ascii=False)
