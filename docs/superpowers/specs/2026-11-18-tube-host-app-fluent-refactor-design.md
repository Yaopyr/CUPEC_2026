# tube 上位机 Fluent 风格重构 — 设计文档

日期：2026-11-18
目标仓库：`CUPEC_2026-tube`（参考仓库：`CUPEC_2026/Code_2.1`，只读）

## 1. 意图与缘由

CUPEC_2026-tube 上位机功能完整，但界面是自绘 QSS 的老式三栏布局，与 CUPEC_2026/Code_2.1 上位机（Fluent 多页导航）风格割裂，两套程序放在一起像两个项目。

本次重构把 tube 上位机的 **UI 层**整体换成 Code_2.1 的风格：PyQt6 + qfluentwidgets、`FluentWindow` 左侧导航、卡片分区、Fluent 控件、InfoBar 通知、底部状态栏。串口、协议解析、数据存储、缺陷检测、AI 调用、docx 导出等业务逻辑保持不变。

成功标准：
- 功能与现状一一对应（见第 8 节行为清单）。
- 视觉与 Code_2.1 一致：浅色主题、Material Blue `#1976D2`、卡片分区、侧边导航。
- 启动、串口扫描、CSV 导入、模拟回放、缺陷检测、AI 分析、docx 导出全流程可用。

使用者：实验室操作同学。重构后操作路径与 Code_2.1 统一，降低两套程序的学习成本。

## 2. 目标与非目标

### 目标
1. 采用 `FluentWindow` 四页导航：测量控制 / 数据分析 / 智能体 / 设置。
2. 全部可见控件换为 qfluentwidgets 组件；信息分区统一为 `CardWidget` 卡片。
3. 强制浅色主题，移除深色模式切换与两套 QSS。
4. 提示信息统一走 `notify_*`（InfoBar），替代阻塞式 QMessageBox（保留确认类对话框）。
5. 控制列增加"运行日志"卡，日志通过内存环形缓冲轮询显示。
6. 主窗口内新增"数据分析"页，把原先只在 `ImportViewerDialog` 里出现的热力图并入主界面。

### 非目标
- 不修改固件协议与 `app/utils/protocol.py` 的解析/命令构建。
- 不修改 `DataStore` 的缺陷检测、标定算法。
- 不修改 AI prompt、请求参数、docx 导出模板。
- 不新增业务功能（热力图进主界面属于页面重组的自然结果）。
- 不做深色模式适配。

### 反目标
- 重构后出现行为回归（扫描丢点、缺陷结果变化、AI 报告格式变化、串口断连处理失效）即视为失败。
- 为追求视觉一致而删减现有功能（多轮对话、docx 导出、传感器标定、模拟回放）。

## 3. 约束

- 运行环境：Windows，Python 3.13，PyQt6，pyqtgraph，已安装 `qfluentwidgets`。
- 目标仓库 `CUPEC_2026-tube`；不修改参考仓库 `Code_2.1`。
- 采用"全新 UI 层"策略：新建 `app/ui` 包，旧 `app/panels/*` 与 `app/main_window.py` 保留到新 UI 功能对齐后再删除。
- 仓库无现成自动化测试；以 offscreen 冒烟 + demo CSV 手动走查为主。

## 4. 方案选择

| 方案 | 内容 | 结论 |
|------|------|------|
| A. 原地逐面板重构 | 保留文件结构，逐面板换 Fluent | 未选 |
| B. 以 Code_2.1 为骨架重建 | 复制主窗口/主题后剥离专有逻辑 | 未选 |
| C. 全新 UI 层 | 新建 `app/ui`，旧 panels 对齐后删除 | **选中** |

选择 C 的原因：最终代码最干净，UI 与业务逻辑边界清晰；旧面板在过渡期作为行为参照，便于逐项对照验证。代价是周期较长、过渡期两套界面并存，已接受。

## 5. 目标结构

```
host_app/
  main.py                      # 重写：安装日志缓冲 → 应用主题 → 居中显示
  requirements.txt             # + PyQt6-Fluent-Widgets>=1.7.0
  app/
    ui/
      __init__.py
      theme.py                 # 强制浅色 Fluent + Material Blue
      widgets.py               # create_card_section
      notifications.py         # notify_error/warning/info/success
      status_bar.py            # 底部状态栏（消息 + 连接/实时值）
      main_window.py           # FluentWindow 四页 + 数据路由
      pages/
        __init__.py
        measurement.py         # 测量控制页
        data_analysis.py       # 数据分析页
        agent.py               # 智能体页
        settings.py            # 设置页
      panels/
        __init__.py
        control_panel.py       # 左侧控制列（6 张卡片）
        polar_panel.py         # 极坐标图（QPainter 画布移植）
        waveform_panel.py      # 实时波形（pyqtgraph 移植）
        heatmap_panel.py       # 热力图
        analysis_panel.py      # 统计 / 截面 / 缺陷 / 标定
        ai_panel.py            # 智能体（配置已移至设置页）
    core/
      ai_config.py             # 新增：AI 配置读写（从旧 ai_panel 提取）
      config_manager.py        # 保留：面板选择状态持久化
    ...其余模块保持不动
```

不动的模块：`app/utils/protocol.py`、`app/models/data_store.py`、`app/communication/*`、`app/ai/*`、`app/utils/docx_exporter.py`、`app/simulation/player.py`、`app/utils/logger.py`。

对齐完成后删除：`app/panels/*`、`app/main_window.py`。

## 6. 页面与布局

### 6.1 测量控制页

- 左侧：可滚动控制列，最小宽度约 480px，卡片顺序：
  1. **设备连接**：串口 EditableComboBox + 刷新 + 连接/断开 + 状态标签。
  2. **电机控制**：丝杆相对/绝对定位、前进/后退、归零复位（`zero`）、归零（`home`）、旋转台、速度设置、急停、松轴/锁轴。
  3. **螺旋扫描**：行程、步距、速度、先归零再扫描、开始/取消、进度条。
  4. **滤波器**：启用开关、噪声门限、尖峰判定、EMA 系数、应用参数。
  5. **模拟模式**：导入 CSV（瞬时全量）/ 模拟扫描（逐点回放）、倍速、停止。
  6. **数据导出**：导出 CSV（三节格式）+ 清除图表。
  7. **运行日志**：只读 `QPlainTextEdit`，接 `LogBuffer` 增量轮询（200ms）。
- 右侧：垂直 splitter，极坐标图（上，stretch 60）+ 实时波形（下，stretch 40）。
- 底部：`_StatusWidget`（左侧消息、右侧连接状态与实时值 B1/B2/B3/滤波）。
- `FluentWindow` 不设 `QMenuBar`；原"文件/视图"菜单里的导出、清除入口全部并入"数据导出"卡片。

信号与命令保持现有名称与语义（`sig_serial_connect`、`sig_send_command`、`sig_sim_scan` 等），由新 ControlPanel 发出，MainWindow 统一路由。

### 6.2 数据分析页

- 顶部工具栏：传感器 ComboBox + `导入 CSV` 按钮 + 文件名/点数信息标签。全页只有一个传感器选择器，热力图、统计指标、截面曲线共用该索引，`ConfigManager` 继续持久化单个 `sensor_index`。
- 水平 splitter：
  - 左：热力图卡，stretch 55。
  - 右：分析面板（纵向卡片：统计指标 / 截面曲线 / 缺陷检测），stretch 45。
- 热力图数据通过 `DataStore.get_heatmap_grid(sensor_idx)` 构建，避免重复实现网格逻辑。
- 截面曲线保留：方向（按丝杆 / 按角度）、位置下拉、移动到此、显示全部传感器。
- 缺陷表保留 8 列与置信度颜色编码；标定按钮与结果展示保留。
- 刷新时机：扫描中 1s 节流刷新；扫描完成、CSV 导入、模拟结束全量刷新。
- 旧 `ImportViewerDialog` 退役：其"极坐标 / 热力图 / AI"三个标签页分别由测量页、数据分析页、智能体页覆盖。

### 6.3 智能体页

- 卡片 1「智能体分析」：操作区（导入历史数据 / 测试连接 / 开始分析 / 导出报告）+ 状态行 + 不确定进度圈。
- 卡片 2「分析报告」：`QTextBrowser` 渲染 Markdown（沿用现有 `_markdown_to_html`）。
- 底部聊天栏：输入框 + 发送（多轮对话沿用现有 ChatWorker 与上下文）。
- AI 配置不再放在本页；未配置时操作区禁用并提示"请先在设置中配置 AI"。

### 6.4 设置页

- 卡片「AI 助手」：服务商 ComboBox（`PROVIDER_PRESETS`）、Base URL、API Key（密码框）、模型（可编辑下拉）、保存 / 恢复默认。
- 保存写入 `~/.cupec_2026/ai_config.json`，沿用现有 XOR+Base64 混淆格式，保证旧配置可读。
- 设置页保存后发出 `config_saved` 信号，MainWindow 通知智能体页重新加载配置。
- 卡片「关于 CUPEC 2026」：项目说明（三通道 TMR 螺旋扫描、缺陷检测）。

## 7. 复用与改动边界

- 新增：`app/ui/*`、`app/core/ai_config.py`。
- 提取：AI 配置读写（`CONFIG_DIR`、`_encode_key`/`_decode_key`、load/save）从 `app/panels/ai_panel.py` 移到 `app/core/ai_config.py`。
- 移植：极坐标画布、波形缓冲/淘汰逻辑、截面曲线绘制、缺陷表填充等 UI 代码复制进 `app/ui/panels/`，仅替换控制栏控件与配色；算法与数据结构不变。
- 删除（对齐后）：`app/panels/*`、`app/main_window.py`。
- 依赖：`requirements.txt` 增加 `PyQt6-Fluent-Widgets>=1.7.0`。
- 打包：`build_exe.py` 增加 qfluentwidgets 的 `--hidden-import` 与 `--collect-data` 参数；本次不做实际 exe 构建验证。

## 8. 行为保持清单（逐项验证）

1. 串口连接/断开、空闲行解析、扫描点实时入库。
2. 扫描中极坐标动态扩张、波形 30s 滚动窗口、进度条更新。
3. 扫描完成：自动异步缺陷检测（`AnalysisWorker`）、极坐标异常与缺陷标注；传感器标定保持手动按钮触发（异步执行，不与缺陷检测同时占用线程）。
4. CSV 导入：三节解析、预计算缺陷复用、传感器偏移应用、全视图刷新。
5. 模拟扫描：倍速回放、中途停止、结束后时间轴波形。
6. AI：服务商预设、Key 持久化、测试连接、分析、多轮对话、docx 导出。
7. 面板选择状态持久化（传感器索引、截面方向、位置索引）。
8. 关闭窗口：发送 stop、断开串口、停止回放、清理分析线程。

## 9. 验证方式

- offscreen 冒烟：`QT_QPA_PLATFORM=offscreen` 下构造 `QApplication` + `MainWindow`，断言四个页面与导航项存在。
- 手动走查：运行 `main.py`，用 `scan_data_demo.csv` 分别执行"导入 CSV"和"模拟扫描"，检查极坐标、波形、热力图、缺陷表、统计、AI 页导入。
- 串口不可用时以模拟模式覆盖主流程；串口路径做静态核对（命令与旧面板一致）。
- 打包脚本只做静态更新，不实际构建 exe。

## 10. 留给实现者的决定

- 卡片内控件间距、控件宽度、日志卡高度等视觉微调。
- 极坐标画布浅色配色的具体色值（沿用现有浅色常量即可）。
- 缺陷表列宽策略（`Stretch` 或按内容分配）。
- 过渡期旧面板的删除顺序（按页面完成度逐个删除）。
