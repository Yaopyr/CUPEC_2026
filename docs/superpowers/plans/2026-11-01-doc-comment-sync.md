# 注释与文档同步校准 实施计划

> **供执行代理使用：** REQUIRED SUB-SKILL: superpowers:subagent-driven-development

**目标：** 让仓库中全部注释与项目自写文档与当前代码事实一致，且不产生任何代码逻辑改动。

**架构：** 先由代码建立两份“事实基线”（固件 / 上位机），再以“文档 × 覆盖模块”“代码模块 × 注释”为单元逐条比对、只改不一致处；每个单元把依据写入审计清单，最后做跨文档一致性与全量 diff 复核。

**技术栈：** ESP32-S3 (Arduino/PlatformIO)、C++17、Python 3.13 / PyQt6、Markdown。

**规格：** `docs/superpowers/specs/2026-11-01-doc-comment-sync-design.md`

## 全局约束

- **G1 零逻辑改动**：只允许改注释文本（`//`、`/* */`、`;`、`#`、docstring）与 `.md`。不得改动任何代码行、字符串字面量、默认值、键值、JSON 字段。
- **G2 语言与术语**：保持简体中文；统一使用 `BZ`/`BX`、快轴/慢轴、点扫(`scan_point`)/线扫(`scan_line`)、归零(`home`)、对刀。
- **G3 不提交**：只改工作区，不执行 `git commit` / `git add`。
- **G4 审计清单**：`.superpowers/audit/2026-11-01-doc-audit.md`（已 gitignore，中间产物）。条目格式固定：
  `ID | 文件:行 | 原文断言 | 代码事实 | 依据(文件:行) | 处置(改/留/存疑) | 状态`
- **G5 代码中不存在的整段功能**：保留段落骨架，改写为“当前版本未实现/已移除”，清单标记 `DECISION-UNIMPL`，待用户复核；不直接删段。
- **G6 无法由代码验证的物理事实**（实测灵敏度、实物接线约定、实测性能）：保留原文，清单标记 `UNVERIFIABLE`。
- **G7 不改的历史/外部资料**：`docs/superpowers/plans/`、`docs/superpowers/specs/`（本设计文档除外）、`.superpowers/sdd/`、`docs/ZDT_XS闭环电机_ESP32S3_UART驱动文档.md`、`docs/主控PCB网表文件.txt`、竞赛 PDF、`docs/ZDT_XS系列第二代闭环步进电机资料/`、`src/config_secrets.h`。
- **G8 冲突判定**：固件 ↔ 上位机按读者角色分别写；命令/返回格式以固件实际输出为准，上位机兼容旧格式处注明“兼容旧固件格式”。厂商驱动文档仅作旁证，冲突记入清单、不改代码。

## Review Focus

1. **把正确内容改错**（改错数字/引脚/默认值）：每个任务必须提供“原文 → 代码事实 → 依据行号”三件套，禁止凭印象改。
2. **同一事实只改一处**（README 与 `docs/` 多处重复）：Task 11 交叉 grep 校验。
3. **大段删除造成手册缺内容**：受 G5 约束，整段未实现功能只改写不删除。
4. **文档相对链接/路径失效**：每个文档任务结束时校验新增/修改链接指向的文件存在。
5. **注释改动误伤代码**：每个代码任务用 `git diff -U0` 逐行确认，并跑 `pytest`（上位机）/ `pio run`（固件，若可用）。

---

## 事实基线分区（供后续任务引用）

| 前缀 | 内容 | 主要来源 |
|------|------|---------|
| `F-HW` | GPIO、I2C 总线/地址、UART、供电、OLED、按钮 | `src/config.h`、`main.cpp` |
| `F-SENSOR` | ADC 增益/FSR/换算、TMR 灵敏度、滤波窗口与开关 | `config.h`、`sensor.*`、`filter.*` |
| `F-MOTOR` | 脉冲当量、行程、速度/加减速、到位/堵转判定、超时 | `config.h`、`stepper.*` |
| `F-SCAN` | `ScanPhase` 枚举、阶段迁移、单向采样、对刀/归零、环形缓冲 | `scanner.*` |
| `F-PROTO` | 命令名/参数/默认值、返回行格式、错误码、WiFi 端口 | `scanner.cpp`、`main.cpp`、`wifi_server.*` |
| `F-TIME` | 主循环节拍、发送周期、显示周期、超时 | `config.h`、`main.cpp` |
| `F-DISPLAY` | OLED 两种模式、刷新内容、失败降级 | `display.*` |
| `F-BUILD-FW` | PlatformIO env、分区/PSRAM 选项、依赖版本 | `platformio.ini` |
| `F-HOST-UI` | 页面/面板结构、控件默认值、状态栏、主题 | `main_window.py`、`panels/*.py` |
| `F-HOST-MODEL` | 数据模型字段、CSV 列、缓存/网格换算 | `models/data_store.py`、`utils/csv_io.py`、`utils/grid_utils.py` |
| `F-BASELINE` | 基线校正算法与阶数/鲁棒参数、失败行为 | `models/baseline.py`、`panels/heatmap_panel.py` |
| `F-DEFECT` | 缺陷检测判据与参数 | `models/defect_detector.py`、`panels/data_analysis.py` |
| `F-FUSION` | 融合输入/输出、几何语义、限制 | `models/fusion.py`、`models/fusion_geometry.py` |
| `F-3D` | 3D 场景参数、色标单位、深度/尺寸语义 | `models/fusion_scene3d.py`、`panels/fusion_3d.py` |
| `F-AI` | AI 配置项、默认值、请求路径 | `ai_manager.py`、`panels/ai_chat.py`、`config.json.example` |
| `F-PROTO-HOST` | 上位机解析口径与对旧格式的兼容 | `utils/protocol.py`、`communication/*.py` |
| `F-BUILD-HOST` | requirements、打包入口、产物路径 | `requirements.txt`、`build_exe.py`、`*.spec` |

---

### Task 1: 建立固件事实基线

**Files:**
- Create: `.superpowers/audit/2026-11-01-firmware-facts.md`
- Read: `src/config.h`、`src/main.cpp`、`src/sensor.{h,cpp}`、`src/filter.{h,cpp}`、`src/scanner.{h,cpp}`、`src/stepper.{h,cpp}`、`src/wifi_server.{h,cpp}`、`src/display.{h,cpp}`、`src/button.{h,cpp}`、`platformio.ini`

**Interfaces:**
- Consumes: 无
- Produces: 事实条目 `F-HW`、`F-SENSOR`、`F-MOTOR`、`F-SCAN`、`F-PROTO`、`F-TIME`、`F-DISPLAY`、`F-BUILD-FW`；每条含 `值` 与 `依据(文件:行)`

- [ ] **Step 1: 提取硬件与时基事实**
  从 `config.h` 与 `main.cpp` 逐条抄录：全部 GPIO 宏值、I2C 端口与地址、UART 端口/波特率/引脚、ADC 增益与 FSR、TMR 灵敏度、脉冲当量、三轴行程、软件限位、主循环各节拍（采样/发送/显示/命令轮询）、环形缓冲深度、超时值与默认速度。**每条必须带行号**，禁止合并概括。

- [ ] **Step 2: 提取协议事实**
  从 `scanner.cpp`、`main.cpp`、`wifi_server.cpp` 列出：命令名集合、每个命令的参数名与默认值、返回行前缀与字段顺序（`B=`、`SCAN,`、`DONE`、`OK`、`ERR` 等）、错误文本、WiFi 端口与重配置行为。

- [ ] **Step 3: 提取状态机事实**
  从 `scanner.h`/`scanner.cpp` 写出：`ScanPhase` 完整枚举及各自进入条件/退出条件、点扫与线扫的差异、行末回程与采样规则、`home` 归零流程、对刀堵转判定。阶段数量写清“扫描阶段 11 + 归零 1”，并附枚举行号。

- [ ] **Step 4: 自检**
  随机抽 8 条事实回查行号是否对得上；对 3 个宏确认文档值 == 代码值。任何一条对不上就返工该条。

- [ ] **Step 5: 记录**
  文件按 `F-*` 分区写入，顶部注明基线对应的 `git rev-parse --short HEAD`。

---

### Task 2: 建立上位机事实基线

**Files:**
- Create: `.superpowers/audit/2026-11-01-host-facts.md`
- Read: `host_app/main.py`、`host_app/app/main_window.py`、`host_app/app/panels/*.py`、`host_app/app/models/*.py`、`host_app/app/utils/*.py`、`host_app/app/communication/*.py`、`host_app/app/ai_manager.py`、`host_app/config.json.example`、`host_app/requirements.txt`、`host_app/build_exe.py`、`host_app/CUPEC_Controller.spec`、`host_app/tests/*.py`

**Interfaces:**
- Consumes: 无
- Produces: `F-HOST-UI`、`F-HOST-MODEL`、`F-BASELINE`、`F-DEFECT`、`F-FUSION`、`F-3D`、`F-AI`、`F-PROTO-HOST`、`F-BUILD-HOST`

- [ ] **Step 1: 提取 UI 结构事实**
  列出实际页面/面板层级（导航项、每页内容、splitter 布局、面板最小宽度、默认窗口尺寸、状态栏字段、热力图控件），每条带 `文件:行`。

- [ ] **Step 2: 提取数据与算法事实**
  记录 `data_store` 字段与缓存键、CSV 表头与列顺序、网格/坐标换算公式、基线校正的阶数/鲁棒/失败策略、缺陷检测判据与阈值、融合输入输出与 3D 场景参数（色标单位、深度语义）。

- [ ] **Step 3: 提取上位机协议与配置事实**
  记录串口/WiFi 参数默认值、解析的状态行与兼容分支、`config.json` 全部键与默认值、requirements 中实际未被 import 的包（用 grep 验证）、打包入口与产物路径。

- [ ] **Step 4: 自检**
  抽查 5 个默认值（波特率、端口、窗口尺寸、扫描默认步长、基线阶数）是否与代码一致；requirements 未使用包结论需给出 grep 依据。

- [ ] **Step 5: 记录**
  按 `F-*` 分区写入，顶部注明基线 commit。

---

### Task 3: 校准 README.md

**Files:**
- Modify: `README.md`
- Modify: `.superpowers/audit/2026-11-01-doc-audit.md`

**Interfaces:**
- Consumes: Task 1、2 的全部 `F-*`
- Produces: 审计条目 `DOC-README-01..NN`

- [ ] **Step 1: 逐章抽取可验证断言**
  按 1.1–6.5 章节列出所有数字、引脚、宏、命令、字段、阶段数、公式、依赖、路径。已知待改：1.1 架构图“10 阶段”与 1.3/`scanner.h` 的“11 阶段 + 1 归零阶段”冲突。

- [ ] **Step 2: 比对并写审计条目**
  每条按 G4 格式写入清单，标明依据行号。`DECISION-UNIMPL` 与 `UNVERIFIABLE` 单独标出。

- [ ] **Step 3: 应用修改**
  只改不一致处；表格数值对齐代码；矛盾表述统一为同一事实；保持原有章节结构与语气。

- [ ] **Step 4: 校验**
  运行 `git diff -U0 -- README.md`，逐条确认每处改动都有审计依据；用 `Test-Path` 校验本次涉及的相对链接。

- [ ] **Step 5: 更新清单状态**

---

### Task 4: 校准 docs/config参数详解.md

**Files:**
- Modify: `docs/config参数详解.md`
- Modify: `.superpowers/audit/2026-11-01-doc-audit.md`

**Interfaces:**
- Consumes: `F-HW`、`F-SENSOR`、`F-MOTOR`、`F-SCAN`、`F-TIME`、`F-BUILD-FW`
- Produces: `DOC-CONFIG-01..NN`

- [ ] **Step 1: 逐宏核对**
  文档列出的每一个宏名、值、单位、说明，与 `src/config.h` 实际定义逐条比对；代码中存在但文档遗漏的宏不新增章节，只在“附录速查表”缺项时补足（以代码为准）。

- [ ] **Step 2: 写审计条目并修改**
  值不一致的直接改；已删除的宏标注“已移除”；`UNVERIFIABLE` 的保留。

- [ ] **Step 3: 校验**
  `git diff -U0 -- "docs/config参数详解.md"`，确认只改文字与表格值，章节编号未错位；文档内链接 `../src/config.h` 有效。

---

### Task 5: 校准 docs/workflow-logic.md

**Files:**
- Modify: `docs/workflow-logic.md`
- Modify: `.superpowers/audit/2026-11-01-doc-audit.md`

**Interfaces:**
- Consumes: `F-TIME`、`F-SENSOR`、`F-MOTOR`、`F-SCAN`、`F-PROTO`、`F-DISPLAY`、`F-HW`
- Produces: `DOC-WORKFLOW-01..NN`

- [ ] **Step 1: 核对启动流程与主循环**
  对照 `main.cpp` 的实际初始化顺序与各节拍分支，修正顺序、周期数值、条件判断描述。

- [ ] **Step 2: 核对状态机与协议章节**
  8.3 标题的“10 扫描阶段 + 2 归零阶段”与枚举不符，改为实际值；逐步核对阶段名、迁移、命令表与返回格式。

- [ ] **Step 3: 核对子系统章节**
  传感器换算、滤波窗口、电机坐标映射/到位/异常、显示两种模式、异常处理分支，逐条对代码。

- [ ] **Step 4: 校验**
  `git diff -U0 -- "docs/workflow-logic.md"`；附录 A 宏速查与 `config.h` 抽查 10 条一致；附录 B 文件依赖与实际 `#include` 一致。

---

### Task 6: 校准 docs/项目工作流程.md

**Files:**
- Modify: `docs/项目工作流程.md`
- Modify: `.superpowers/audit/2026-11-01-doc-audit.md`

**Interfaces:**
- Consumes: `F-HW`、`F-TIME`、`F-SCAN`、`F-MOTOR`、`F-PROTO`、`F-BASELINE`
- Produces: `DOC-FLOW-01..NN`

- [ ] **Step 1: 核对硬件连接与上电流程**
  引脚表、上电顺序、自检输出，对照 `config.h`/`main.cpp`。

- [ ] **Step 2: 核对扫描时序与命令**
  4.2–4.6 的点扫/线扫时序、状态机步骤、典型操作流程，对照 `scanner.cpp`；命令参数默认值与固件一致。

- [ ] **Step 3: 核对速度曲线、校准、性能与故障章节**
  速度换算公式、校准步骤（若代码中已无对应流程则按 G5 处理）、性能参数标注来源、故障条目与固件实际错误文本一致。

- [ ] **Step 4: 校验**
  `git diff -U0 -- "docs/项目工作流程.md"`，逐条确认改动有依据。

---

### Task 7: 校准 docs/上位机使用指南.md

**Files:**
- Modify: `docs/上位机使用指南.md`
- Modify: `.superpowers/audit/2026-11-01-doc-audit.md`

**Interfaces:**
- Consumes: `F-HOST-UI`、`F-HOST-MODEL`、`F-PROTO-HOST`、`F-BASELINE`、`F-DEFECT`、`F-FUSION`、`F-3D`、`F-AI`、`F-BUILD-HOST`
- Produces: `DOC-HOST-01..NN`

- [ ] **Step 1: 核对界面总览与连接章节**
  导航项、面板布局、最小宽度、默认窗口尺寸、状态栏字段、串口/WiFi 默认参数，按代码修正。

- [ ] **Step 2: 核对功能章节**
  点动/归零/扫描参数默认值与范围、热力图与基线控件、分析面板三段布局、CSV 列、缺陷检测、融合与 3D Tab 的控件与语义，逐项对代码。

- [ ] **Step 3: 核对开发与打包章节**
  项目结构树、数据流、打包命令与产物、`config.json` 键、依赖列表（注明实际未用的包），与代码/`requirements.txt` 一致。

- [ ] **Step 4: 校验**
  `git diff -U0 -- "docs/上位机使用指南.md"`；文中出现的文件路径逐个 `Test-Path`。

---

### Task 8: 校准 docs/基线校正原理.md

**Files:**
- Modify: `docs/基线校正原理.md`
- Modify: `.superpowers/audit/2026-11-01-doc-audit.md`

**Interfaces:**
- Consumes: `F-BASELINE`、`F-HOST-MODEL`
- Produces: `DOC-BASELINE-01..NN`

- [ ] **Step 1: 核对算法描述与实现**
  阶数、鲁棒拟合方式、掩膜/迭代、失败与回退路径、输入输出数组形状，逐条对 `models/baseline.py`。

- [ ] **Step 2: 核对 UI 联动描述**
  控件名、取值范围、默认值、作用对象（BZ/BX 双图），对 `panels/heatmap_panel.py`。

- [ ] **Step 3: 校验**
  `git diff -U0 -- "docs/基线校正原理.md"`；公式与代码实现一致（给出对应函数名与行号）。

---

### Task 9: 同步固件代码注释

**Files:**
- Modify: `src/config.h`、`src/main.cpp`、`src/scanner.{h,cpp}`、`src/stepper.{h,cpp}`、`src/sensor.{h,cpp}`、`src/filter.{h,cpp}`、`src/display.{h,cpp}`、`src/button.{h,cpp}`、`src/wifi_server.{h,cpp}`、`src/config_secrets.h.example`、`platformio.ini`
- Modify: `.superpowers/audit/2026-11-01-doc-audit.md`

**Interfaces:**
- Consumes: Task 1 的 `F-*`
- Produces: `CMT-FW-01..NN`

- [ ] **Step 1: 文件头注释核对**
  逐个文件核对“职责/流程/限制”描述与实现；重点 `scanner.h` 阶段流程、`stepper.h` 到位与堵转、`sensor.h` 通道映射、`main.cpp` 循环节拍、`filter.h` 窗口语义。

- [ ] **Step 2: 函数与常量注释核对**
  参数单位、取值范围、副作用、返回值；删除描述已移除行为的注释（旧引脚、旧标定流程、旧协议字段）。

- [ ] **Step 3: 写审计条目**
  每条注释改动给出依据行号，写入清单。

- [ ] **Step 4: 校验（硬门禁）**
  `git diff -U0 -- src platformio.ini`，逐行确认**每一处新增/删除行都以注释符开头或为纯注释行**；若出现任何非注释行变化，回退并重做。
  若本机可运行 PlatformIO，执行 `pio run -e esp32-s3-devkitm-1`，预期 `SUCCESS`。

---

### Task 10: 同步上位机代码注释

**Files:**
- Modify: `host_app/main.py`、`host_app/build_exe.py`、`host_app/app/**/*.py`、`host_app/tests/*.py`、`host_app/config.json.example`、`host_app/CUPEC_Controller.spec`
- Modify: `.superpowers/audit/2026-11-01-doc-audit.md`

**Interfaces:**
- Consumes: Task 2 的 `F-*`
- Produces: `CMT-HOST-01..NN`

- [ ] **Step 1: 模块 docstring 与文件头核对**
  按模块核对职责描述；重点 `main_window.py` 页面装配、`protocol.py` 解析格式与兼容、`baseline.py` 算法步骤、`fusion*.py` 语义、`data_store.py` 缓存与 CSV。

- [ ] **Step 2: 函数与常量注释核对**
  删除过期注释与失效 TODO；单位/默认值注释对齐代码；不改任何 docstring 之外的代码。

- [ ] **Step 3: 校验（硬门禁）**
  `git diff -U0 -- host_app`，逐行确认只改注释/docstring；然后运行 `python -m pytest host_app/tests -q`，预期与改动前同为 71 passed（或改动前实测值）。

---

### Task 11: 构建配置注释、跨文档一致性与最终复核

**Files:**
- Modify: `include/README`、`lib/README`、`test/README`、`.superpowers/audit/2026-11-01-doc-audit.md`
- Verify: 全仓库

**Interfaces:**
- Consumes: Task 3–10 的全部改动与审计条目
- Produces: 最终复核结论（写入清单末尾）

- [ ] **Step 1: PlatformIO 占位 README 注释**
  这三个文件保留原样内容；仅在注释与实际目录用途不符时改文字。

- [ ] **Step 2: 跨文档一致性 grep**
  对以下事实在 README 与 `docs/` 中逐一 grep，确认表述一致：阶段数量、默认波特率/端口、扫描默认步长、滤波窗口、环形缓冲深度、`config.json` 键名、CSV 列名。发现不一致就回到对应文档任务修正。

- [ ] **Step 3: 链接与路径校验**
  提取全部 Markdown 相对链接与文中 `文件路径`，逐个 `Test-Path`，失效的改为实际路径或删除失效引用。

- [ ] **Step 4: 零逻辑改动终检**
  `git diff --stat` 复核改动文件清单是否等于计划范围；`git diff -U0 -- src host_app` 逐行确认为纯注释改动；`python -m pytest host_app/tests -q` 全绿。

- [ ] **Step 5: 输出复核摘要**
  在清单末尾汇总：改动文件数、每条 `DECISION-UNIMPL` / `UNVERIFIABLE` / “疑似代码问题”，供用户逐条裁决。
