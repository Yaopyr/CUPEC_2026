# 测量控制与数据分析批量调整 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 按已批准设计调整测量控制页默认参数与 Y 轴范围、新增串口信息与运行日志、扫描中禁用基线校正、删除数据分析页缺陷标记、3D 默认高度场。

**Architecture:** 四个任务按"参数/协议 → 通信与日志 → 页面互锁与删除 → 3D 默认"切分；每任务自带测试与文档更新，互不阻塞。

**Tech Stack:** PyQt6、qfluentwidgets、pyqtgraph、pyserial、pytest（offscreen）、ESP32 固件（仅改常量）。

**Spec:** `docs/superpowers/specs/2026-11-09-measurement-control-updates-design.md`

## Global Constraints

- 默认参数：归零速度 20 mm/s、提离 0 mm、X 分辨率 0.1 mm、默认线扫描；Y 分辨率仍 1.0、速度仍 10 mm/s。
- Y 轴固定 0~130 mm；扫描起始Y 默认 0、Y终点 默认 130；沿 Y 扫时扫描起始Y 必须严格小于 Y终点，沿 X 扫时允许相等（单行）。
- 平台配置不再提供 Y 下限/上限输入，但协议仍下发 `ymin=0, ymax=130`。
- 串口显示 `设备名 — 描述`，连接时只使用设备名。
- 运行日志从程序启动开始记录、只读、可选中复制、无复制按钮、不清空、上限 20000 行。
- 扫描进行中基线校正的复选框/阶数/鲁棒三个控件必须禁用；扫描结束恢复。
- 删除数据分析页缺陷标记及其全部附属代码，但保留 `grid_utils.connected_components`。
- 融合 3D 默认显示模式为高度场。
- 不引入新依赖；不改固件的扫描/采样算法；不新增参数持久化。

## Review Focus

- **串口手输不在列表里的端口**：连接仍使用手输文本，不能被空 itemData 吞掉（Task 2 测试）。
- **日志控件创建前产生的日志**（启动横幅、主题应用）：构造后应能补显（Task 2 测试）。
- **扫描中禁用基线**：禁用期间原勾选值保持不变，扫描结束恢复可用（Task 3 测试）。
- **删除缺陷标记后的页面构造**：页面仍可实例化、无残留控件引用、模块不再导入 `defect_detector`（Task 3 测试）。
- **Y 起点 ≥ Y终点 或超出 130**：控件钳位 + 提示，不下发（Task 1 测试）。

---

### Task 1: 默认参数、扫描起始Y、Y 范围 0~130

**Files:**
- Modify: `host_app/app/panels/control_panel.py`（`_create_motor_group`、`_create_scan_group`、`_create_config_group`、`_on_apply_config`、`_on_start_scan`）
- Modify: `host_app/app/utils/protocol.py`（`ScanConfig`、`PlatformConfig`、自检）
- Modify: `host_app/app/main_window.py`（平台配置提示、归零超时估算）
- Modify: `src/config.h`（`MOTOR_HOME_SPEED_MMPS`、`SCAN_PLATFORM_Y_MAX_MM`）
- Test: `host_app/tests/test_control_panel_defaults.py`（新建）
- Modify: `docs/上位机使用指南.md`、`README.md`、`docs/workflow-logic.md`、`docs/config参数详解.md`

**Interfaces:**
- Produces: `ScanConfig(cmd="scan_line", z_mm=0.0, res_x_mm=0.1, y1_mm=130.0)`；`PlatformConfig(y_min_mm=0.0, y_max_mm=130.0)`；控件键 `"y0"` 标签为 `扫描起始Y(mm)`。

- [ ] **Step 1: 写失败测试**

新建 `host_app/tests/test_control_panel_defaults.py`：

```python
def test_scan_defaults(qapp):
    cp = ControlPanel()
    assert cp._home_speed.value() == 20.0
    assert cp._scan_spins["z"].value() == 0.0
    assert cp._scan_spins["resx"].value() == 0.1
    assert cp._line_radio.isChecked() and not cp._point_radio.isChecked()
    assert cp._scan_spins["y0"].value() == 0.0
    assert cp._scan_spins["y1"].value() == 130.0
    assert cp._scan_spins["y0"].maximum() == 130.0
    assert cp._scan_spins["y1"].maximum() == 130.0
    assert any("扫描起始Y" in lb.text() for lb in cp.findChildren(QLabel))

def test_config_group_has_no_y_limits(qapp):
    cp = ControlPanel()
    assert set(cp._config_spins) == {"x", "z"}

def test_y_start_must_be_less_than_end(qapp):
    cp = ControlPanel()
    emitted = []
    cp.scan_start.connect(lambda cfg: emitted.append(cfg))
    cp._scan_spins["y0"].setValue(130.0)
    cp._scan_spins["y1"].setValue(0.0)
    cp._on_start_scan()
    assert emitted == []

def test_protocol_defaults():
    from app.utils.protocol import ScanConfig, PlatformConfig
    c = ScanConfig()
    assert c.cmd == "scan_line" and c.z_mm == 0.0
    assert c.res_x_mm == 0.1 and c.y1_mm == 130.0
    p = PlatformConfig()
    assert (p.y_min_mm, p.y_max_mm) == (0.0, 130.0)
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest host_app/tests/test_control_panel_defaults.py -q`
Expected: FAIL（默认值 10/1.0/1.0、点扫描、y1=149、存在 ymin/ymax）

- [ ] **Step 3: 实现**

- `control_panel.py`：`_home_speed.setValue(20)`；`_line_radio.setChecked(True)`（点扫描不勾选）；`resx` 默认 `0.1`；`z` 默认 `0.0`；`y0` 标签改 `扫描起始Y(mm)`、范围 `0~130`；`y1` 默认 `130.0`、范围 `0~130`，tooltip 改为"0 是归零堵点，130 是正止点"；`_create_config_group` 的 specs 只保留 `x`、`z`；`_on_apply_config` 不再读取/校验 ymin/ymax，固定 `PlatformConfig(..., y_min_mm=0.0, y_max_mm=130.0, ...)`。
- `protocol.py`：`ScanConfig` 默认值同步；`PlatformConfig` 默认 `0/130`；文件末尾自检断言同步。
- `main_window.py`：`_on_apply_config` 的状态提示改为 `Y=0~130`；归零超时估算继续用 `abs(y_max_mm - y_min_mm)`（此时为 130）。
- `src/config.h`：`MOTOR_HOME_SPEED_MMPS` 改 `20.0f`；`SCAN_PLATFORM_Y_MAX_MM` 改 `130.0f`。

- [ ] **Step 4: 运行确认通过**

Run: `python -m pytest host_app/tests/test_control_panel_defaults.py -q`
Expected: PASS

- [ ] **Step 5: 更新文档**

README、使用指南、workflow-logic、config参数详解中：归零速度 10→20、提离 1→0、X 分辨率 1→0.1、默认点扫描→线扫描、Y 上限 150→130、Y 终点 149→130、删除 Y 下限/上限配置说明。

- [ ] **Step 6: 全量测试并提交**

Run: `python -m pytest host_app/tests -q`
Expected: 全绿

```bash
git add host_app/app/panels/control_panel.py host_app/app/utils/protocol.py host_app/app/main_window.py src/config.h host_app/tests/test_control_panel_defaults.py README.md "docs/上位机使用指南.md" docs/workflow-logic.md "docs/config参数详解.md"
git commit -m "feat: update scan defaults, Y range to 130mm and scan start Y"
```

---

### Task 2: 串口信息与运行日志

**Files:**
- Modify: `host_app/app/communication/serial_comm.py`（`list_devices`、新增 `format_port_label`）
- Modify: `host_app/app/main_window.py`（`_on_refresh_devices`）
- Modify: `host_app/app/panels/control_panel.py`（`update_serial_ports`、`_on_connect`、左栏新增日志卡）
- Create: `host_app/app/utils/log_buffer.py`
- Modify: `host_app/main.py`（安装日志 handler）
- Test: `host_app/tests/test_serial_port_labels.py`、`host_app/tests/test_log_buffer.py`（新建）
- Modify: `docs/上位机使用指南.md`

**Interfaces:**
- Produces:
  ```python
  # serial_comm.py
  def format_port_label(device: str, description: str | None) -> str  # "COM3 — USB-SERIAL CH340"
  @staticmethod
  def list_devices() -> list[tuple[str, str]]   # [(device, label)]

  # log_buffer.py
  class LogBuffer:
      def __init__(self, capacity: int = 20000)
      def append(self, text: str) -> None
      def snapshot(self) -> list[str]
      def since(self, cursor: int) -> tuple[list[str], int]
      @property
      def total(self) -> int
  class LogBufferHandler(logging.Handler): ...
  log_buffer: LogBuffer          # 模块级单例
  def install(level: int = logging.INFO) -> LogBuffer
  ```
- `ControlPanel.update_serial_ports(ports: list[tuple[str, str]])`；`ControlPanel._current_serial_port() -> str`（取 itemData，回退文本）；日志控件属性 `_log_view: QPlainTextEdit`。

- [ ] **Step 1: 写失败测试**

`tests/test_serial_port_labels.py`：

```python
from app.communication.serial_comm import format_port_label
from app.panels.control_panel import ControlPanel

def test_label_with_description():
    assert format_port_label("COM3", "USB-SERIAL CH340") == "COM3 — USB-SERIAL CH340"

def test_label_without_description():
    assert format_port_label("COM9", None) == "COM9"
    assert format_port_label("COM9", "n/a") == "COM9"

def test_manual_port_text_is_used(qapp):
    cp = ControlPanel()
    cp.update_serial_ports([("COM3", "COM3 — USB-SERIAL CH340")])
    cp._serial_port_combo.setCurrentText("COM9")
    assert cp._current_serial_port() == "COM9"

def test_selected_port_uses_device_name(qapp):
    cp = ControlPanel()
    cp.update_serial_ports([("COM3", "COM3 — USB-SERIAL CH340")])
    cp._serial_port_combo.setCurrentIndex(0)
    assert cp._current_serial_port() == "COM3"
```

`tests/test_log_buffer.py`：

```python
import logging
from app.utils.log_buffer import LogBuffer, LogBufferHandler

def test_snapshot_and_since():
    buf = LogBuffer(capacity=10)
    buf.append("a"); buf.append("b")
    assert buf.snapshot() == ["a", "b"]
    items, cursor = buf.since(1)
    assert items == ["b"] and cursor == 2
    assert buf.since(cursor) == ([], 2)

def test_capacity_drops_oldest():
    buf = LogBuffer(capacity=3)
    for i in range(5):
        buf.append(str(i))
    assert buf.snapshot() == ["2", "3", "4"]
    items, _ = buf.since(0)      # 游标已被丢弃，返回当前全部
    assert items == ["2", "3", "4"]

def test_handler_writes_buffer():
    buf = LogBuffer()
    handler = LogBufferHandler(buf)
    logging.getLogger("t").addHandler(handler)
    logging.getLogger("t").setLevel(logging.INFO)
    logging.getLogger("t").info("hello")
    assert any("hello" in line for line in buf.snapshot())

def test_control_panel_shows_pre_existing_log(qapp):
    from app.utils import log_buffer as lb
    lb.log_buffer.append("startup line")
    cp = ControlPanel()
    assert "startup line" in cp._log_view.toPlainText()
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest host_app/tests/test_serial_port_labels.py host_app/tests/test_log_buffer.py -q`
Expected: FAIL（函数/模块不存在）

- [ ] **Step 3: 实现**

- `serial_comm.format_port_label`：`description` 为空或 `"n/a"` 时返回 device，否则 `f"{device} — {description}"`；`list_devices` 返回 `[(p.device, format_port_label(p.device, p.description)) for p in sorted(ports)]`。
- `main_window._on_refresh_devices`：把二元组列表传给 `update_serial_ports`。
- `control_panel.update_serial_ports`：`addItem(label, userData=device)`，按 `currentData()` 恢复选中；`_on_connect` 用 `currentData() or currentText().strip()`。
- `log_buffer.py`：`deque(maxlen=capacity)` + `_total` 计数；`since(cursor)` 处理游标早于被丢弃区间的情况（返回全部并给出新游标）。
- `main.py`：在第一次 `logger.info` 之前 `install()`，保证启动横幅也进缓冲。
- `control_panel`：在“数据导出”卡之后加“运行日志”卡，`QPlainTextEdit`（`setReadOnly(True)`、`setMaximumBlockCount(20000)`、等宽字体），`QTimer(200ms)` 轮询 `log_buffer.since(cursor)` 追加；构造时先灌 `snapshot()`。

- [ ] **Step 4: 运行确认通过**

Run: `python -m pytest host_app/tests/test_serial_port_labels.py host_app/tests/test_log_buffer.py -q`
Expected: PASS

- [ ] **Step 5: 文档**

使用指南补：串口列表显示设备名与描述、连接仍按设备名；左栏底部运行日志的用途与复制方式。

- [ ] **Step 6: 全量测试并提交**

```bash
git add host_app/app/communication/serial_comm.py host_app/app/main_window.py host_app/app/panels/control_panel.py host_app/app/utils/log_buffer.py host_app/main.py host_app/tests/test_serial_port_labels.py host_app/tests/test_log_buffer.py "docs/上位机使用指南.md"
git commit -m "feat: show serial port descriptions and add run log panel"
```

---

### Task 3: 扫描中禁用基线校正 + 删除缺陷标记

**Files:**
- Modify: `host_app/app/panels/heatmap_panel.py`（新增 `set_baseline_enabled`）
- Modify: `host_app/app/main_window.py`（统一 `_set_scanning`）
- Modify: `host_app/app/panels/data_analysis.py`（删除缺陷标记）
- Delete: `host_app/app/models/defect_detector.py`
- Test: `host_app/tests/test_heatmap_baseline_disable.py`、`host_app/tests/test_data_analysis_no_defects.py`（新建）
- Modify: `docs/上位机使用指南.md`、`README.md`、`docs/项目工作流程.md`

**Interfaces:**
- Produces: `HeatmapPanel.set_baseline_enabled(enabled: bool) -> None`（同时控制 `_baseline_cb`、`_order_combo`、`_robust_cb`）。
- Consumes: Task 1/2 无依赖。

- [ ] **Step 1: 写失败测试**

`tests/test_heatmap_baseline_disable.py`：

```python
def test_baseline_widgets_disabled_while_scanning(qapp):
    panel = HeatmapPanel()
    panel._baseline_cb.setChecked(True)
    panel.set_baseline_enabled(False)
    assert not panel._baseline_cb.isEnabled()
    assert not panel._order_combo.isEnabled()
    assert not panel._robust_cb.isEnabled()
    assert panel._baseline_cb.isChecked()      # 值保持不变
    panel.set_baseline_enabled(True)
    assert panel._baseline_cb.isEnabled()
```

`tests/test_data_analysis_no_defects.py`：

```python
def test_defect_marking_removed(qapp):
    from app.panels.data_analysis import DataAnalysisInterface
    from app.models.data_store import DataStore
    page = DataAnalysisInterface(DataStore())
    for name in ("_hm_defects_cb", "_hm2_defects_cb", "_hm_boundary_cb",
                 "_defects_label", "_annotate_defects", "_set_pane_defects"):
        assert not hasattr(page, name), name

def test_defect_detector_module_removed():
    import importlib
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("app.models.defect_detector")
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest host_app/tests/test_heatmap_baseline_disable.py host_app/tests/test_data_analysis_no_defects.py -q`
Expected: FAIL

- [ ] **Step 3: 实现**

- `heatmap_panel.set_baseline_enabled(enabled)`：三个控件 `setEnabled(enabled)`。
- `main_window`：新增 `_set_scanning(self, scanning: bool)`，内部调用 `self._control_panel.set_scanning(scanning)` 与 `self._heatmap_panel.set_baseline_enabled(not scanning)`；把现有 5 处 `set_scanning(...)` 调用替换为 `_set_scanning(...)`。
- `data_analysis.py`：删除缺陷标注两个复选框、边界下拉与 `_on_boundary_changed`、`_annotate_defects`、`_set_pane_defects`、`_format_defects`、缺陷列表卡与 `_defects_label`、`_defects_b/_defects_bx` 状态、`_render_2d_heatmap` 内检测分支、`detect_defects` 导入；清理因删除而不再使用的导入（`QGraphicsPathItem` 等按实际使用判断）。
- 删除 `app/models/defect_detector.py`。

- [ ] **Step 4: 运行确认通过**

Run: `python -m pytest host_app/tests -q`
Expected: 全绿

- [ ] **Step 5: 文档**

删除使用指南/README/项目工作流程中“缺陷标注、缺陷列表、边界阈值”相关段落；补一句“扫描过程中基线校正控件禁用”。

- [ ] **Step 6: 提交**

```bash
git add host_app/app/panels/heatmap_panel.py host_app/app/main_window.py host_app/app/panels/data_analysis.py host_app/app/models/defect_detector.py host_app/tests/test_heatmap_baseline_disable.py host_app/tests/test_data_analysis_no_defects.py "docs/上位机使用指南.md" README.md "docs/项目工作流程.md"
git commit -m "feat: lock baseline controls during scan and remove defect marking"
```

---

### Task 4: 3D 默认高度场

**Files:**
- Modify: `host_app/app/panels/fusion_3d.py`（`_mode`、`_mode_combo`）
- Modify: `host_app/app/models/fusion_scene3d.py`（`Scene3DOptions.mode` 默认）
- Test: `host_app/tests/test_fusion_scene3d.py`、`host_app/tests/test_fusion_3d_panel.py`
- Modify: `docs/上位机使用指南.md`

**Interfaces:**
- Consumes: 无。
- Produces: 默认 `MODE_HEIGHTFIELD`。

- [ ] **Step 1: 改测试（先失败）**

- `test_fusion_scene3d.py` 把 `assert opts.mode == MODE_PITS` 改为 `== MODE_HEIGHTFIELD`。
- `test_fusion_3d_panel.py` 增加：新建视图后 `view._mode == MODE_HEIGHTFIELD` 且 `view._mode_combo.currentIndex() == 1`。

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest host_app/tests/test_fusion_scene3d.py host_app/tests/test_fusion_3d_panel.py -q`
Expected: FAIL

- [ ] **Step 3: 实现**

`fusion_scene3d.Scene3DOptions.mode` 默认改 `MODE_HEIGHTFIELD`；`fusion_3d.Fusion3DView.__init__` 的 `self._mode = MODE_HEIGHTFIELD`；`_setup_ui` 中 `_mode_combo.setCurrentIndex(1)`（放在 `addItems` 之后）。

- [ ] **Step 4: 运行确认通过**

Run: `python -m pytest host_app/tests -q`
Expected: 全绿

- [ ] **Step 5: 文档**

使用指南 8.5 的“两种显示模式”把默认改为高度场，并说明凹坑视图仍需手动切换。

- [ ] **Step 6: 提交**

```bash
git add host_app/app/panels/fusion_3d.py host_app/app/models/fusion_scene3d.py host_app/tests/test_fusion_scene3d.py host_app/tests/test_fusion_3d_panel.py "docs/上位机使用指南.md"
git commit -m "feat: default fusion 3D view to heightfield"
```
