# 测量控制与数据分析批量调整设计

日期：2026-11-09
状态：待批准
范围：上位机测量控制页、数据分析页、融合 3D 默认模式，以及 Y 轴范围相关的固件常量。

## 1. 意图

按实际使用习惯调整测量控制页的默认参数与扫描流程，去掉不再需要的平台 Y 上下限配置（硬件已有物理限位），补上串口信息、运行日志与扫描中的互锁，并删除数据分析页里已不再使用的缺陷标记功能；融合页 3D 默认改为高度场。

## 2. 已确认的决定

| # | 决定 |
|---|---|
| 1 | 默认参数：归零速度 20 mm/s、提离 0 mm、X 分辨率 0.1 mm、扫描类型默认线扫描；Y 分辨率仍 1.0、速度仍 10 mm/s |
| 2 | 新增“扫描起始Y”，**顶替现有 Y起点**：归零后 Y 先移动到该位置再扫，范围 0~130，默认 0 |
| 3 | Y 终点默认 130（硬件已有物理冗余，不留软件余量） |
| 4 | 平台配置删除 Y下限/Y上限两个输入；Y 固定 0~130 |
| 5 | 串口下拉显示 `设备名 — 描述`，连接时仍用设备名 |
| 6 | 左栏底部新增“运行日志”，从程序启动开始记录，只读、可选中复制、无复制按钮、不清空 |
| 7 | 扫描进行中禁用基线校正（复选框/阶数/鲁棒） |
| 8 | 删除数据分析页缺陷标记功能及其全部附属代码 |
| 9 | 融合后 3D 默认显示模式改为高度场 |

## 3. 非目标

- 不新增参数持久化（全仓目前没有 QSettings，本次仍只改启动初值）。
- 不改固件的扫描/采样算法，只改 Y 范围常量。
- 不删除 `grid_utils.connected_components`（融合页仍在用）。
- 不改数据分析页的其它功能（基线校正、散点、2D/3D 热力图、统计）。

## 4. 方案

### 4.1 运行日志采集（三种做法）

- **A（选中）内存环形缓冲 + 定时轮询**：logger 挂一个 Handler 写入 `deque(maxlen=20000)`，左栏文本框每 200ms 读增量。线程安全、无信号跨线程问题、widget 创建前的日志也能补显。
- B Qt 信号中继：实时性好，但要在 QApplication 之后创建对象，且串口线程发信号需要额外排队，复杂度高。
- C 直接给 logger 挂 widget handler：串口线程会直接操作控件，Qt 不允许。

### 4.2 串口显示

- **A（选中）itemData 存设备名**：`addItem("COM3 — USB-SERIAL CH340", userData="COM3")`；连接时优先 `currentData()`，为空（用户手输）则用文本。
- B 解析文本前缀：脆弱，描述里出现“—”就会错。
- C 改为不可编辑下拉 + 额外输入框：多一个控件，没必要。

### 4.3 Y 范围

- **A（选中）协议继续下发固定 `ymin=0, ymax=130`**：固件只改常量，钳位/软限位/归零行程逻辑不动，风险最小。
- B 删除协议字段、固件改用默认值：省两个字段，但固件解析要改，且旧版本上位机连新固件时行为不一致。

## 5. 逐项设计

### 5.1 默认参数

- `panels/control_panel.py`：`_home_speed` 默认 10→20；`z` 默认 1.0→0.0；`resx` 默认 1.0→0.1；`_line_radio.setChecked(True)`（点扫描取消默认）。
- `utils/protocol.py` 的 `ScanConfig` 镜像默认值同步：`cmd="scan_line"`、`z_mm=0.0`、`res_x_mm=0.1`、`y1_mm=130.0`；文件末尾自检断言同步。
- 固件 `config.h` 的 `MOTOR_HOME_SPEED_MMPS` 10→20（上位机不显式下发速度时的兜底）；`SCAN_DEFAULT_RESOLUTION_MM` 保持 1.0（上位机总是显式下发）。
- 已知后果：X 0.1mm × 150mm × 130 行 ≈ 19.7 万点，接近 20 万上限；线扫描约 67 分钟（含回程，按 10mm/s 往返估算）。

### 5.2 扫描起始 Y

- `control_panel.py`：`Y起点(mm)` 改名 `扫描起始Y(mm)`，范围 0~130、默认 0；`Y终点(mm)` 范围 0~130、默认 130。
- 固件已有“先到扫描原点再开扫”的流程（`scanner.cpp` 的 `_startScanCommon`），本项只是命名、默认值与范围调整，**不改协议**。
- 校验：沿 Y 扫必须严格小于；沿 X 扫允许相等（单行）。超出 0~130 由控件钳位，非法参数提示并不下发。

### 5.3 Y 范围 0~130

- `control_panel.py`：平台配置去掉 `ymin/ymax` 两个 spin 与“下限必须小于上限”的校验；应用配置时固定下发 0/130。
- `main_window.py`：归零等待超时用固定 130 估算；状态栏提示改为 `Y=0~130`。
- `models/data_store.py` 与 `utils/protocol.py`：`PlatformConfig` 字段保留，默认 0/130。
- 固件 `src/config.h`：`SCAN_PLATFORM_Y_MIN_MM 0.0f`、`SCAN_PLATFORM_Y_MAX_MM 130.0f`（原 150）。需要重新编译烧录。
- 文档：README、使用指南、workflow-logic、config参数详解里所有 150/149 的 Y 值改为 130。

### 5.4 串口信息

- `communication/serial_comm.py`：`list_devices()` 返回 `list[tuple[str, str]]`（设备名, 显示文本）；显示文本 = `f"{device} — {description}"`，无描述时只用设备名。
- `main_window.py` 的刷新信号与 `control_panel.update_serial_ports()` 改为接收二元组；`EditableComboBox` 用 `addItem(label, userData=device)`。
- 连接时取 `currentData() or currentText().strip()`。

### 5.5 运行日志

- 新增 `app/utils/log_buffer.py`：`LogBuffer`（deque 20000）、`LogBufferHandler(logging.Handler)`、模块级单例与 `snapshot()/since(index)`。
- `main.py`：logger 初始化后安装该 handler，级别 INFO。
- `control_panel.py`：在“数据导出”卡之后加“运行日志”卡；`QPlainTextEdit` 只读、等宽字体、`setMaximumBlockCount(20000)`；`QTimer` 200ms 轮询增量；构造时先灌入已有日志。
- 复制：只读文本框天然支持选中与 Ctrl+C，不加按钮、不加清空。

### 5.6 扫描中禁用基线校正

- `panels/heatmap_panel.py`：新增 `set_baseline_enabled(bool)`，同时禁用 `_baseline_cb`、`_order_combo`、`_robust_cb`。
- `main_window.py`：在调用 `control_panel.set_scanning(...)` 的同一处调用它（扫描开始禁用、结束/终止恢复）；扫描中若原本开着基线，保持数值不变，只禁用控件。

### 5.7 删除缺陷标记

- `panels/data_analysis.py`：删除 `_hm_defects_cb`、`_hm2_defects_cb`、`_hm_boundary_cb`、`_on_boundary_changed`、`_annotate_defects`、`_set_pane_defects`、`_format_defects`、`_defects_label` 与“缺陷列表”卡、`_defects_b/_defects_bx` 状态，以及 `_render_2d_heatmap` 里的检测分支。
- 删除 `app/models/defect_detector.py`。
- 保留 `utils/grid_utils.py` 的 `connected_components`（融合页使用）。
- 文档删除“缺陷标注/缺陷列表”相关段落。

### 5.8 3D 默认高度场

- `panels/fusion_3d.py`：`self._mode = MODE_HEIGHTFIELD`，`_mode_combo.setCurrentIndex(1)`。
- `models/fusion_scene3d.py`：`Scene3DOptions.mode` 默认改 `MODE_HEIGHTFIELD`。
- 同步更新两处依赖默认值的测试与使用指南。

## 6. 测试

| 文件 | 覆盖 |
|---|---|
| `tests/test_control_panel_defaults.py`（新） | 归零速度 20、提离 0、X 分辨率 0.1、线扫描默认；扫描起始Y/Y终点 0/130；无 ymin/ymax 控件 |
| `tests/test_serial_port_labels.py`（新） | 标签格式、itemData 取设备名、手输回退 |
| `tests/test_log_buffer.py`（新） | handler 写入、环形上限、增量读取、启动前日志可补显 |
| `tests/test_heatmap_baseline_disable.py`（新） | `set_baseline_enabled(False)` 三个控件全禁用，恢复后可用 |
| `tests/test_data_analysis_no_defects.py`（新） | 页面无缺陷控件/缺陷列表；模块不引用 `defect_detector` |
| `tests/test_fusion_scene3d.py` / `test_fusion_3d_panel.py`（改） | 默认模式为高度场 |
| `utils/protocol.py` 自检（改） | 新默认值与 0/130 |

## 7. 风险

| 风险 | 处理 |
|---|---|
| 固件常量改了但没烧录，Y 仍按 150 限位 | 交付说明里写明需重新编译烧录；上位机侧范围已按 130 校验 |
| 19.7 万点接近上限，再改小分辨率会被拒 | 保留现有 `MAX_SCAN_POINTS` 预检提示 |
| 日志框长期运行吃内存 | 20000 行上限 |
| 删除缺陷标记后用户仍想用 | 保留 `defect_detector.py` 的 git 历史，可从提交恢复 |
| 串口描述含中文/特殊字符 | 只用于显示，连接始终用 itemData 的设备名 |

## 8. 文档

`README.md`、`docs/上位机使用指南.md`、`docs/workflow-logic.md`、`docs/config参数详解.md` 同步：默认参数、Y 0~130、扫描起始Y、串口显示、运行日志、扫描中基线禁用、删除缺陷标记、3D 默认高度场。
