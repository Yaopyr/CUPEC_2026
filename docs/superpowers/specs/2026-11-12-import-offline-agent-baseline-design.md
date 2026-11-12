# 采用 CUPEC_2026-main 为新版并调整融合标签顺序 — 设计

日期：2026-11-12
状态：已批准
方案：方案二（1 个设计文档提交 + 6 个按主题拆分的实现提交）
范围：把 `CUPEC_2026-main` 的源码状态导入本仓库 `main`，删除在线悬浮助手，接入离线智能体页，调整融合分析标签顺序，并推送 `origin/main`

---

## 1. 意图与背景

- **A** = `C:\Users\16866\Documents\CUPEC_2026-main`：无 `.git`，文本统一 LF，是 2026-11-11/12 的完整开发工作树；README 自述 v2026.11.12。
- **B** = `C:\Users\16866\Documents\CUPEC_2026`：git 仓库，`main@a49fdf4`，工作树 clean，`origin` 为 `https://github.com/Yaopyr/CUPEC_2026`，远端 main 同样是 `a49fdf4`。
- 对比结论：A = B@a49fdf4 的公共内容 + **9 个受跟踪源码差异** + **3 个新源码/测试文件** + `ai/` 资产 + 构建产物。核心分叉是 A 的**离线“智能体分析”导航页**替换 B 的**在线纸飞机悬浮助手**。
- 用户决定：**以 A 为新版继续**，把 A 整理进 B 的 `main` 并推送云端；融合分析页标签顺序改为 **蝶形图 → 融合后 3D 模型 → 通道对比 → 融合总览**。

## 2. 目标

1. `main` 的工作树等于 A 的源码状态（排除构建产物），外加本设计的标签顺序调整。
2. 保留 B 独有的开发环境文件：`src/config_secrets.h`、`.pio/`、`.venv/`、被忽略的 `.vscode` 配置。
3. `ai/` 预制报告入库，保证干净 clone 下智能体页可用。
4. 删除已被替换的 `host_app/app/panels/ai_chat.py`（历史可恢复）。
5. 标签顺序、测试断言、README 与使用指南的序号三者一致。
6. 迁移后测试通过；推送 `origin/main` 并核对远端 HEAD。

## 3. 非目标与反目标

**非目标**

1. 不修复 A 使用指南中已陈旧的 AI 助手章节（仍描述纸飞机；本次只改融合标签相关段落）。
2. 不清理 `ai_manager.py` 的在线半区死代码，不删除孤儿 `host_app/纸飞机.png`，不重写 `ai/` 报告。
3. 不改固件、`platformio.ini`、`compile_commands.json`、`.pio/`。
4. 不重建 exe，不提交 `build/`、`dist/`、`.venv/`、`*.spec`、`__pycache__/`。
5. 不改写历史记录：`docs/superpowers/plans/`、`docs/superpowers/specs/` 中既有文件。

**反目标（即使做完也算失败）**

1. 把 A 的 `.venv/build/dist/exe/spec/__pycache__` 带进仓库。
2. 丢失 `src/config_secrets.h` 或覆盖 B 的任何被忽略文件。
3. force push、改写远端历史，或在 `origin/main` 已前进时强推。
4. 只改 UI 而不改测试和文档序号。
5. 让任何一个中间提交处于无法 import 的状态。

## 4. 约束

### 4.1 行尾与编码

- A 为 LF，B 工作树为 CRLF，`core.autocrlf=true`，无 `.gitattributes`。
- 复制 A 的文件后由 `git add` 归一化。每个提交后检查 `git diff --cached --stat`；若出现整文件 EOL churn，改用 CRLF 副本或 `git add --renormalize` 后重查。
- UTF-8；保留中文文件名 `ai/CUPEC_2026_20261109_磁场扫描实验报告.docx`。

### 4.2 远端

- 推送前执行 `git fetch origin` 与 `git ls-remote origin main`；若远端 main 不再是 `a49fdf4`，停止并报告，不 force。
- 只推 `main`，不推 stash、不推其它本地分支。

### 4.3 测试环境

- B 根 `.venv`（Python 3.14.7）可运行；**缺 pytest**。
- 验证前用 `uv pip install pytest --python .venv/Scripts/python.exe`（或 `python -m pip install pytest`）装入该 venv；不入库、不改 `requirements.txt`。
- Qt 测试使用 `QT_QPA_PLATFORM=offscreen`。

### 4.4 二进制资产

- `ai/` 的 4 MB DOCX 入库是接受的代价；不使用 Git LFS。

## 5. 方案比较

**方案一：单次快照导入（2 个提交）**
一个提交导入 A 的全部迁移内容，第二个提交调整标签顺序。优点是快、最终树容易与 A 逐字节核对；缺点是一个提交混合 AI 路线切换和四组修复，历史不可 bisect。

**方案二：按主题拆分（选中）**
1 个设计文档提交 + 6 个实现提交。优点是每个提交自洽、可 bisect、与仓库现有历史风格一致，标签改动独立可回滚；缺点步骤多。通过把 GL 释放放在 AI 切换之前，`main_window.py` 每一步都能保持可运行，**不需要拆 hunk**。

用户选择方案二。

## 6. 迁移清单

### 6.1 从 A 取用的文件

| 类别 | 文件 |
|---|---|
| 修改（受跟踪） | `README.md`、`host_app/app/main_window.py`、`host_app/app/panels/control_panel.py`、`host_app/app/panels/fusion_3d.py`、`host_app/app/panels/fusion_panel.py`、`host_app/app/utils/logger.py`、`host_app/build_exe.py`、`host_app/tests/conftest.py`、`host_app/tests/test_control_panel_defaults.py` |
| 新增（源码/测试） | `host_app/app/panels/agent_analysis.py`、`host_app/app/utils/docx_preview.py`、`host_app/tests/test_offline_agent.py` |
| 新增（资产） | `ai/CUPEC_2026_20261109_磁场扫描实验报告.docx`、`ai/使用说明.txt` |
| 删除 | `host_app/app/panels/ai_chat.py` |

`host_app/CUPEC_Controller.spec` **不取用**：它是被忽略的生成物，A 版本写死 `F:/CUPEC_2026-main(2)/...`。B 本地已有的同名 spec 保持原样。

### 6.2 明确排除（不复制）

`.git/`、`.venv/`、`host_app/.venv/`、`.pio/`、`build/`、`host_app/build/`、`dist/`、`host_app/dist/`、`__pycache__/`、`.trae/`、`.vscode/`、根 `CUPEC_Controller.exe`。

### 6.3 明确保留（B 独有）

`src/config_secrets.h`、`.pio/`、`.venv/`、`.vscode/launch.json`、`.vscode/c_cpp_properties.json`、根 `CUPEC_Controller.spec`。这些均为 gitignored，不进入任何提交。

## 7. 提交计划

### Commit 0 — 设计文档

`docs: add design for adopting offline agent version`

- 新增 `docs/superpowers/specs/2026-11-12-import-offline-agent-baseline-design.md`。

### Commit 1 — 融合 GL 退出释放

`fix: release fusion OpenGL view before app exit`

- `host_app/app/panels/fusion_3d.py`：取 A 的 `Fusion3DView.shutdown()`。
- `host_app/app/panels/fusion_panel.py`：取 A 的 `FusionAnalysisInterface.shutdown()`。
- `host_app/app/main_window.py`：在 B 现有 `closeEvent` 中**只增加** `self._fusion.shutdown()`，保留 `_assistant.shutdown()`。
- 放在 AI 切换之前，保证该提交自身可运行。
- 验证：`python -m py_compile` 三个文件；`FusionAnalysisInterface` 离屏实例化并调用 `shutdown()` 不抛错。

### Commit 2 — 浅色模式输入框可见性

`fix: keep measurement inputs readable in light theme`

- `host_app/app/panels/control_panel.py`：取 A 版本（`ReadableDoubleSpinBox` + `_LIGHT_INPUT_STYLE` + `_apply_light_input_style`）。
- `host_app/tests/test_control_panel_defaults.py`：取 A 版本（新增 `test_numeric_editors_keep_visible_width`）。
- `host_app/tests/conftest.py`：取 A 版本（session 结束关闭 top-level widget）；在提交正文中说明这是测试清理，不是 UI 逻辑。
- 验证：离屏实例化 `ControlPanel`，断言 `_scan_spins` 的内部 `QLineEdit` 宽度 > 30；`pytest` 该文件通过。

### Commit 3 — 日志容错

`fix: make file logging resilient to unwritable log directory`

- `host_app/app/utils/logger.py`：取 A 版本（`CUPEC_LOG_DIR` 覆盖、`try/except OSError`、`propagate=False`）。
- 验证：`CUPEC_LOG_DIR` 指向不可写路径时 import `app.utils.logger` 不抛错。

### Commit 4 — 构建脚本可重定位

`build: make PyInstaller output relocatable and sanitize PATH`

- `host_app/build_exe.py`：取 A 的 PATH 过滤（`codex-runtimes`）、`CUPEC_BUILD_ROOT/CUPEC_DIST_ROOT`、`--specpath/--workpath/--distpath`；**暂时保留** `--add-data 纸飞机.png`，因为此提交中 `ai_chat.py` 仍存在。
- 验证：`python -m py_compile host_app/build_exe.py`；不实际打包。

### Commit 5 — AI 路线切换到离线智能体

`feat: switch host app AI to offline agent analysis`

- 删除 `host_app/app/panels/ai_chat.py`。
- 新增 `host_app/app/panels/agent_analysis.py`、`host_app/app/utils/docx_preview.py`、`host_app/tests/test_offline_agent.py`、`ai/` 两个文件。
- `host_app/app/main_window.py`：取 A 版本（5 页导航、`AgentAnalysisInterface`、移除 `FloatingAssistant`/`resizeEvent`、`closeEvent` 调 `_agent_analysis.shutdown()` 与 `_fusion.shutdown()`）。
- `README.md`：取 A 版本（第 7 章、第 323 行改为“智能体分析”）。
- `host_app/build_exe.py`：移除 `--add-data 纸飞机.png`（此时已无消费者）。
- **我的决定**：顺手把 README 目录补上第 7 章一行（A 的目录只列到第 6 章）；这是本次新增章节的直接配套，若不需要可去掉。
- 验证：`python -c "import app.panels.agent_analysis, app.utils.docx_preview"`（在 `host_app/` 下、离屏）；`pytest host_app/tests/test_offline_agent.py -q` 通过；确认 `ai/` 只有一个非临时 DOCX。

### Commit 6 — 融合标签顺序

`feat: reorder fusion analysis tabs`

- `host_app/app/panels/fusion_panel.py`：
  - `_create_tabs` 按 **蝶形图 → 融合后 3D 模型 → 通道对比 → 融合总览** 创建/添加。`_create_overview_tab()` 与 `_create_compare_tab()` 不依赖 `_view3d`/`_butterfly`，重排构造顺序安全。
  - 模块 docstring 第 3 行的 Tab 列表同步。
  - 默认页随 index 0 变为「蝶形图」（用户要求的顺序带来的结果）。
- `host_app/tests/test_fusion_panel_integration.py`：
  - `test_fusion_panel_has_3d_tab`：断言 `0=蝶形图`、`1=融合后 3D 模型`、`2=通道对比`、`3=融合总览`（测试名可保留或改为 `test_fusion_panel_tab_order`）。
  - `test_four_tabs_include_butterfly`：断言 `tabText(0) == "蝶形图"`。
- `README.md:319`：`第三个 Tab` → `第二个 Tab`。
- `docs/上位机使用指南.md`：
  - 8.3 的四个 Tab 列表按新顺序重排，并改序号：蝶形图（第一个）、融合后 3D 模型（第二个）、通道对比（第三个）、融合总览（第四个）。
  - 8.4 第 344 行 `第三个 Tab` → `第二个 Tab`。
  - 8.5 第 478 行 `第四个 Tab` → `第一个 Tab`。
- 不改写 `docs/superpowers/plans|specs` 中的历史序号。
- 验证：`pytest host_app/tests/test_fusion_panel_integration.py -q`；离屏实例化 `FusionAnalysisInterface`，断言四个 `tabText` 依次正确。

## 8. 验证

1. **树一致性**：全部提交后，用 `diff -rq --strip-trailing-cr` 比对 B 与 A，排除 `.git`、`.venv`、`.pio`、`build`、`dist`、`__pycache__`、`.trae`、`.vscode`、A 的构建产物、B 独有的 `src/config_secrets.h` 与两份被忽略的 spec。预期只剩本次有意改动：`README.md`、`docs/上位机使用指南.md`、`host_app/app/panels/fusion_panel.py`、`host_app/tests/test_fusion_panel_integration.py`、新增设计文档。
2. **工作树**：`git status --short` 只显示被忽略文件（预期为空）。
3. **测试**：迁移前记录 B 的基线通过数；迁移后预期为基线 + 7（`test_offline_agent.py` 6 个 + 新增 1 个），全部通过。若 GL 测试跳过，记录 skip 数。
4. **导入冒烟**：`agent_analysis`、`docx_preview`、`main_window` 在离屏 Qt 下可 import。
5. **提交序列**：`git log --oneline origin/main..main` 应为 7 个提交（设计文档 + 6 个实现）。
6. **推送**：`git push origin main` 后，`git ls-remote origin main` 的 SHA 等于本地 `HEAD`。

## 9. 风险与处置

| 风险 | 处置 |
|---|---|
| 复制 A 的 LF 文件造成整文件 EOL churn | 每个提交检查 `git diff --cached --stat`；异常时用 CRLF 副本或 `--renormalize` |
| 根 `.venv` 缺 pytest 或无法联网安装 | 先试 `uv pip install pytest`；失败则退回 `py_compile` + 离屏 import + 标签断言脚本，并在交付说明中注明未跑完整 pytest |
| `origin/main` 已前进 | 推送前 `fetch`/`ls-remote` 检查；不一致时停止并报告，不 force |
| 4 MB DOCX 增大仓库 | 已接受；必要时后续改用 LFS，但不在本次范围 |
| 中间提交无法 import | 按 §7 的顺序执行；每个提交后做 `py_compile`/import 冒烟 |
| 误把构建产物加入暂存区 | 只用显式路径 `git add <file>`，禁止 `git add -A` |
| 覆盖 B 的被忽略文件 | 复制清单只含 §6.1；不复制 A 的 `.venv/build/dist/spec` |
| 推送权限/网络失败 | 保留本地 7 个提交，报告失败；不改写历史 |

## 10. 回滚

- 推送前：`git reset --hard a49fdf4` 可完全回到迁移前状态（设计文档提交也在 main 上，会一并回退）。
- 推送后：`git revert` 对应提交并推送 revert；不使用 `push --force`。

## 11. 交付物

1. `main` 上 7 个提交，已推送 `origin/main`。
2. A 的离线智能体分析与 `ai/` 预制报告在仓库中可用。
3. 更新后的标签顺序、测试与文档序号。
4. 迁移摘要：各提交 SHA、测试通过/跳过数、树一致性比对结果、远端 HEAD。

## 12. 留给执行者的决定

- 各提交正文的措辞与分行。
- 每个提交内部的暂存顺序。
- 是否把 `test_fusion_panel_has_3d_tab` 改名为 `test_fusion_panel_tab_order`。
- pytest 安装方式（uv 或 pip）与失败后的降级验证细节。
- 推送认证失败时的重试/报告方式。
