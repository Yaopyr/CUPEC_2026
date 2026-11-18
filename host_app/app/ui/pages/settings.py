"""设置页：AI 服务配置与关于信息。"""

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget,
)
from qfluentwidgets import (
    BodyLabel, ComboBox, EditableComboBox, LineEdit, PasswordLineEdit,
    PrimaryPushButton, PushButton,
)

from app.ai.openai_compat_client import PROVIDER_PRESETS
from app.core import ai_config
from app.ui.notifications import notify_error
from app.ui.widgets import create_card_section
from app.utils.logger import logger


class SettingsPage(QWidget):
    """设置页 — 服务商预设回填，保存写入 ai_config。"""

    config_saved = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._setup_ui()
        self._load_config()

    def _setup_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        layout.addWidget(self._create_ai_card())
        layout.addWidget(self._create_about_card())
        layout.addStretch()
        scroll.setWidget(container)
        outer.addWidget(scroll)

    def _create_ai_card(self) -> QWidget:
        card, layout = create_card_section("AI 助手")

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)

        grid.addWidget(BodyLabel("服务商"), 0, 0)
        self._provider_combo = ComboBox()
        self._provider_combo.addItems(list(PROVIDER_PRESETS))
        self._provider_combo.currentTextChanged.connect(self._on_provider_changed)
        grid.addWidget(self._provider_combo, 0, 1)

        grid.addWidget(BodyLabel("Base URL"), 1, 0)
        self._base_url_edit = LineEdit()
        self._base_url_edit.setPlaceholderText("https://api.example.com/v1")
        grid.addWidget(self._base_url_edit, 1, 1)

        grid.addWidget(BodyLabel("API Key"), 2, 0)
        self._api_key_edit = PasswordLineEdit()
        self._api_key_edit.setPlaceholderText("sk-...")
        grid.addWidget(self._api_key_edit, 2, 1)

        grid.addWidget(BodyLabel("模型"), 3, 0)
        self._model_combo = EditableComboBox()
        self._model_combo.setPlaceholderText("模型名称")
        grid.addWidget(self._model_combo, 3, 1)
        layout.addLayout(grid)

        buttons = QHBoxLayout()
        self._btn_save = PrimaryPushButton("保存")
        self._btn_save.clicked.connect(self._on_save)
        buttons.addWidget(self._btn_save)
        self._btn_reset = PushButton("恢复默认")
        self._btn_reset.clicked.connect(self._on_reset)
        buttons.addWidget(self._btn_reset)
        buttons.addStretch()
        layout.addLayout(buttons)

        self._status_label = BodyLabel("")
        layout.addWidget(self._status_label)

        return card

    def _create_about_card(self) -> QWidget:
        card, layout = create_card_section("关于 CUPEC 2026")
        layout.addWidget(BodyLabel("CUPEC 2026 — 3 通道 TMR 磁场扫描上位机"))
        layout.addWidget(BodyLabel("Fluent 界面重构版本"))
        return card

    # ── 配置读写 ──

    def _load_config(self) -> None:
        cfg = ai_config.load_config()
        self._provider_combo.blockSignals(True)
        self._provider_combo.setCurrentText(cfg.get("provider") or "DeepSeek")
        self._provider_combo.blockSignals(False)
        self._base_url_edit.setText(cfg.get("base_url") or "")
        self._model_combo.setCurrentText(cfg.get("model") or "")
        self._api_key_edit.setText(cfg.get("api_key") or "")

    def _on_provider_changed(self, provider: str) -> None:
        preset = PROVIDER_PRESETS.get(provider, {})
        self._base_url_edit.setText(preset.get("base_url", ""))
        self._model_combo.clear()
        self._model_combo.addItems(preset.get("models", []))
        self._model_combo.setCurrentText(preset.get("default_model", ""))

    def _on_save(self) -> None:
        try:
            ai_config.save_config({
                "provider": self._provider_combo.currentText(),
                "base_url": self._base_url_edit.text().strip(),
                "model": self._model_combo.currentText().strip(),
                "api_key": self._api_key_edit.text().strip(),
            })
        except Exception as e:
            logger.error(f"保存 AI 配置失败: {e}")
            self._status_label.setText("保存失败")
            notify_error(self, "保存失败", str(e))
            return
        self._status_label.setText("已保存")
        self.config_saved.emit()

    def _on_reset(self) -> None:
        """恢复当前服务商的预设值，仅回填表单，不写入配置。"""
        self._on_provider_changed(self._provider_combo.currentText())
        self._api_key_edit.setText("")
        self._status_label.setText("已恢复默认（未保存）")
