# 文档同步到离线智能体版本 — 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Update the non-historical docs to describe the 5-page offline-agent version, the new report folder rules, and the current packaging behavior.

**Architecture:** Three files, five focused edits. No code changes. Historical `docs/superpowers/plans|specs` and README version history stay untouched.

**Tech Stack:** Markdown, Git (CRLF working tree), grep verification.

**Spec:** `docs/superpowers/specs/2026-11-12-doc-sync-offline-agent-design.md`

## Global Constraints

- Do not modify code, tests, historical plans/specs, or README's v2026.11.11/v2026.11.12 history.
- Use exact text replacement; do not reflow untouched paragraphs.
- Keep `docs/上位机使用指南.md` section numbering: new section is 8.6, before `## 九、主题与外观`.
- All behavior statements must match `host_app/app/panels/agent_analysis.py` and `app/utils/docx_preview.py`.
- Report search rule to document: exe dir → parent → project root, nearest `ai/` wins, cwd not searched.

## Review Focus

1. **No stale AI references:** after the edits, grep outside historical docs must not find 纸飞机/AI 助手/ai_chat/四页导航 except the README version-history line.
2. **Report search accuracy:** 8.6 must say nearest `ai/`, no cwd search, one non-temp DOCX.
3. **CSV is a gate only:** 8.6 must not claim the imported CSV generates the report.
4. **Packaging accuracy:** 10.3 must say `app` only, `ai/` external, and mention the new build-root/PATH behavior.
5. **History untouched:** `docs/superpowers/plans|specs` and README version history unchanged.

---

### Task 1: Guide 8.2 and new 8.6

**Files:**
- Modify: `docs/上位机使用指南.md` (8.2 bullet at line 296; insert 8.6 before `## 九、主题与外观`)

- [ ] **Step 1: Replace the paper-plane bullet in 8.2**

Delete the line beginning `- 页面左下角的**纸飞机悬浮球**...` and replace it with:

```markdown
- AI 相关功能已移到左侧导航的「**智能体分析**」页，见 8.6；本页不再提供悬浮聊天或一键分析。
```

- [ ] **Step 2: Insert 8.6 before `## 九、主题与外观`**

Insert:

```markdown
### 8.6 智能体分析页

左侧导航第 5 页「**智能体分析**」，位于「融合分析」和「设置」之间。它是**完全离线**的预置实验报告页，不调用在线模型，也不需要 API Key。

**页面形态**

- 初始气泡显示「智能体已就绪」。
- 顶部只有「**导入数据**」和「**实验报告**」两个按钮；没有输入框、发送按钮或「一键分析」。
- 导入的 CSV 只作为生成报告前的门禁，**不参与报告内容**；报告是 `ai/` 目录中的预置 DOCX。

**使用流程**

1. 点「**导入数据**」，选择本应用导出的 CSV；文件必须包含 X、Y、BZ 三列且至少 2 行，否则会弹出错误气泡。
2. 导入成功后「**实验报告**」按钮才可用；页面不显示文件名、行数或列数。
3. 点「**实验报告**」，页面显示约 6 秒的「正在整理实验数据并生成报告…」动画，然后渲染 DOCX 的正文、表格和图片。
4. 点报告卡片上的「**导出报告副本**」复制原 DOCX，默认文件名为 `{原名}_副本_YYYYMMDD.docx`；原报告不会被修改。

**报告目录**

- 预制报告放在 `ai/` 文件夹，文件夹中只能有一个非临时 DOCX。
- 程序按 **exe 所在目录 → 上级目录 → 项目根目录** 的顺序查找，取最近的一个 `ai/`；**不搜索当前工作目录**。
- 缺失时提示「未找到预制实验报告。请将唯一的 DOCX 文件放入程序目录下的 ai 文件夹。」
- 同一 `ai/` 中有多个 DOCX 时提示「ai 文件夹中发现多个 DOCX：…。请只保留一个报告文件。」

> 设置页的 AI 配置外观仍保留，但本页不会读取或使用它；离线报告与在线模型无关。
```

- [ ] **Step 3: Verify section placement and stale text**

```bash
grep -n "8.6 智能体分析页\|## 九、主题与外观" docs/上位机使用指南.md
grep -n "纸飞机悬浮球" docs/上位机使用指南.md || true
```

Expected: 8.6 appears before 九; no 纸飞机悬浮球 line remains.

---

### Task 2: Guide 1.1, 10.1, 10.3, 10.4

**Files:**
- Modify: `docs/上位机使用指南.md`

- [ ] **Step 1: Update 1.1**

After `直接运行 host_app/dist/CUPEC_Controller.exe，无需安装任何依赖。`, add:

```markdown
> 智能体分析页读取外置的 `ai/` 预制报告：请把 `ai/` 放在 exe 同级（或上一级/项目根），否则该页会提示未找到报告。
```

- [ ] **Step 2: Update 10.1 project structure**

- Change `main_window.py` comment to `主窗口：FluentWindow 五页导航（测量 / 数据分析 / 融合 / 智能体分析 / 设置置于底部）...`.
- Remove the `纸飞机.png` line.
- Remove the `CUPEC_Controller.spec` line, or replace it with `build_exe.py` already listed; do not leave a tracked-looking spec line.
- Remove `ai_chat.py`; add:
  ```text
  │   │   ├── agent_analysis.py  # 智能体分析页（离线预置 DOCX 预览/导出）
  ```
  and under utils:
  ```text
  │       ├── docx_preview.py    # 无第三方依赖的 DOCX 文本/表格/图片预览
  ```
- Add `test_offline_agent.py` to the tests list.
- Add a note after the tree:
  ```markdown
  > 仓库根的 `ai/` 存放预制实验报告；`CUPEC_Controller.spec` 和 `build/`、`dist/` 一样是 PyInstaller 生成物，已被 gitignore。
  ```

- [ ] **Step 3: Update 10.3 packaging**

- Output line: `# 输出: host_app/dist/CUPEC_Controller.exe`.
- Data bullet: `打包数据：app 目录`（delete `+ 纸飞机.png`).
- Add bullets:
  ```markdown
  - `ai/` 预制报告**不会**打进 exe；分发时把 `ai/` 放在 exe 同级（或上一级/项目根）。
  - 可用 `CUPEC_BUILD_ROOT` / `CUPEC_DIST_ROOT` 覆盖 build/dist 目录；脚本会在导入 PyInstaller 前过滤 PATH 中名称含 `codex-runtimes` 的项，避免同名 ICU/UCRT DLL 冲突。
  ```
- Update the dist note: `dist/` 除 exe 外还可放 `ai/` 报告目录。

- [ ] **Step 4: Update 10.4 AI configuration**

Change the opening sentence to say the settings page and `config.json` are retained, but the offline agent page does not read them or make network requests. Keep the key table and read-priority paragraph. Add one sentence:

```markdown
当前版本的「智能体分析」页完全离线：它不读取 `config.json`、不调用 `ai_manager.stream_chat()`；这些配置只影响设置页的保存行为，不影响预置报告的预览与导出。
```

- [ ] **Step 5: Verify**

```bash
grep -n "五页导航\|纸飞机.png\|ai_chat.py\|app 目录 + 纸飞机.png" docs/上位机使用指南.md || true
grep -n "CUPEC_BUILD_ROOT\|ai/ 预制报告" docs/上位机使用指南.md
```

Expected: no stale `纸飞机.png` / `ai_chat.py` / `app 目录 + 纸飞机.png`; the new packaging bullets exist.

---

### Task 3: Project workflow and README

**Files:**
- Modify: `docs/项目工作流程.md` (panel table)
- Modify: `README.md` (build section)

- [ ] **Step 1: Update the panel table**

In `docs/项目工作流程.md`, change the 数据分析页 row's `；AI 助手` to `；AI 相关功能见智能体分析页`. Add a new row:

```markdown
| **智能体分析页** | 导入 CSV 后预览/导出 `ai/` 中的预置 DOCX 实验报告（离线，不调用 AI） |
```

- [ ] **Step 2: Add the README build note**

After the `# 输出: host_app/dist/CUPEC_Controller.exe` block, add:

```markdown
> `ai/` 预制报告不会打进 exe；分发时把 `ai/` 放在 exe 同级（或上一级/项目根），否则智能体分析页会提示未找到报告。
```

- [ ] **Step 3: Verify**

```bash
grep -n "AI 助手" docs/项目工作流程.md || true
grep -n "智能体分析页\|ai/ 预制报告" docs/项目工作流程.md README.md
```

Expected: no `AI 助手` in the workflow panel table; both new lines present.

---

### Task 4: Final verification and commit

- [ ] **Step 1: Stale-reference sweep**

```bash
grep -rn "纸飞机\|AI 助手\|ai_chat\|四页导航" README.md docs --include=*.md | grep -v docs/superpowers
```

Expected: only `README.md`'s version-history line `移除数据分析页旧悬浮 AI 助手` remains.

- [ ] **Step 2: Diff review**

```bash
git diff --check
git diff --stat
```

Expected: no whitespace errors; three content files plus the design/plan docs.

- [ ] **Step 3: Optional regression run**

```bash
cd host_app
QT_QPA_PLATFORM=offscreen ../.venv/Scripts/python.exe -m pytest tests -q -p no:cacheprovider
```

Expected: 139 passed (docs-only change; run if cheap).

- [ ] **Step 4: Commit**

```bash
cd "C:/Users/16866/Documents/CUPEC_2026"
git add docs/上位机使用指南.md docs/项目工作流程.md README.md docs/superpowers/specs/2026-11-12-doc-sync-offline-agent-design.md docs/superpowers/plans/2026-11-12-doc-sync-offline-agent.md
git commit -m "docs: sync non-historical docs with offline agent version"
```

Do not push unless the user asks.
