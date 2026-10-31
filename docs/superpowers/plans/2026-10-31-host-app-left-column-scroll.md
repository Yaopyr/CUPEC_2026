# 上位机左栏滚动 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 给“测量控制”页左栏加纵向滚动，避免高度不足时控件被压到互相重叠。

**Architecture:** 在 `MeasurementInterface` 中用 `QScrollArea` 包住现有 `ControlPanel`，滚动区作为水平分栏第一个控件；`ControlPanel` 本身不改。滚动区内容宽度随视口，横向不出条，纵向按需出条。

**Tech Stack:** PyQt6、PyQt6-Fluent-Widgets、pytest（offscreen 平台）。

**Spec:** `docs/superpowers/specs/2026-10-31-host-app-left-column-scroll-design.md`

## Global Constraints

- 保留 `control_panel.setMinimumWidth(480)`，内容宽度不得低于 480。
- 滚动区：`widgetResizable=True`、`NoFrame`、横向 `ScrollBarAlwaysOff`、纵向 `ScrollBarAsNeeded`。
- 滚动区最小宽度 = 480 + 纵向滚动条宽度，避免出条时右缘控件被横向裁掉。
- 不修改 `ControlPanel`、其它页面、主窗口尺寸与分栏比例。
- 不引入新依赖。
- 不创建 git 提交（用户未要求）。

## Review Focus

- 窗口高度不足（小屏 / 显示缩放 125%、150% / 手动拉小）时，纵向滚动条必须出现，卡片保持自身尺寸、控件不再互压。
- 内容高度小于视口时必须没有纵向滚动条，且内容撑满视口、不留空白。
- 窗口窄于 480 时横向滚动条保持关闭，内容被裁切而非挤压（用户已确认接受）。
- 纵向滚动条出现时，内容可用宽度仍不小于 480，右缘输入框不会被裁。
- Fluent 主题下滚动区背景不应出现灰色/异色底块。

---

### Task 1: 左栏滚动区

**Files:**
- Create: `host_app/tests/conftest.py`
- Create: `host_app/tests/test_measurement_left_scroll.py`
- Modify: `host_app/app/main_window.py`（`QScrollArea` 导入 + `MeasurementInterface.__init__`）

**Interfaces:**
- Consumes: `ControlPanel()`、`HeatmapPanel()`、`AnalysisPanel()`、`_StatusWidget()`、`MeasurementInterface(control_panel, heatmap_panel, analysis_panel, status, parent=None)`（均为现有签名，不变）。
- Produces: `MeasurementInterface` 内新增滚动区，`objectName = "controlColumnScroll"`；其 `widget()` 为传入的 `control_panel`。

- [ ] **Step 1: 写失败测试**

创建 `host_app/tests/conftest.py`：

```python
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest


@pytest.fixture(scope="session")
def qapp():
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app
```

创建 `host_app/tests/test_measurement_left_scroll.py`：

```python
def _build_interface():
    from app.main_window import MeasurementInterface, _StatusWidget
    from app.panels.analysis_panel import AnalysisPanel
    from app.panels.control_panel import ControlPanel
    from app.panels.heatmap_panel import HeatmapPanel

    cp = ControlPanel()
    iface = MeasurementInterface(cp, HeatmapPanel(), AnalysisPanel(), _StatusWidget())
    return iface, cp


def _find_scroll(iface):
    from PyQt6.QtWidgets import QScrollArea

    return iface.findChild(QScrollArea, "controlColumnScroll")


def test_left_column_is_scroll_wrapped(qapp):
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QScrollArea

    iface, cp = _build_interface()
    scroll = _find_scroll(iface)

    assert scroll is not None
    assert scroll.widget() is cp
    assert scroll.widgetResizable()
    assert scroll.frameShape() == QScrollArea.Shape.NoFrame
    assert scroll.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    assert scroll.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAsNeeded
    assert cp.minimumWidth() == 480
    assert scroll.minimumWidth() >= 480 + scroll.verticalScrollBar().sizeHint().width()


def test_scrollbar_appears_when_height_is_tight(qapp):
    iface, cp = _build_interface()
    scroll = _find_scroll(iface)
    scroll.setFixedHeight(250)
    iface.resize(900, 500)
    iface.show()
    qapp.processEvents()
    assert scroll.verticalScrollBar().maximum() > 0
    iface.close()


def test_no_scrollbar_when_content_fits(qapp):
    iface, cp = _build_interface()
    scroll = _find_scroll(iface)
    scroll.setFixedHeight(cp.sizeHint().height() + 50)
    iface.show()
    qapp.processEvents()
    assert scroll.verticalScrollBar().maximum() == 0
    iface.close()
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/test_measurement_left_scroll.py -q`（cwd: `host_app`）
Expected: FAIL，`assert scroll is not None` 失败（找不到滚动区）。

- [ ] **Step 3: 实现滚动区**

在 `host_app/app/main_window.py` 的 `PyQt6.QtWidgets` 导入列表中加入 `QScrollArea`：

```python
from PyQt6.QtWidgets import (
    QSplitter, QMessageBox, QLabel, QFileDialog,
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QScrollArea,
)
```

在 `MeasurementInterface.__init__` 中，把 `control_panel.setMinimumWidth(480)` 之后、加入分栏之前改为：

```python
        # 左栏内容高度可能超过窗口（小屏、显示缩放、手动拉小）：放进滚动区，
        # 宽度随分栏，高度不足时纵向滚动，避免卡片被压到控件互压。
        control_scroll = QScrollArea()
        control_scroll.setObjectName("controlColumnScroll")
        control_scroll.setWidgetResizable(True)
        control_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        control_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        control_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        # 预留纵向滚动条宽度：出条时内容可用宽度仍 ≥480，右缘输入框不被裁。
        control_scroll.setMinimumWidth(
            480 + control_scroll.verticalScrollBar().sizeHint().width())
        control_scroll.setWidget(control_panel)
```

并把 `splitter.addWidget(control_panel)` 改为 `splitter.addWidget(control_scroll)`；`splitter.setStretchFactor(0, 36)` 不变。

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest tests/test_measurement_left_scroll.py -q`（cwd: `host_app`）
Expected: 3 passed。

- [ ] **Step 5: 启动冒烟验证**

Run: `python -c "import os; os.environ['QT_QPA_PLATFORM']='offscreen'; from PyQt6.QtWidgets import QApplication; app=QApplication([]); from app.main_window import MainWindow; w=MainWindow(); w.resize(1366,768); w.show(); app.processEvents(); print('window', w.size().width(), w.size().height()); print('minimum', w.minimumSizeHint().width(), w.minimumSizeHint().height()); w.close()"`（cwd: `host_app`）
Expected: 正常退出（exit 0），打印窗口与最小尺寸，无异常/无窗口闪退。

- [ ] **Step 6: 人工视觉检查（由用户执行）**

在 100%、125%、150% 显示缩放下分别启动 `python main.py`，检查“测量控制”页：高度不足时出现纵向滚动条、卡片内控件不互压；滚动区背景与页面一致；内容不足时无滚动条。发现问题回到 Step 3 调整。
