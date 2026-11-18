# tube 上位机 Fluent 风格重构 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 `CUPEC_2026-tube/host_app` 的 UI 层整体重构为 Code_2.1 的 Fluent 风格（四页导航、卡片分区、Fluent 控件、InfoBar 通知），业务逻辑保持不变。

**Architecture:** 新建 `app/ui` 包承载全部界面：主题、卡片、通知、状态栏、`FluentWindow` 主窗口、四个页面容器、六个面板。串口、协议、DataStore、AI 客户端、docx 导出、模拟回放模块原样复用。旧 `app/panels/*` 与 `app/main_window.py` 在新 UI 功能对齐后删除。

**Tech Stack:** Python 3.13, PyQt6, PyQt6-Fluent-Widgets, pyqtgraph, numpy, pyserial, openai, python-docx, pytest。

**Spec:** `C:\Users\Yaopyr\Documents\Code\Projects\CUPEC_2026-tube\docs\superpowers\specs\2026-11-18-tube-host-app-fluent-refactor-design.md`

## Global Constraints

- 目标仓库：`C:\Users\Yaopyr\Documents\Code\Projects\CUPEC_2026-tube`；参考仓库 `CUPEC_2026/Code_2.1` 只读，不修改。
- 强制浅色主题；主题色 `#1976D2`；不做深色模式；`FluentWindow` 不设 `QMenuBar`。
- 不修改 `app/utils/protocol.py`、`app/models/data_store.py`、`app/communication/*`、`app/ai/*`、`app/utils/docx_exporter.py`、`app/simulation/player.py`、`app/utils/logger.py`。
- 所有测试从 `host_app` 目录运行：`python -m pytest tests -q`；`tests/conftest.py` 设置 `QT_QPA_PLATFORM=offscreen`。
- 目标仓库已初始化 git（分支 `refactor/fluent-ui`）：每个任务完成时提交一次，提交信息用 `feat:` / `test:` 前缀；任务评审使用 BASE..HEAD 的 diff。
- 本次不实际构建 exe；只静态更新 `build_exe.py`。

## Review Focus

1. 未连接串口时导入 CSV / 模拟扫描 / 导出仍可用（演示模式不依赖真实串口）。
2. 扫描中关闭窗口：先发 `stop`、停回放、清理分析线程，不能崩溃或卡死。
3. CSV 缺节、空文件、损坏文件：提示后保持原状态，不能崩溃。
4. AI 未配置、Key 无效、网络失败：按钮状态正确、错误可见、界面不卡死。
5. 空数据、单圈数据：极坐标、热力图、截面曲线不崩溃，显示等待状态。

---

### Task 1: UI 基础设施（主题 / 卡片 / 通知 / 状态栏 / 日志缓冲）

**Files:**
- Create: `host_app/app/ui/__init__.py`
- Create: `host_app/app/ui/theme.py`
- Create: `host_app/app/ui/widgets.py`
- Create: `host_app/app/ui/notifications.py`
- Create: `host_app/app/ui/status_bar.py`
- Create: `host_app/app/utils/log_buffer.py`
- Create: `host_app/tests/conftest.py`
- Test: `host_app/tests/test_ui_infra.py`

**Interfaces:**
- Consumes: 参考实现 `CUPEC_2026/Code_2.1/host_app/app/theme.py`、`widgets.py`、`notifications.py`、`utils/log_buffer.py`。
- Produces:
  - `theme.THEME_COLOR: str = "#1976D2"`、`theme.apply_theme(app) -> None`、`theme.force_light_color_scheme(app) -> bool`
  - `widgets.create_card_section(title: str, parent: QWidget | None = None) -> tuple[CardWidget, QVBoxLayout]`
  - `notifications.notify_error/notify_warning/notify_info/notify_success(parent, title, content, duration=...) -> None`
  - `status_bar.StatusBar`：`show_message(msg: str, timeout: int = 0) -> None`、`set_connection_text(text: str) -> None`、属性 `message_text`、`connection_text`
  - `log_buffer.LogBuffer`：`append(text)`、`snapshot() -> list[str]`、`since(cursor: int) -> tuple[list[str], int]`、`total -> int`；模块级 `log_buffer`；`install(level=logging.INFO) -> LogBuffer`

- [ ] **Step 1: 写失败测试**

`tests/conftest.py`：

```python
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest


@pytest.fixture(scope="session")
def qapp():
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app
    for widget in list(app.topLevelWidgets()):
        widget.close()
        widget.deleteLater()
    app.processEvents()
```

`tests/test_ui_infra.py`：

```python
from PyQt6.QtCore import Qt
from qfluentwidgets import CardWidget, SubtitleLabel

from app.ui.widgets import create_card_section
from app.ui.status_bar import StatusBar
from app.utils.log_buffer import LogBuffer


def test_force_light_color_scheme_calls_platform_api():
    from app.ui.theme import force_light_color_scheme

    class _Hints:
        value = None
        def setColorScheme(self, value):
            self.value = value

    class _App:
        def __init__(self):
            self.hints = _Hints()
        def styleHints(self):
            return self.hints

    app = _App()
    assert force_light_color_scheme(app) is True
    assert app.hints.value == Qt.ColorScheme.Light


def test_force_light_tolerates_old_qt():
    from app.ui.theme import force_light_color_scheme

    class _App:
        def styleHints(self):
            return object()

    assert force_light_color_scheme(_App()) is False


def test_card_section_contains_title(qapp):
    card, layout = create_card_section("测试标题")
    assert isinstance(card, CardWidget)
    assert layout is not None
    assert any(lb.text() == "测试标题" for lb in card.findChildren(SubtitleLabel))


def test_status_bar_texts(qapp):
    bar = StatusBar()
    bar.show_message("扫描中")
    bar.set_connection_text("已连接")
    assert bar.message_text == "扫描中"
    assert bar.connection_text == "已连接"


def test_log_buffer_since_and_capacity():
    buf = LogBuffer(capacity=3)
    for i in range(5):
        buf.append(f"L{i}")
    lines, cursor = buf.since(0)
    assert lines == ["L2", "L3", "L4"]
    assert cursor == 5
    lines, cursor = buf.since(cursor)
    assert lines == []
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd host_app && python -m pytest tests/test_ui_infra.py -q`
Expected: FAIL，`ModuleNotFoundError: app.ui`。

- [ ] **Step 3: 实现基础设施**

- `theme.py` 照搬 Code_2.1 的 `THEME_COLOR`、`THEME_MODE`、`force_light_color_scheme`、`apply_theme`。
- `widgets.py` 照搬 `create_card_section`（`CardWidget` + `QVBoxLayout` + `SubtitleLabel`）。
- `notifications.py` 照搬四个 `notify_*`，使用 `InfoBarPosition.TOP_RIGHT`。
- `status_bar.py`：`StatusBar(QWidget)`，水平布局左侧消息 `QLabel`、右侧连接 `QLabel`；`show_message` 设置文本，`timeout > 0` 时用单次 `QTimer` 清空；提供 `message_text` / `connection_text` 只读属性。
- `app/utils/log_buffer.py` 照搬 Code_2.1（`LogBuffer`、`LogBufferHandler`、`log_buffer`、`install`）。

- [ ] **Step 4: 运行测试确认通过**

Run: `cd host_app && python -m pytest tests/test_ui_infra.py -q`
Expected: PASS（5 passed）。

- [ ] **Step 5: 检查点**

Run: `cd host_app && python -m pytest tests -q`
Expected: 全绿。

---

### Task 2: AI 配置模块提取

**Files:**
- Create: `host_app/app/core/ai_config.py`
- Test: `host_app/tests/test_ai_config.py`

**Interfaces:**
- Consumes: 旧实现 `app/panels/ai_panel.py` 顶部的 `CONFIG_DIR`、`CONFIG_FILE`、`_xor_obfuscate`、`_encode_key`、`_decode_key`、`_load_config`、`_save_config`。
- Produces:
  - `ai_config.CONFIG_DIR: Path`、`CONFIG_FILE: Path`
  - `ai_config.encode_key(plain: str) -> str`、`decode_key(encoded: str) -> str`
  - `ai_config.load_config() -> dict`，键固定为 `provider`、`base_url`、`model`、`api_key`（已解密）
  - `ai_config.save_config(cfg: dict) -> None`，接受明文 `api_key`，落盘为 `api_key_encrypted`

- [ ] **Step 1: 写失败测试**

```python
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
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd host_app && python -m pytest tests/test_ai_config.py -q`
Expected: FAIL，`ModuleNotFoundError: app.core.ai_config`。

- [ ] **Step 3: 实现 `app/core/ai_config.py`**

`DEFAULT_CONFIG = {"provider": "DeepSeek", "base_url": "", "model": "", "api_key": ""}`。`load_config` 读取 `CONFIG_FILE`，JSON 损坏或字段缺失时回落默认值；兼容旧键 `api_key_encrypted`。`save_config` 合并默认值，写 `api_key_encrypted`，不写明文。

- [ ] **Step 4: 运行测试确认通过**

Run: `cd host_app && python -m pytest tests/test_ai_config.py -q`
Expected: PASS（4 passed）。

---

### Task 3: 控制面板 ControlPanel

**Files:**
- Create: `host_app/app/ui/panels/__init__.py`
- Create: `host_app/app/ui/panels/control_panel.py`
- Test: `host_app/tests/test_control_panel.py`

**Interfaces:**
- Consumes: `app.communication.serial_comm.SerialComm.list_devices() -> list[str]`；`app.utils.protocol.CommandBuilder`；旧实现 `app/panels/control_panel.py` 的全部控件与命令。
- Produces: `ControlPanel(QWidget)`，信号与方法签名与旧面板一致：
  - `sig_serial_connect(str)`、`sig_serial_disconnect()`、`sig_send_command(str)`、`sig_filter_params(float, float, float)`、`sig_import_csv(str)`、`sig_sim_stop()`、`sig_sim_scan(str)`、`sig_sim_speed(float)`、`sig_export()`、`sig_clear()`
  - `refresh_ports()`、`set_connection_state(conn_type, connected)`、`show_fake_connection(port="COM3")`、`clear_fake_connection()`、`set_scan_progress(pct, running)`、`set_filter_state(enabled)`、`sim_speed -> float`
  - 公开控件属性：`cmb_port`、`btn_serial_connect`、`sp_screw`、`sp_screw_to`、`sp_rotate`、`sp_rotate_to`、`sp_linear_speed`、`sp_rotary_speed`、`sp_travel`、`sp_step`、`sp_scan_speed`、`chk_home_first`、`bar_progress`、`sp_deadzone`、`sp_spike`、`sp_alpha`、`cmb_sim_speed`

- [ ] **Step 1: 写失败测试**

```python
import pytest
from app.ui.panels.control_panel import ControlPanel


@pytest.fixture
def panel(qapp):
    return ControlPanel()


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
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd host_app && python -m pytest tests/test_control_panel.py -q`
Expected: FAIL，模块不存在。

- [ ] **Step 3: 实现面板**

- 结构：`QWidget` + `QVBoxLayout`，七张卡片：设备连接、电机控制、螺旋扫描、滤波器、模拟模式、数据导出、运行日志。
- 控件：`EditableComboBox`、`PushButton`、`PrimaryPushButton`、`DoubleSpinBox`、`ComboBox`、`CheckBox` 用 qfluentwidgets；扫描进度用 `QProgressBar`（保留 `format()` 文案，测试依赖）。
- 命令格式：`zero`/`home`/`stop` 保持旧字符串；`config`/`scan`/`speed`/`filter` 用 `CommandBuilder`；`move`/`rotate` 需要携带 `speed` 字段，按 `CommandBuilder._fmt` 的规则（整数不带小数、非整数保留 1 位）拼出与旧面板字段顺序一致的 JSON。
- 为测试与按钮共用，显式定义 `_on_zero()`、`_on_home()`、`_on_stop()`、`_on_move()`、`_on_rotate()`、`_on_scan()`、`_on_filter_apply()`、`_on_export()`、`_on_clear()`。
- `refresh_ports` 使用 `SerialComm.list_devices()`（返回 `list[str]`）。
- 运行日志卡：`QPlainTextEdit` 只读 + 200ms `QTimer` 轮询 `log_buffer.since(cursor)`，行为与 Code_2.1 相同。
- 删除深色样式；不加菜单栏。

- [ ] **Step 4: 运行测试确认通过**

Run: `cd host_app && python -m pytest tests/test_control_panel.py -q`
Expected: PASS（6 passed）。

---

### Task 4: 实时波形面板 WaveformPanel

**Files:**
- Create: `host_app/app/ui/panels/waveform_panel.py`
- Test: `host_app/tests/test_waveform_panel.py`

**Interfaces:**
- Consumes: 旧实现 `app/panels/waveform_panel.py`（缓冲、淘汰、静态视图逻辑）。
- Produces: `WaveformPanel(QWidget)`：
  - `append(b1: float, b2: float, b3: float, filter_on: bool, uptime_s: float) -> None`
  - `show_full(points: list[ScanPoint], time_axis: bool = False) -> None`
  - `enter_realtime() -> None`
  - `clear() -> None`
  - 保留常量 `BUFFER_HARD_CAP = 200000`、`X_WINDOW_SEC = 30.0`

- [ ] **Step 1: 写失败测试**

```python
from app.ui.panels.waveform_panel import WaveformPanel
from app.utils.protocol import ScanPoint


def test_realtime_append_and_clear(qapp):
    p = WaveformPanel()
    for i in range(60):
        p.append(1.0, 2.0, 3.0, True, float(i))
    assert len(p._buffers[1]) > 0
    p.clear()
    assert p._buffers[1] == []
    assert p._static_mode is False


def test_show_full_enters_static(qapp):
    p = WaveformPanel()
    pts = [ScanPoint(angle=0.0, b1=1.0, b2=2.0, b3=3.0, screw_mm=0.0)
           for _ in range(50)]
    p.show_full(pts)
    assert p._static_mode is True
    p.append(9, 9, 9, True, 0.0)
    assert len(p._buffers[1]) == 50
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd host_app && python -m pytest tests/test_waveform_panel.py -q`
Expected: FAIL。

- [ ] **Step 3: 移植面板**

复制旧 `app/panels/waveform_panel.py` 的实现，只改两处：通道开关用 `qfluentwidgets.CheckBox`；删除深色相关样式（本面板本来就没有）。保留 `_buffers`、`_times`、`_static_mode`、`_append_count`、`_last_redraw` 等内部字段名，测试依赖它们。

- [ ] **Step 4: 运行测试确认通过**

Run: `cd host_app && python -m pytest tests/test_waveform_panel.py -q`
Expected: PASS（2 passed）。

---

### Task 5: 极坐标面板 PolarPanel

**Files:**
- Create: `host_app/app/ui/panels/polar_panel.py`
- Test: `host_app/tests/test_polar_panel.py`

**Interfaces:**
- Consumes: 旧实现 `app/panels/polar_panel.py`（QPainter 画布、异常检测、丝杆分组、传感器偏移）。
- Produces: `PolarPanel(QWidget)`：
  - 类常量 `SENSOR_ANGLE_OFFSETS = {1: 0.0, 2: 240.0, 3: 120.0}`
  - `add_point(pt: ScanPoint) -> None`
  - `set_scan_data(points: list[ScanPoint]) -> None`
  - `set_defects(defects: list) -> None`
  - `set_sensor_offsets(offsets: dict) -> None`
  - `reset_sensor_offsets() -> None`
  - `clear() -> None`
  - 内部字段 `_scan_points`、`_anomalies`、`_sensor_offsets`、`_max_gs`、`_grouped_screw_keys` 保留原名

- [ ] **Step 1: 写失败测试**

```python
from app.ui.panels.polar_panel import PolarPanel
from app.utils.protocol import ScanPoint


def _ring(screw, spike=None):
    return [ScanPoint(angle=float(a), b1=(20.0 if a == spike else 5.0),
                      b2=5.0, b3=5.0, screw_mm=screw) for a in range(360)]


def test_anomaly_detection_finds_spike(qapp):
    p = PolarPanel()
    p.set_scan_data(_ring(10.0, 100))
    assert any(round(a) == 100 for a, *_ in p._anomalies[1])


def test_offsets_and_clear(qapp):
    p = PolarPanel()
    p.set_scan_data(_ring(10.0, 100))
    p.set_sensor_offsets({1: 0.0, 2: 180.0, 3: 90.0})
    assert p._sensor_offsets[2] == 180.0
    p.reset_sensor_offsets()
    assert p._sensor_offsets == PolarPanel.SENSOR_ANGLE_OFFSETS
    p.clear()
    assert p._scan_points == []
    assert p._max_gs == 10.0


def test_empty_data_does_not_crash(qapp):
    p = PolarPanel()
    p.set_scan_data([])
    p.clear()
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd host_app && python -m pytest tests/test_polar_panel.py -q`
Expected: FAIL。

- [ ] **Step 3: 移植面板**

复制旧 `app/panels/polar_panel.py`，改动：
- 控制栏用 `qfluentwidgets.CheckBox`、`ComboBox`、`DoubleSpinBox`。
- 删除 `DARK_*`、`LIGHT_*` 双主题与 `set_dark_theme`；画布固定使用浅色配色（白底、浅灰网格、深灰文字）。
- 保留 `_PolarCanvas.paintEvent` 的全部绘制逻辑、`_detect_anomalies`、`_make_wave`、`_find_best_offset`、`_update_screw_combo`、`_sig_combo_update`。
- 保留 `_lbl_info` 文案"共 N 个采样点"。

- [ ] **Step 4: 运行测试确认通过**

Run: `cd host_app && python -m pytest tests/test_polar_panel.py -q`
Expected: PASS（3 passed）。

---

### Task 6: 热力图面板 HeatmapPanel

**Files:**
- Create: `host_app/app/ui/panels/heatmap_panel.py`
- Test: `host_app/tests/test_heatmap_panel.py`

**Interfaces:**
- Consumes: 旧实现 `app/panels/heatmap_panel.py`。
- Produces: `HeatmapPanel(QWidget)`：
  - `update_heatmap(x: np.ndarray, y: np.ndarray, grid: np.ndarray) -> None`（x=丝杆位置、y=角度、grid 形状 `(len(y), len(x))`）
  - `clear() -> None`
  - 内部 `_img_item`、`_colorbar`、`_current_data` 保留原名

- [ ] **Step 1: 写失败测试**

```python
import numpy as np
from app.ui.panels.heatmap_panel import HeatmapPanel


def test_update_and_clear(qapp):
    p = HeatmapPanel()
    x = np.array([0.0, 1.0])
    y = np.array([0.0, 1.0, 2.0])
    grid = np.arange(6, dtype=float).reshape(3, 2)
    p.update_heatmap(x, y, grid)
    assert p._img_item.image is not None
    p.clear()
    assert p._img_item.image is None


def test_empty_grid_does_not_crash(qapp):
    p = HeatmapPanel()
    p.update_heatmap(np.array([]), np.array([]), np.array([[]]))
    p.clear()
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd host_app && python -m pytest tests/test_heatmap_panel.py -q`
Expected: FAIL。

- [ ] **Step 3: 移植面板**

复制旧 `app/panels/heatmap_panel.py`；删除面板自带的传感器下拉（传感器选择由数据分析页统一提供）；标题用 `SubtitleLabel`；鼠标悬停提示与色阶逻辑保留。

- [ ] **Step 4: 运行测试确认通过**

Run: `cd host_app && python -m pytest tests/test_heatmap_panel.py -q`
Expected: PASS（2 passed）。

---

### Task 7: 分析面板 AnalysisPanel

**Files:**
- Create: `host_app/app/ui/panels/analysis_panel.py`
- Test: `host_app/tests/test_analysis_panel.py`

**Interfaces:**
- Consumes: 旧实现 `app/panels/analysis_panel.py`；`app/core/config_manager.ConfigManager`。
- Produces: `AnalysisPanel(QWidget)`：
  - 构造参数 `config_manager: ConfigManager | None = None`
  - `set_sensor_index(idx: int) -> None`（1..3，内部存 0-based 并持久化）
  - `sensor_index -> int`（1..3）
  - `set_request_callback(cb: Callable[[int, float], None]) -> None`
  - `set_calibrate_callback(cb: Callable[[], dict]) -> None`
  - `update_stats(stats: dict) -> None`
  - `update_scan_data(points: list[ScanPoint]) -> None`
  - `add_point(pt: ScanPoint) -> None`
  - `update_defects(defects: list[DefectRecord]) -> None`
  - `set_calibration_result(result: dict) -> None`
  - `clear() -> None`
  - 内部 `_stat_labels`、`_section_pos`、`_defect_table`、`_defect_summary`、`_calib_label` 保留原名

- [ ] **Step 1: 写失败测试**

```python
from app.core.config_manager import ConfigManager
from app.ui.panels.analysis_panel import AnalysisPanel
from app.utils.protocol import DefectRecord, ScanPoint


def _panel(tmp_path):
    return AnalysisPanel(config_manager=ConfigManager(str(tmp_path / "panel.json")))


def test_stats_and_sections(qapp, tmp_path):
    p = _panel(tmp_path)
    p.update_stats({"count": 10, "min": -1.2345, "max": 2.0,
                    "mean": 0.5, "std": 0.1, "p2p": 3.2})
    assert p._stat_labels["点数"].text() == "10"
    assert p._stat_labels["最小值(Gs)"].text() == "-1.234"
    pts = [ScanPoint(angle=0.0, b1=1, b2=1, b3=1, screw_mm=0.0),
           ScanPoint(angle=0.0, b1=1, b2=1, b3=1, screw_mm=10.0)]
    p.update_scan_data(pts)
    assert p._section_pos.count() == 2


def test_defects_table(qapp, tmp_path):
    p = _panel(tmp_path)
    p.update_defects([DefectRecord(
        screw_mm=10, angle_deg=90, max_gs=5.5, confirming=3,
        confirming_sensors=[1, 2, 3], confidence="high", span_mm=2,
        span_deg=10, screw_start_mm=9, screw_end_mm=11,
        angle_start_deg=85, angle_end_deg=95, shape="patch", sub_points=4)])
    assert p._defect_table.rowCount() == 1
    assert p._defect_table.item(0, 7).text() == "HIGH"


def test_sensor_index_persisted(qapp, tmp_path):
    path = tmp_path / "panel.json"
    p = AnalysisPanel(config_manager=ConfigManager(str(path)))
    p.set_sensor_index(2)
    assert p.sensor_index == 2
    assert ConfigManager(str(path)).load_config().sensor_index == 1


def test_empty_data_does_not_crash(qapp, tmp_path):
    p = _panel(tmp_path)
    p.update_scan_data([])
    p.update_defects([])
    p.clear()
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd host_app && python -m pytest tests/test_analysis_panel.py -q`
Expected: FAIL。

- [ ] **Step 3: 移植面板**

- 复制旧 `app/panels/analysis_panel.py` 的统计、截面、缺陷表、标定逻辑。
- 删除面板内的传感器下拉；`set_sensor_index` 写 `ConfigManager` 的 `sensor_index`（0-based）并刷新统计与截面。
- 保留 `_save_config`，继续持久化 `saved_section_idx` 与 `section_dir_index`（与旧行为一致）。
- 三张卡片用 `create_card_section`：统计指标、截面曲线、缺陷检测；标定按钮放在统计卡底部。
- 保留 `_refresh_timer` 500ms 节流、`_update_section_plot` 的三传感器配色与固定 X 范围。
- 缺陷表置信度颜色：high=深绿、medium=深黄、low=红。

- [ ] **Step 4: 运行测试确认通过**

Run: `cd host_app && python -m pytest tests/test_analysis_panel.py -q`
Expected: PASS（4 passed）。

---

### Task 8: 智能体面板（外壳 / 配置 / 历史数据导入）

**Files:**
- Create: `host_app/app/ui/panels/ai_panel.py`
- Test: `host_app/tests/test_ai_panel_import.py`

**Interfaces:**
- Consumes: `app.core.ai_config`；`app.ai.OpenAICompatClient`；`app.utils.protocol.CsvImporter`；旧实现 `app/panels/ai_panel.py`。
- Produces: `AIPanel(QWidget)`：
  - 信号 `data_imported(object)`
  - `set_data_store(store) -> None`
  - `reload_config() -> None`：读取 `ai_config.load_config()`，完整配置时启用"开始分析"，否则禁用并提示
  - `load_history_data(data: dict, file_path: str = "") -> None`
  - `clear_result() -> None`
  - `clear() -> None`
  - 公开控件 `_btn_analyze`、`_btn_test`、`_btn_import`、`_btn_export`、`_lbl_status`、`_result_view`、`_edt_chat`、`_btn_send`

- [ ] **Step 1: 写失败测试**

```python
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
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd host_app && python -m pytest tests/test_ai_panel_import.py -q`
Expected: FAIL。

- [ ] **Step 3: 实现面板外壳**

- 两张卡片：`智能体分析`（操作区 + 状态行 + `IndeterminateProgressRing`）与 `分析报告`（`QTextBrowser` + 聊天栏）。
- 操作区：`导入历史数据`、`测试连接`、`开始分析`、`导出报告 (.docx)`。
- 配置来自 `ai_config`，本页不提供配置输入；`reload_config` 负责启用/禁用。
- `load_history_data` 复制旧实现：确保有 `DataStore`、`load_points`、`set_defects`、`clear_result`、`data_imported.emit(data)`、状态行文案。
- `_on_import_history` 用 `CsvImporter.parse`，异常时 `notify_error`。

- [ ] **Step 4: 运行测试确认通过**

Run: `cd host_app && python -m pytest tests/test_ai_panel_import.py -q`
Expected: PASS（3 passed）。

---

### Task 9: 智能体面板（分析 / 多轮对话 / docx 导出）

**Files:**
- Modify: `host_app/app/ui/panels/ai_panel.py`
- Test: `host_app/tests/test_ai_panel_results.py`

**Interfaces:**
- Consumes: 旧实现 `app/panels/ai_panel.py` 的 `_on_start_analysis`、`_on_analysis_done`、`_on_analysis_error`、`_on_send_chat`、`_on_chat_done`、`_on_chat_error`、`_markdown_to_html`、`_simple_md_to_html`、`_on_export`、`_cleanup_thread`；`app.ai.ai_worker.AIWorker/ChatWorker`；`app.ai.prompt_builder.PromptBuilder/CHAT_SYSTEM_PROMPT`；`app.utils.docx_exporter.DocxExporter`。
- Produces: 上述方法在 `AIPanel` 上可用；`_report_text`、`_ai_chapters_5_6`、`_chat_messages` 保留原名。

- [ ] **Step 1: 写失败测试**

```python
from app.ui.panels.ai_panel import AIPanel


def test_analysis_done_builds_full_report(qapp):
    p = AIPanel()
    p._on_analysis_done("## 五、数据记录\n\n内容")
    assert p._report_text.startswith("一、实验目的")
    assert "## 五、数据记录" in p._report_text
    assert p._btn_export.isEnabled()


def test_markdown_table_rendered():
    html = AIPanel._simple_md_to_html("| A | B |\n|---|---|\n| 1 | 2 |")
    assert "<table>" in html
    assert "<td>1</td>" in html


def test_chat_error_rolls_back_user_message(qapp):
    p = AIPanel()
    p._chat_messages = [{"role": "user", "content": "问题"}]
    p._on_chat_error("网络错误")
    assert p._chat_messages == []
    assert "网络错误" in p._result_view.toPlainText()
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd host_app && python -m pytest tests/test_ai_panel_results.py -q`
Expected: FAIL，方法不存在。

- [ ] **Step 3: 移植分析、对话与导出**

- 复制旧实现中分析线程启动、`AIWorker`/`ChatWorker` 连接、结果拼接（固定 1~4 章 + AI 5~6 章）、对话上下文初始化、聊天气泡、错误回滚、线程清理。
- `_on_export` 使用 `DocxExporter().export(self._ai_chapters_5_6, path)`；成功用 `notify_success`，失败用 `notify_error`。
- 网络/配置错误用 `notify_warning` / `notify_error`，不再弹阻塞 `QMessageBox`（确认类保留）。
- 结果渲染样式沿用旧 `_markdown_to_html` 的浅色主题。

- [ ] **Step 4: 运行测试确认通过**

Run: `cd host_app && python -m pytest tests/test_ai_panel_results.py -q`
Expected: PASS（3 passed）。

---

### Task 10: 四个页面容器

**Files:**
- Create: `host_app/app/ui/pages/__init__.py`
- Create: `host_app/app/ui/pages/measurement.py`
- Create: `host_app/app/ui/pages/data_analysis.py`
- Create: `host_app/app/ui/pages/agent.py`
- Create: `host_app/app/ui/pages/settings.py`
- Test: `host_app/tests/test_pages.py`

**Interfaces:**
- Consumes: Task 1 的 `StatusBar`、Task 3–9 的面板、`app.core.ai_config`、`app.ai.openai_compat_client.PROVIDER_PRESETS`、`app.models.data_store.DataStore`。
- Produces:
  - `MeasurementPage(QWidget)`：构造 `(status: StatusBar, parent=None)`；属性 `control: ControlPanel`、`polar: PolarPanel`、`waveform: WaveformPanel`；内部水平 splitter（左控制列滚动区 480px，右垂直 splitter 极坐标 60 / 波形 40）
  - `DataAnalysisPage(QWidget)`：构造 `(store: DataStore, parent=None)`；信号 `import_requested()`、`sensor_changed(int)`；属性 `heatmap: HeatmapPanel`、`analysis: AnalysisPanel`、`_sensor_combo: ComboBox`；方法 `refresh(defects: list | None = None) -> None`、`clear_views() -> None`、`set_calibration_result(result: dict) -> None`；属性 `sensor_index -> int`
  - `AgentPage(QWidget)`：属性 `ai_panel: AIPanel`
  - `SettingsPage(QWidget)`：信号 `config_saved()`；方法 `_load_config()`、`_on_save()`、`_on_reset()`

- [ ] **Step 1: 写失败测试**

```python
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
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd host_app && python -m pytest tests/test_pages.py -q`
Expected: FAIL。

- [ ] **Step 3: 实现页面**

- 测量页：`QScrollArea` 包 `ControlPanel`，宽度预留滚动条；右侧 `QSplitter(Vertical)`。
- 数据分析页：顶部工具栏（`ComboBox` 传感器、`PushButton` 导入 CSV、`BodyLabel` 信息）；主体水平 `QSplitter`；`_sensor_combo.currentIndexChanged` 连接 `_on_sensor_changed`，后者调用 `analysis.set_sensor_index(idx + 1)`、发 `sensor_changed(idx + 1)`、刷新热力图与统计；`refresh` 在无数据时调用 `clear_views()` 并返回，有数据时用 `store.get_heatmap_grid(sensor)` 取 `(grid, angles, screws, _, _)`，调用 `heatmap.update_heatmap(screws, angles, grid)`，再更新分析面板统计/截面/缺陷。
- 智能体页：`QVBoxLayout` 包 `AIPanel`。
- 设置页：`QScrollArea` + `CardWidget`「AI 助手」与「关于 CUPEC 2026」；服务商切换时更新 Base URL 与模型候选；保存写 `ai_config`，发 `config_saved`；恢复默认只回填不保存。

- [ ] **Step 4: 运行测试确认通过**

Run: `cd host_app && python -m pytest tests/test_pages.py -q`
Expected: PASS（5 passed）。

---

### Task 11: 主窗口与业务路由

**Files:**
- Create: `host_app/app/ui/main_window.py`
- Test: `host_app/tests/test_main_window.py`

**Interfaces:**
- Consumes: Task 10 的四个页面；`DataStore`、`DataParser`、`CommandBuilder`、`CsvImporter`、`SerialComm`、`SimulationPlayer`、`AnalysisWorker`、`notify_*`、`StatusBar`。
- Produces: `MainWindow(FluentWindow)`：
  - 类常量 `MIN_WINDOW_SIZE = QSize(1280, 720)`
  - 页面属性 `_measurement`、`_data_analysis`、`_agent`、`_settings`、`_status`
  - 业务属性 `_store`、`_parser`、`_serial`、`_active_comm`、`_scanning`、`_filter_on`、`_sim_player`、`_analysis_thread`、`_analysis_worker`
  - 方法 `_on_data(line)`、`_handle_scan_point(pt)`、`_scan_complete()`、`_on_import_csv(path)`、`_on_sim_scan(path)`、`_on_sim_stop()`、`_on_sim_speed(speed)`、`_on_history_data_imported(data, time_axis=False)`、`_write_export(path)`、`_on_export()`、`_on_clear()`、`_on_section_request(sensor_idx, screw_target)`、`_on_calibrate_sensors()`、`_start_async_defect_detection(sensor_offsets=None)`、`_start_async_calibration()`、`closeEvent(event)`

- [ ] **Step 1: 写失败测试**

```python
from pathlib import Path

import pytest

from app.ui.main_window import MainWindow

DEMO = Path(__file__).resolve().parents[1] / "scan_data_demo.csv"


@pytest.fixture
def window(qapp, monkeypatch):
    w = MainWindow()
    monkeypatch.setattr(w, "_start_async_defect_detection", lambda *a, **k: None)
    return w


def test_four_pages_exist(window):
    assert window._measurement is not None
    assert window._data_analysis is not None
    assert window._agent is not None
    assert window._settings is not None
    assert window.stackedWidget.count() == 4


def test_scan_point_and_done(window):
    window._on_data("10.0,0.523,0.340,0.055,20.0")
    assert window._store.scan_count == 1
    window._on_data("SCAN,DONE")
    assert window._scanning is False


def test_import_demo_csv_without_serial(window):
    window._on_import_csv(str(DEMO))
    assert window._store.scan_count > 0
    assert window._data_analysis.heatmap._img_item.image is not None


def test_import_empty_csv_keeps_state(window, tmp_path):
    empty = tmp_path / "empty.csv"
    empty.write_text("", encoding="utf-8")
    window._on_import_csv(str(empty))
    assert window._store.scan_count == 0


def test_write_export_has_three_sections(window, tmp_path):
    window._on_import_csv(str(DEMO))
    out = tmp_path / "out.csv"
    window._write_export(str(out))
    text = out.read_text(encoding="utf-8-sig")
    assert "# === CALIBRATION ===" in text
    assert "# === DEFECTS ===" in text
    assert "# === SCAN DATA ===" in text


def test_clear_resets_views(window):
    window._on_import_csv(str(DEMO))
    window._on_clear()
    assert window._store.scan_count == 0
    assert window._data_analysis.heatmap._img_item.image is None


def test_close_sends_stop(window):
    class FakeComm:
        is_connected = True
        def __init__(self):
            self.sent = []
        def send(self, cmd):
            self.sent.append(cmd)
        def disconnect(self):
            pass

    fake = FakeComm()
    window._active_comm = fake
    window._scanning = True
    window.close()
    assert '{"cmd":"stop"}' in fake.sent
    assert window._scanning is False
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd host_app && python -m pytest tests/test_main_window.py -q`
Expected: FAIL。

- [ ] **Step 3: 实现主窗口**

- `FluentWindow`：关闭 Mica 与 blur-behind；标题 `CUPEC 2026 — 三通道 TMR 磁场扫描控制台`；`resize(1600, 900)`；`setMinimumSize(MIN_WINDOW_SIZE)`；导航项：测量控制（`FIF.IOT`）、数据分析（`FIF.DOCUMENT`）、智能体（`FIF.ROBOT`）、设置（`FIF.SETTING`，底部）。
- 数据路由从旧 `app/main_window.py` 移植：`boot_ready`、`idle`、`scan`、`scan_done`、`status` 分支；`_handle_scan_point` 同步更新 store、极坐标、分析面板、波形；数据分析页用 1s `QTimer` 节流刷新；统计统一取 `_data_analysis.analysis.sensor_index`。
- 关闭窗口时把 `_scanning` 置 `False`，再执行旧收尾逻辑（发 stop、断串口、停回放、清理分析线程）。
- CSV 导入、模拟扫描/停止/倍速/结束、历史数据导入、异步缺陷检测/标定、导出三节 CSV、清除、关闭收尾，全部沿用旧实现语义；导出拆成 `_write_export(path)`（纯写文件，供测试）与 `_on_export()`（文件对话框 + 通知）。
- 扫描完成、CSV 导入、模拟结束这三条路径都调用 `_data_analysis.refresh(defects)` 做全量刷新。
- 设置页 `config_saved` → `_agent.ai_panel.reload_config()`。
- 数据分析页 `import_requested` → `_on_import_csv`；`sensor_changed` → 刷新热力图/统计/截面。
- 状态栏：消息 + 连接状态/实时值（`B1/B2/B3/滤波`）。

- [ ] **Step 4: 运行测试确认通过**

Run: `cd host_app && python -m pytest tests/test_main_window.py -q`
Expected: PASS（7 passed）。

- [ ] **Step 5: 全量测试检查点**

Run: `cd host_app && python -m pytest tests -q`
Expected: 全绿。

---

### Task 12: 入口、依赖、打包脚本、删除旧 UI、全量验证

**Files:**
- Modify: `host_app/main.py`
- Modify: `host_app/requirements.txt`
- Modify: `host_app/build_exe.py`
- Delete: `host_app/app/main_window.py`
- Delete: `host_app/app/panels/__init__.py`
- Delete: `host_app/app/panels/ai_panel.py`
- Delete: `host_app/app/panels/analysis_panel.py`
- Delete: `host_app/app/panels/control_panel.py`
- Delete: `host_app/app/panels/heatmap_panel.py`
- Delete: `host_app/app/panels/import_viewer.py`
- Delete: `host_app/app/panels/polar_panel.py`
- Delete: `host_app/app/panels/waveform_panel.py`

**Interfaces:**
- Consumes: `app.ui.main_window.MainWindow`、`app.ui.theme.apply_theme`、`app.utils.log_buffer.install`。
- Produces: 可运行的 `python main.py`；`requirements.txt` 含 `PyQt6-Fluent-Widgets>=1.7.0`；`build_exe.py` 含 qfluentwidgets 打包参数。

- [ ] **Step 1: 重写 `main.py`**

顺序：`install_log_buffer()`（在导入窗口模块前）→ `QApplication` → `apply_theme(app)` → `MainWindow` → 按屏幕可用区域居中 → `show()` → `app.exec()`。保留 `QT_LOGGING_RULES` 环境变量设置。

- [ ] **Step 2: 更新依赖与打包脚本**

- `requirements.txt` 追加 `PyQt6-Fluent-Widgets>=1.7.0`。
- `build_exe.py` 增加 `--hidden-import=qfluentwidgets`、`--collect-data=qfluentwidgets`。

- [ ] **Step 3: 删除旧 UI**

删除上面列出的 9 个文件；确认仓库内无 `from app.panels` 或 `from app.main_window` 残留（`Grep` 检查）。

- [ ] **Step 4: 全量测试**

Run: `cd host_app && python -m pytest tests -q`
Expected: 全部通过。

- [ ] **Step 5: offscreen 冒烟**

Run: `cd host_app && python -c "import os; os.environ['QT_QPA_PLATFORM']='offscreen'; from PyQt6.QtWidgets import QApplication; from app.ui.theme import apply_theme; from app.ui.main_window import MainWindow; app=QApplication([]); apply_theme(app); w=MainWindow(); assert w.stackedWidget.count()==4; print('smoke OK')"`
Expected: 输出 `smoke OK`，无异常。

- [ ] **Step 6: 手动走查（人工）**

Run: `cd host_app && python main.py`
检查：四页导航可见；导入 `scan_data_demo.csv` 后极坐标/波形/热力图/统计/缺陷表有数据；模拟扫描逐点回放与停止正常；AI 页在设置配置后可用；导出 CSV 三节完整；关闭窗口无报错。
