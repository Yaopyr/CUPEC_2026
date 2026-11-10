# 注释与文档全量重审 — 执行计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 以当前工作区代码为唯一事实来源，重审并校准 6 篇项目文档与全部自写代码注释，不改动任何代码逻辑。

**Architecture:** 先冻结改动前快照并建立机械校验工具，再从代码从零重建固件/上位机事实基线，然后以“一篇文档 + 其覆盖模块”或“一批注释 + 其对应模块”为单元逐条比对修订，最后做全局交叉复核、`pytest` 与固件编译。

**Tech Stack:** C++/Arduino（PlatformIO，ESP32-S3）、Python 3（PySide6 上位机）、Markdown、PowerShell 7。

**Spec:** `docs/superpowers/specs/2026-11-10-doc-comment-resync-design.md`

## Global Constraints

- 只允许修改：6 篇文档正文、源文件注释与 docstring、构建配置注释。禁止改动任何代码 token、字符串字面量、数值、命名、配置键值。
- 不自动 `git commit`；所有改动留在工作区。
- 所有修改用精确文本替换完成，禁止整文件重写；不得改变 BOM、行尾、末尾换行。
- 当前工作区已有 5 个未提交代码文件（`host_app/app/ai_manager.py`、`host_app/app/models/fusion_geometry.py`、`host_app/tests/test_fusion_geometry.py`、`host_app/tests/test_fusion_model_integration.py`、`src/scanner.h`），视为事实，不回退、不整理。
- 事实必须带 `文件:行` 依据；任何一条改动都要回到代码行确认，不信任任何二手清单。
- `UNVERIFIABLE`（代码无法裁定的物理事实）只写入审计文件，不写进文档正文。
- 列举式清单必须与代码穷尽一致；举例式表述（“如 `xxx`”）不算清单。
- 注释：纠正已有注释 + 为缺文件头的源文件补 1–3 行文件头；**不新增**函数级参数/返回值/副作用说明。
- 测试文件不强制新增文件头，已有 docstring 过期才改。
- 排除：`docs/superpowers/**`、`.superpowers/**`、`docs/ZDT_XS闭环电机_ESP32S3_UART驱动文档.md`、`docs/主控PCB网表文件.txt`、`docs/*.pdf`、`docs/ZDT_XS系列第二代闭环步进电机资料/`、`src/config_secrets.h`、根目录 `CUPEC_Controller.spec`、`build/`、`dist/`、`.pio/`。
- 验证基线：`python -m pytest host_app/tests -q` = **130 passed**；`pio` 不在 PATH，用 `python -m platformio run`。

## Review Focus

1. **数值型事实的静默过期**：阈值、默认值、行程、窗口大小改了但文档没改（已知实例：对刀阈值 150→80mA）。每条数值改动必须在代码里看到字面量。
2. **已移除功能仍被描述**：缺陷标记、提离守卫、旧标定流程等已删除行为仍写在文档/注释里。搜索“已移除/已删除”之外，还要按功能名反查代码是否存在。
3. **清单看似完整实则缺项**：目录树、命令表、宏速查表、控件清单漏项，读者会据此判断“没有这个功能”。
4. **同一事实多处表述不一致**：README 与 `docs/` 之间、文档与代码注释之间，只改一处会制造新的矛盾。
5. **校准过程中误伤代码或行尾**：整文件重写、编辑器自动换行、格式化导致 diff 爆炸或 EOL 漂移。

---

### Task 1: 改动前快照与机械校验工具

**Files:**
- Create: `.superpowers/audit/2026-11-10-before/**`（快照，gitignore）
- Create: `.superpowers/audit/check_py_ast.py`
- Create: `.superpowers/audit/check_c_comments.py`
- Create: `.superpowers/audit/check_cfg_comments.py`
- Create: `.superpowers/audit/check_eol.py`

**Interfaces:**
- Produces: 四个脚本的统一 CLI `--before <快照根> --after <仓库根> <相对路径...>`，全部通过退出码 0，任一失败退出码 1 并打印首个差异。
- Produces: 快照根路径 `.superpowers/audit/2026-11-10-before/`，后续所有任务用它做“改动前”对照。

- [ ] **Step 1: 建快照目录并复制范围内文件（保留相对路径）**

```powershell
$root = "c:\Users\Yaopyr\Documents\Code\Projects\CUPEC_2026\Code_2.1"
$dst  = Join-Path $root ".superpowers\audit\2026-11-10-before"
$rel = @(
  "README.md","platformio.ini",
  "docs\config参数详解.md","docs\workflow-logic.md","docs\项目工作流程.md",
  "docs\上位机使用指南.md","docs\基线校正原理.md",
  "host_app\main.py","host_app\build_exe.py","host_app\CUPEC_Controller.spec",
  "host_app\config.json.example","include\README","lib\README","test\README"
)
$rel += (Get-ChildItem "$root\src" -Recurse -File -Include *.h,*.cpp,*.h.example | ForEach-Object { $_.FullName.Substring($root.Length+1) })
$rel += (Get-ChildItem "$root\host_app\app","$root\host_app\tests" -Recurse -File -Filter *.py | ForEach-Object { $_.FullName.Substring($root.Length+1) })
foreach ($r in $rel) { $t = Join-Path $dst $r; New-Item -ItemType Directory -Force (Split-Path $t) | Out-Null; Copy-Item (Join-Path $root $r) $t -Force }
"copied=$($rel.Count)"
```

Expected: `copied=` 后数字 ≥ 70（17 固件 + 47 上位机/测试 + 14 其他）。若 `docs\config参数详解.md` 因编码报错，改用 `Copy-Item -LiteralPath`。

- [ ] **Step 2: 写 `check_py_ast.py`**

行为：对每个相对路径，分别读取快照与新文件（用 `tokenize.open` 以尊重编码声明）；`ast.parse` 后递归删除 `Module`/`ClassDef`/`FunctionDef`/`AsyncFunctionDef` 首条 `Expr(Constant(str))`（docstring）；比较 `ast.dump(tree, include_attributes=False)`。相同打印 `OK <path>`，不同打印 `FAIL <path>` 并输出前 20 行 dump 差异。

- [ ] **Step 3: 写 `check_c_comments.py`**

行为：按字节读入并解码 UTF-8（容忍 BOM），用状态机剥离注释，状态为 `CODE / LINE_COMMENT / BLOCK_COMMENT / STRING / CHAR / ESCAPE`，字符串与字符字面量内的 `//`、`/*` 不视为注释，块注释不嵌套。剥离规则：
- 整行注释（`//` 或 `/*` 前仅有空白）删除整行含换行；
- 行尾注释删除 `//` 到行尾，保留换行；
- 行内块注释替换为一个空格。
剥离后逐字节比较。检测到 C++ 原始字符串 `R"(` 时直接报错退出，要求人工复核（当前 `src/` 无原始字符串）。

- [ ] **Step 4: 写 `check_cfg_comments.py`**

行为：删除首个非空白字符为 `;` 或 `#` 的整行（含换行），其余逐字节比较。适用于 `platformio.ini`（`;`）、`host_app/CUPEC_Controller.spec`（`#`）、`host_app/config.json.example`（无注释，应恒等）。

- [ ] **Step 5: 写 `check_eol.py`**

行为：用 `difflib.SequenceMatcher` 按“去掉行尾符的内容”对齐快照与新文件；对每个 `equal` 块，逐行比较原始字节（内容 + 行尾符）；另外比较文件头 BOM 与末尾是否有换行。任何内容相同但字节不同的行报 `EOL-DRIFT <path>:<line>`。

- [ ] **Step 6: 自测四个脚本（不改动仓库）**

```powershell
$root = "c:\Users\Yaopyr\Documents\Code\Projects\CUPEC_2026\Code_2.1"
$b = "$root\.superpowers\audit\2026-11-10-before"
python "$root\.superpowers\audit\check_py_ast.py" --before $b --after $root "host_app\main.py" "host_app\app\models\fusion_geometry.py"
python "$root\.superpowers\audit\check_c_comments.py" --before $b --after $root "src\scanner.cpp" "src\config.h"
python "$root\.superpowers\audit\check_cfg_comments.py" --before $b --after $root "platformio.ini" "host_app\CUPEC_Controller.spec" "host_app\config.json.example"
python "$root\.superpowers\audit\check_eol.py" --before $b --after $root "README.md" "src\stepper.cpp"
```

Expected: 四组全部 `OK`，退出码 0（因为此时 after 就是 before）。

- [ ] **Step 7: 记录快照清单**

把文件数与各文件 SHA256 写入 `.superpowers/audit/2026-11-10-snapshot-manifest.txt`，供 Task 13 复核。

---

### Task 2: 固件事实基线（从零）

**Files:**
- Read: `src/*.h`、`src/*.cpp`（17 个）、`platformio.ini`
- Create: `.superpowers/audit/2026-11-10-firmware-facts.md`

**Interfaces:**
- Consumes: 无（不读取 2026-11-01 的基线文件）
- Produces: 事实编号 `F-HW-*`、`F-SENSOR-*`、`F-MOTOR-*`、`F-SCAN-*`、`F-PROTO-*`、`F-TIME-*`、`F-DISPLAY-*`、`F-BUILD-FW-*`，供 Task 4–7、10、13 引用。

- [ ] **Step 1: 完整读取 17 个源文件与 `platformio.ini`**

按 `config.h` → `main.cpp` → `sensor/filter/button/display` → `stepper` → `scanner` → `wifi_server` 顺序读，每读完一个文件立即记下该文件的导出符号与常量。

- [ ] **Step 2: 按分区提取事实**

每条格式：`F-<分区>-<序号> | 事实 | 依据(文件:行) | 备注`。必须覆盖：
- `F-HW`：GPIO、I2C 总线/引脚/速率/地址、UART 引脚与波特率、按钮与 OLED 引脚、限位与行程宏。
- `F-SENSOR`：ADC 增益/FSR、通道映射、差分读取、原始值→电压→磁场换算、灵敏度常量、采样节拍、NaN/饱和处理。
- `F-MOTOR`：地址、脉冲当量、默认/最小/最大速度、加减速、轮询与超时、重试、堵转阈值、对刀阈值、返回段参数、归零速度、命令帧与应答。
- `F-SCAN`：`ScanPhase` 全部枚举、合法迁移、点扫/线扫流程、驻留与平均、单向采样与回程、负止点搜索、归零、对刀、坐标映射、中止条件。
- `F-PROTO`：全部命令名、参数解析与默认值、返回行格式（`B=`、`SCAN,`、`DONE`、`OK`、`ERR` 等）、错误码、行尾处理。
- `F-TIME`：主循环各节拍、显示刷新、发送间隔、缓冲深度、超时。
- `F-DISPLAY`：OLED 尺寸/地址、两种显示模式、各行字段与进度条。
- `F-BUILD-FW`：`platformio.ini` 的板型、Flash/PSRAM、分区、构建 flag、串口宏。

- [ ] **Step 3: 自检 20 条**

随机抽 20 条（每分区至少 2 条），回到 `文件:行` 复核。错误就地改正并重查同源条目。

- [ ] **Step 4: 交付**

返回：事实总数、各分区条数、自检错误数。文件保留在 `.superpowers/audit/`，不提交。

---

### Task 3: 上位机事实基线（从零）

**Files:**
- Read: `host_app/main.py`、`host_app/build_exe.py`、`host_app/app/**/*.py`、`host_app/tests/*.py`、`host_app/CUPEC_Controller.spec`、`host_app/config.json.example`
- Create: `.superpowers/audit/2026-11-10-host-facts.md`

**Interfaces:**
- Consumes: 无
- Produces: `F-HOST-UI-*`、`F-HOST-MODEL-*`、`F-BASELINE-*`、`F-DEFECT-*`、`F-FUSION-*`、`F-BUTTERFLY-*`、`F-3D-*`、`F-AI-*`、`F-PROTO-HOST-*`、`F-BUILD-HOST-*`、`F-LOG-*`、`F-TEST-*`，供 Task 4–9、11、12、13 引用。

- [ ] **Step 1: 完整读取入口与通信层**

`main.py`、`main_window.py`、`communication/*`、`utils/protocol.py`、`utils/logger.py`、`utils/log_buffer.py`、`utils/csv_io.py`、`utils/grid_utils.py`。

- [ ] **Step 2: 完整读取面板层**

`panels/control_panel.py`、`heatmap_panel.py`、`analysis_panel.py`、`data_analysis.py`、`fusion_panel.py`、`fusion_3d.py`、`fusion_butterfly.py`、`ai_chat.py`。

- [ ] **Step 3: 完整读取模型层与打包配置**

`models/data_store.py`、`baseline.py`、`fusion.py`、`fusion_geometry.py`、`fusion_scene3d.py`、`fusion_butterfly.py`、`ai_manager.py`、`notifications.py`、`theme.py`、`widgets.py`、`build_exe.py`、`CUPEC_Controller.spec`。

- [ ] **Step 4: 提取事实**

每条格式同 Task 2。必须覆盖：窗口标题/尺寸/导航页、每个面板的控件与默认值、串口与 WiFi 连接参数、协议解析字段、CSV 列名与单位、基线校正算法与调用点、缺陷检测规则、融合/蝶形/3D 的算法参数与视图默认值、AI 配置项与调用方式、打包入口与产物路径、测试覆盖的行为点。

- [ ] **Step 5: 自检 20 条并交付**

同 Task 2 的自检与交付格式。

---

### Task 4: 校准 `README.md`

**Files:**
- Modify: `README.md`
- Create: `.superpowers/audit/2026-11-10-readme-audit.md`

**Interfaces:**
- Consumes: `F-HW-*`、`F-SENSOR-*`、`F-MOTOR-*`、`F-SCAN-*`、`F-PROTO-*`、`F-TIME-*`、`F-DISPLAY-*`、`F-BUILD-FW-*`、`F-BUILD-HOST-*`
- Produces: 审计行 `DOC-README-*`（列：`ID | 文件:行 | 原文断言 | 代码事实 | 依据 | 处置 | 状态`）

- [ ] **Step 1: 完整读取 `README.md`（约 1100 行），按章节列出全部可验证断言**

重点：架构图阶段数、硬件表、命令表、参数默认值、速度曲线、故障排查因果方向、性能数字。

- [ ] **Step 2: 逐条比对事实基线，并在代码中复核**

每条要改的断言先读对应 `文件:行` 再下结论。基线只作索引。

- [ ] **Step 3: 修订不一致处并补齐列举清单**

只改不一致处；保留原结构、术语、语气。命令表、宏表、硬件表必须穷尽。

- [ ] **Step 4: 记录审计**

每条写入 `2026-11-10-readme-audit.md`，状态取 `FIXED / KEPT / UNVERIFIABLE / UNIMPL`。无法验证的只进审计，不改正文。

- [ ] **Step 5: 验证**

```powershell
git status --short
git diff --stat -- README.md
git diff -- README.md
```

Expected: 只有 `README.md` 被改；diff 全部落在断言处，无整段重写。

---

### Task 5: 校准 `docs/config参数详解.md`

**Files:**
- Modify: `docs/config参数详解.md`
- Create: `.superpowers/audit/2026-11-10-config-audit.md`

**Interfaces:**
- Consumes: `F-HW-*`、`F-SENSOR-*`、`F-MOTOR-*`、`F-SCAN-*`、`F-TIME-*`、`F-DISPLAY-*`、`F-BUILD-FW-*`
- Produces: 审计行 `DOC-CONFIG-*`

- [ ] **Step 1: 完整读取文档，抽取全部宏名、取值、单位、约束**

- [ ] **Step 2: 用脚本做宏覆盖比对**

```powershell
Select-String -Path src\config.h -Pattern '^\s*#define\s+(\w+)' | ForEach-Object { $_.Matches[0].Groups[1].Value } | Sort-Object -Unique
Select-String -Path "docs\config参数详解.md" -Pattern '`([A-Z][A-Z0-9_]+)`' -AllMatches | ForEach-Object { $_.Matches } | ForEach-Object { $_.Groups[1].Value } | Sort-Object -Unique
```

Expected: 文档宏集合 ⊇ `config.h` 宏集合（文档多出的宏要逐个确认是否为历史残留）。

- [ ] **Step 3: 修订取值与说明**

已知起点（须回代码确认）：`MOTOR_PROBE_STALL_CURRENT_MA` 文档写 150，代码为 80（`src/config.h`，提交 `5694deb`）。正文第 313、337、546 行附近均需同步。

- [ ] **Step 4: 补齐参数速查表与正文表格的缺项**

- [ ] **Step 5: 记录审计并验证**

```powershell
git status --short
git diff --stat -- "docs/config参数详解.md"
```

Expected: 只有该文档被改；宏集合比对缺项为 0。

---

### Task 6: 校准 `docs/workflow-logic.md`

**Files:**
- Modify: `docs/workflow-logic.md`
- Create: `.superpowers/audit/2026-11-10-workflow-audit.md`

**Interfaces:**
- Consumes: 全部固件事实
- Produces: 审计行 `DOC-WORKFLOW-*`

- [ ] **Step 1: 完整读取文档（约 890 行），按子系统抽取断言**

- [ ] **Step 2: 逐节比对启动流程、主循环、传感器、滤波、电机、扫描、通信、显示、命令协议、状态机、时序、异常、附录 A/B**

- [ ] **Step 3: 修订**

已知起点（须回代码确认）：附录 A 第 849 行附近 `MOTOR_PROBE_STALL_CURRENT_MA` 写 150，代码为 80。另需确认“提离守卫（lift-off guard）”相关流程是否仍在文中，而代码已在提交 `0a12c84` 移除。

- [ ] **Step 4: 补齐附录 A 宏表与附录 B 文件依赖表**

附录 B 的文件清单必须与 `src/` 实际文件一一对应。

- [ ] **Step 5: 记录审计并验证**

```powershell
git status --short
git diff --stat -- "docs/workflow-logic.md"
```

---

### Task 7: 校准 `docs/项目工作流程.md`

**Files:**
- Modify: `docs/项目工作流程.md`
- Create: `.superpowers/audit/2026-11-10-flow-audit.md`

**Interfaces:**
- Consumes: 全部固件事实 + `F-PROTO-HOST-*`
- Produces: 审计行 `DOC-FLOW-*`

- [ ] **Step 1: 完整读取文档，抽取上电顺序、操作步骤、扫描时序、命令、性能参数**

- [ ] **Step 2: 按 `setup()` 与主循环实际顺序核对上电流程**

- [ ] **Step 3: 修订**

重点核查：缺陷标记是否仍被描述为操作步骤（提交 `f974cd1` 已移除）、提离动作是否仍存在（`0a12c84`）、扫描起点 Y 与 Y 范围（`d2bc342`）。

- [ ] **Step 4: 记录审计并验证**

```powershell
git status --short
git diff --stat -- "docs/项目工作流程.md"
```

---

### Task 8: 校准 `docs/上位机使用指南.md`

**Files:**
- Modify: `docs/上位机使用指南.md`
- Create: `.superpowers/audit/2026-11-10-guide-audit.md`

**Interfaces:**
- Consumes: `F-HOST-UI-*`、`F-HOST-MODEL-*`、`F-BASELINE-*`、`F-FUSION-*`、`F-BUTTERFLY-*`、`F-3D-*`、`F-AI-*`、`F-PROTO-HOST-*`、`F-BUILD-HOST-*`、`F-LOG-*`
- Produces: 审计行 `DOC-GUIDE-*`

- [ ] **Step 1: 完整读取文档，抽取界面、控件、默认值、操作步骤、导出格式、打包命令**

- [ ] **Step 2: 逐节比对**

- [ ] **Step 3: 修订**

已知起点（须回代码确认）：
- 第 541 行称 `CUPEC_Controller.spec` 的 `hiddenimports` “未含 OpenGL”，而 `host_app/CUPEC_Controller.spec` 与 `build_exe.py` 均含 `OpenGL`。
- 第 537–573 行项目结构树缺 `app/panels/fusion_butterfly.py`、`app/models/fusion_butterfly.py`、`app/utils/log_buffer.py`；按“所有列举清单补齐”逐个与 `host_app/` 实际文件比对。
- 检查蝶形图 Tab、运行日志面板、窗口 1280×720 与浅色主题、串口描述显示是否已写入文档。

- [ ] **Step 4: 记录审计并验证**

```powershell
git status --short
git diff --stat -- "docs/上位机使用指南.md"
```

---

### Task 9: 校准 `docs/基线校正原理.md`

**Files:**
- Modify: `docs/基线校正原理.md`
- Create: `.superpowers/audit/2026-11-10-baseline-audit.md`

**Interfaces:**
- Consumes: `F-BASELINE-*`、`F-HOST-MODEL-*`
- Produces: 审计行 `DOC-BASELINE-*`

- [ ] **Step 1: 完整读取文档，抽取公式、阶数、迭代权重、调用方式、效果数字**

- [ ] **Step 2: 逐条对照 `host_app/app/models/baseline.py` 的实现与调用点**

重点：多项式阶数默认值、鲁棒迭代的权重函数与停止条件、2D 曲面与 1D 逐行两条路径的实际调用状态（若某函数全仓无调用，标 `UNIMPL` 并改写为“未使用/未接入”）。

- [ ] **Step 3: 修订并记录审计**

- [ ] **Step 4: 验证**

```powershell
git status --short
git diff --stat -- "docs/基线校正原理.md"
```

---

### Task 10: 固件注释校准（`src/`）

**Files:**
- Modify: `src/*.h`、`src/*.cpp`（按需）
- Create: `.superpowers/audit/2026-11-10-cmt-fw-audit.md`

**Interfaces:**
- Consumes: 全部固件事实
- Produces: 审计行 `CMT-FW-*`；修改后的源文件必须通过 `check_c_comments.py`

- [ ] **Step 1: 逐个文件读取注释与代码，列出过期/矛盾/已删除行为的注释**

- [ ] **Step 2: 纠正已有注释**

重点：文件头职责、状态机流程、单位与取值范围、已被移除的提离守卫与缺陷标记、已改动的阈值。

- [ ] **Step 3: 为缺文件头的文件补 1–3 行文件头**

已知缺文件头：`button.h`、`button.cpp`、`filter.h`、`filter.cpp`、`display.h`、`display.cpp`、`sensor.h`、`sensor.cpp`、`wifi_server.h`、`wifi_server.cpp`、`config.h`、`config_secrets.h.example`（以实际检查为准）。文件头只写职责 + 关键约束，不写空话。

- [ ] **Step 4: 机械校验**

```powershell
$root = "c:\Users\Yaopyr\Documents\Code\Projects\CUPEC_2026\Code_2.1"
$b = "$root\.superpowers\audit\2026-11-10-before"
python "$root\.superpowers\audit\check_c_comments.py" --before $b --after $root (Get-ChildItem "$root\src" -Recurse -File -Include *.h,*.cpp | ForEach-Object { $_.FullName.Substring($root.Length+1) })
```

Expected: 全部 `OK`，退出码 0。

- [ ] **Step 5: 记录审计并交付**

返回改动文件数、新增文件头数、删除的过期注释条数。

---

### Task 11: 上位机注释校准（`host_app/app`、`main.py`、`build_exe.py`）

**Files:**
- Modify: `host_app/main.py`、`host_app/build_exe.py`、`host_app/app/**/*.py`
- Create: `.superpowers/audit/2026-11-10-cmt-host-audit.md`

**Interfaces:**
- Consumes: `F-HOST-UI-*`、`F-HOST-MODEL-*`、`F-BASELINE-*`、`F-FUSION-*`、`F-BUTTERFLY-*`、`F-3D-*`、`F-AI-*`、`F-PROTO-HOST-*`、`F-LOG-*`
- Produces: 审计行 `CMT-HOST-*`；修改后的文件必须通过 `check_py_ast.py`

- [ ] **Step 1: 逐个模块读取 docstring 与注释，列出过期内容**

重点：已删除的缺陷标记逻辑、旧版蝶形模型（`fusion_butterfly.py` 有 v1/v2 两套痕迹）、3D 默认视图、日志缓冲、串口描述。

- [ ] **Step 2: 纠正已有 docstring 与注释**

- [ ] **Step 3: 为缺模块 docstring 的文件补 1–3 行**

已知缺模块 docstring：`main_window.py`、`communication/base.py`、`serial_comm.py`、`wifi_comm.py`、`models/data_store.py`、`panels/analysis_panel.py`、`control_panel.py`、`heatmap_panel.py`、`utils/logger.py`、`protocol.py` 等（以实际检查为准）。`__init__.py` 空文件不加。

- [ ] **Step 4: 机械校验**

```powershell
$root = "c:\Users\Yaopyr\Documents\Code\Projects\CUPEC_2026\Code_2.1"
$b = "$root\.superpowers\audit\2026-11-10-before"
python "$root\.superpowers\audit\check_py_ast.py" --before $b --after $root "host_app\main.py" "host_app\build_exe.py" (Get-ChildItem "$root\host_app\app" -Recurse -File -Filter *.py | ForEach-Object { $_.FullName.Substring($root.Length+1) })
```

Expected: 全部 `OK`。

- [ ] **Step 5: 记录审计并交付**

返回改动文件数、新增 docstring 数、删除的过期注释条数。

---

### Task 12: 测试与构建配置注释校准

**Files:**
- Modify: `host_app/tests/*.py`（仅纠正已有 docstring）、`platformio.ini`、`host_app/CUPEC_Controller.spec`、`host_app/config.json.example`、`include/README`、`lib/README`、`test/README`
- Create: `.superpowers/audit/2026-11-10-cmt-build-audit.md`

**Interfaces:**
- Consumes: `F-TEST-*`、`F-BUILD-FW-*`、`F-BUILD-HOST-*`
- Produces: 审计行 `CMT-TEST-*`、`CMT-BUILD-*`

- [ ] **Step 1: 校正测试文件 docstring**

只改与断言不符的 docstring；不新增文件头。重点：已删除的缺陷标记测试、蝶形 v2 测试、窗口尺寸测试。

- [ ] **Step 2: 校正构建配置注释**

`platformio.ini` 的注释需与实际 flag 一致（Flash 16MB、PSRAM、分区、USB CDC）；`host_app/CUPEC_Controller.spec` 的注释需与 `hiddenimports` 实际内容一致；`config.json.example` 无注释，确认无需改动。

- [ ] **Step 3: 校验**

```powershell
$root = "c:\Users\Yaopyr\Documents\Code\Projects\CUPEC_2026\Code_2.1"
$b = "$root\.superpowers\audit\2026-11-10-before"
python "$root\.superpowers\audit\check_py_ast.py" --before $b --after $root (Get-ChildItem "$root\host_app\tests" -Recurse -File -Filter *.py | ForEach-Object { $_.FullName.Substring($root.Length+1) })
python "$root\.superpowers\audit\check_cfg_comments.py" --before $b --after $root "platformio.ini" "host_app\CUPEC_Controller.spec" "host_app\config.json.example"
python -m pytest host_app/tests -q
```

Expected: 脚本全 `OK`；pytest **130 passed**。

---

### Task 13: 全局复核与交付

**Files:**
- Read: 全部改动
- Create: `.superpowers/audit/2026-11-10-doc-audit.md`（合并 9 个分单元审计文件）

**Interfaces:**
- Consumes: Task 1–12 的全部产出
- Produces: 最终审计清单 + 交付摘要

- [ ] **Step 1: 范围检查**

```powershell
git status --short
```

Expected: 只出现范围内文件；无 `docs/superpowers/**`、`.superpowers/**`、厂商文档、PDF、根目录 `.spec` 改动。

- [ ] **Step 2: 全量机械校验**

对全部快照文件跑四个脚本（`.md` 除外），Expected: 全部 `OK`。

- [ ] **Step 3: 行尾与编码校验**

对全部改动文件跑 `check_eol.py`，Expected: 无 `EOL-DRIFT`。

- [ ] **Step 4: 测试与编译**

```powershell
python -m pytest host_app/tests -q
python -m platformio run
```

Expected: `130 passed`；固件 `SUCCESS`。

- [ ] **Step 5: 交叉一致性**

用 grep 抽查同一事实的多处表述（对刀阈值、采样节拍、扫描阶段数、CSV 列、窗口尺寸、串口参数），确认全仓库口径一致。

- [ ] **Step 6: 清单穷尽性**

逐篇复核列举清单：README 命令表/硬件表/参数表、config 文档宏表、workflow 附录 A/B、指南目录树/控件清单、基线文档调用清单。

- [ ] **Step 7: 合并审计并写交付摘要**

合并为 `2026-11-10-doc-audit.md`，末尾附：
- 改动文件清单与增删行数；
- `FIXED / KEPT / UNVERIFIABLE / UNIMPL` 计数；
- “疑似代码问题”清单（按代码改了文档、但代码行为可疑的条目）；
- “无法验证”清单。

- [ ] **Step 8: 不提交**

确认 `git log -1` 未产生新提交；改动留在工作区。
