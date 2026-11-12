# Import Offline Agent Version and Reorder Fusion Tabs — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make this repository's `main` match the newer unversioned working tree at `C:\Users\16866\Documents\CUPEC_2026-main` (offline agent analysis UI), then reorder the fusion analysis tabs to 蝶形图 → 融合后 3D 模型 → 通道对比 → 融合总览, and push `origin/main`.

**Architecture:** Six sequential commits, each a self-contained slice of the source-state import. Exact files are copied from the A tree; generated artifacts, virtualenvs, and build outputs are never copied. The fusion GL teardown is committed before the AI switch so `main_window.py` stays runnable at every commit.

**Tech Stack:** Python 3.14.7 (root `.venv`), PyQt6 6.11, qfluentwidgets, pyqtgraph, pytest (installed only for verification), Git with `core.autocrlf=true`, Git Bash on Windows.

**Spec:** `docs/superpowers/specs/2026-11-12-import-offline-agent-baseline-design.md`

## Global Constraints

- **A** = `C:/Users/16866/Documents/CUPEC_2026-main` (no `.git`, LF, newer).
- **B** = `C:/Users/16866/Documents/CUPEC_2026` (git repo, CRLF working tree, `core.autocrlf=true`).
- Never copy A's `.venv/`, `host_app/.venv/`, `.pio/`, `build/`, `dist/`, `host_app/build/`, `host_app/dist/`, `__pycache__/`, root `CUPEC_Controller.exe`, or `*.spec`.
- Preserve B's `src/config_secrets.h`, `.pio/`, `.venv/`, `.vscode/launch.json`, `.vscode/c_cpp_properties.json`, root `CUPEC_Controller.spec`.
- Use explicit `git add <path>`; never `git add -A` or `git add .`.
- Do not force-push. If `origin/main` is not `a49fdf4` before pushing, stop and report.
- Track `ai/CUPEC_2026_20261109_磁场扫描实验报告.docx` (4 MB) as-is; no Git LFS.
- Test command from repo root: `cd host_app && QT_QPA_PLATFORM=offscreen ../.venv/Scripts/python.exe -m pytest tests -q`.
- Install pytest only into the local `.venv`; do not modify `requirements.txt`.
- If a copied file shows as a whole-file rewrite in `git diff --cached --stat`, the cause is EOL translation; re-add with `git add --renormalize <path>` and confirm only intended hunks remain.

## Review Focus

1. **Unwritable log directory:** the GUI must still start (or at least import) when `~/CUPEC_2026/logs` cannot be created; task 3 pins this with a real file-as-directory path.
2. **OpenGL unavailable at exit:** `FusionAnalysisInterface.shutdown()` must not raise when no GL view was ever created; task 1 pins this offscreen.
3. **Missing or multiple DOCX in `ai/`:** the offline page must report a clear error instead of crashing; task 5 runs the six tests that cover 0/1/many files.
4. **Line-ending churn:** every task checks `git diff --cached --stat`; task 7 compares the final tree against A with `--strip-trailing-cr`.
5. **Remote main moved:** task 1 records `origin/main`; task 7 rechecks and aborts instead of force-pushing.
6. **Tab index assumptions:** task 6 updates every `tabText(index)` assertion and verifies the default tab is 蝶形图.

---

### Task 1: Release the fusion OpenGL view before exit

**Files:**
- Modify: `host_app/app/panels/fusion_3d.py` (take A's `shutdown()`)
- Modify: `host_app/app/panels/fusion_panel.py` (take A's `shutdown()`)
- Modify: `host_app/app/main_window.py` (add one call in `closeEvent`)

**Interfaces:**
- Consumes: existing `Fusion3DView._clear_gl_scene()` and `_view`.
- Produces: `Fusion3DView.shutdown() -> None`; `FusionAnalysisInterface.shutdown() -> None`; `MainWindow.closeEvent` calls `self._fusion.shutdown()`.

- [ ] **Step 1: Preflight — install pytest, record the baseline, and record the remote**

```bash
cd "C:/Users/16866/Documents/CUPEC_2026"
./.venv/Scripts/python.exe -m pip install pytest
cd host_app
QT_QPA_PLATFORM=offscreen ../.venv/Scripts/python.exe -m pytest tests -q
cd ..
git fetch origin
git ls-remote origin main
```

Expected: pytest installs; baseline test count is recorded (some GL tests may skip); `git ls-remote origin main` prints `a49fdf4a11f9973e17966ca98191e709d599cf8f`. If the SHA differs, stop and report.

- [ ] **Step 2: Red check — `shutdown` does not exist yet**

```bash
cd "C:/Users/16866/Documents/CUPEC_2026/host_app"
QT_QPA_PLATFORM=offscreen ../.venv/Scripts/python.exe -c "from PyQt6.QtWidgets import QApplication; app=QApplication([]); from app.models.data_store import DataStore; from app.panels.fusion_panel import FusionAnalysisInterface; p=FusionAnalysisInterface(DataStore()); p.shutdown(); print('shutdown ok')"
```

Expected: `AttributeError: 'FusionAnalysisInterface' object has no attribute 'shutdown'`.

- [ ] **Step 3: Copy A's two fusion files**

```bash
cd "C:/Users/16866/Documents/CUPEC_2026"
cp "C:/Users/16866/Documents/CUPEC_2026-main/host_app/app/panels/fusion_3d.py" host_app/app/panels/fusion_3d.py
cp "C:/Users/16866/Documents/CUPEC_2026-main/host_app/app/panels/fusion_panel.py" host_app/app/panels/fusion_panel.py
```

- [ ] **Step 4: Add the fusion shutdown call to B's `closeEvent`**

In `host_app/app/main_window.py`, inside `closeEvent`, after the `if hasattr(self, "_assistant"): ...` block and before `if self._comm and self._comm.is_connected:`, insert:

```python
        self._fusion.shutdown()
```

Do not change any AI wiring in this task.

- [ ] **Step 5: Green check**

Run the Step 2 command again.

Expected: `shutdown ok`.

- [ ] **Step 6: Stage, inspect line counts, and commit**

```bash
git add host_app/app/panels/fusion_3d.py host_app/app/panels/fusion_panel.py host_app/app/main_window.py
git diff --cached --stat
git commit -m "fix: release fusion OpenGL view before app exit"
```

Expected: about 10 added lines in each fusion file and 1 added line in `main_window.py`; no whole-file rewrite.

---

### Task 2: Keep measurement inputs readable in light theme

**Files:**
- Modify: `host_app/app/panels/control_panel.py` (take A's version)
- Modify: `host_app/tests/test_control_panel_defaults.py` (take A's version)
- Modify: `host_app/tests/conftest.py` (take A's version)

**Interfaces:**
- Produces: `ReadableDoubleSpinBox` in `app.panels.control_panel`, aliased as `DoubleSpinBox`; every `ControlPanel._scan_spins` entry exposes `_fix_text_geometry()`.

- [ ] **Step 1: Copy the test and conftest first, then run the new test (red)**

```bash
cd "C:/Users/16866/Documents/CUPEC_2026"
cp "C:/Users/16866/Documents/CUPEC_2026-main/host_app/tests/test_control_panel_defaults.py" host_app/tests/test_control_panel_defaults.py
cp "C:/Users/16866/Documents/CUPEC_2026-main/host_app/tests/conftest.py" host_app/tests/conftest.py
cd host_app
QT_QPA_PLATFORM=offscreen ../.venv/Scripts/python.exe -m pytest tests/test_control_panel_defaults.py::test_numeric_editors_keep_visible_width -q
```

Expected: FAIL with `AttributeError` mentioning `_fix_text_geometry`.

- [ ] **Step 2: Copy A's control panel**

```bash
cd "C:/Users/16866/Documents/CUPEC_2026"
cp "C:/Users/16866/Documents/CUPEC_2026-main/host_app/app/panels/control_panel.py" host_app/app/panels/control_panel.py
```

- [ ] **Step 3: Green check and regression check**

```bash
cd host_app
QT_QPA_PLATFORM=offscreen ../.venv/Scripts/python.exe -m pytest tests/test_control_panel_defaults.py -q
```

Expected: all tests in the file pass, including `test_numeric_editors_keep_visible_width`.

- [ ] **Step 4: Commit**

```bash
cd "C:/Users/16866/Documents/CUPEC_2026"
git add host_app/app/panels/control_panel.py host_app/tests/test_control_panel_defaults.py host_app/tests/conftest.py
git diff --cached --stat
git commit -m "fix: keep measurement inputs readable in light theme"
```

The commit body should note that `conftest.py` only adds session-end widget cleanup.

---

### Task 3: Make file logging resilient to an unwritable directory

**Files:**
- Modify: `host_app/app/utils/logger.py` (take A's version)

**Interfaces:**
- Produces: module-level `LOG_DIR` honoring `CUPEC_LOG_DIR`; `setup_logger()` never raises `OSError` from the file handler.

- [ ] **Step 1: Red check — point `CUPEC_LOG_DIR` at a regular file**

```bash
cd "C:/Users/16866/Documents/CUPEC_2026/host_app"
tmp=$(mktemp)
CUPEC_LOG_DIR="$tmp" QT_QPA_PLATFORM=offscreen ../.venv/Scripts/python.exe -c "import app.utils.logger; print('logger ok')"
rm -f "$tmp"
```

Expected: FAIL with `FileExistsError` or another `OSError` from `Path.mkdir`.

- [ ] **Step 2: Copy A's logger**

```bash
cd "C:/Users/16866/Documents/CUPEC_2026"
cp "C:/Users/16866/Documents/CUPEC_2026-main/host_app/app/utils/logger.py" host_app/app/utils/logger.py
```

- [ ] **Step 3: Green check**

Repeat Step 1.

Expected: `logger ok`.

- [ ] **Step 4: Commit**

```bash
git add host_app/app/utils/logger.py
git diff --cached --stat
git commit -m "fix: make file logging resilient to unwritable log directory"
```

---

### Task 4: Make the PyInstaller output relocatable and sanitize PATH

**Files:**
- Modify: `host_app/build_exe.py` (take A's version, then temporarily re-add the paper-plane data line)

**Interfaces:**
- Produces: `CUPEC_BUILD_ROOT`/`CUPEC_DIST_ROOT` environment overrides; PATH entries containing `codex-runtimes` are removed before PyInstaller import.

- [ ] **Step 1: Copy A's build script**

```bash
cd "C:/Users/16866/Documents/CUPEC_2026"
cp "C:/Users/16866/Documents/CUPEC_2026-main/host_app/build_exe.py" host_app/build_exe.py
```

- [ ] **Step 2: Re-add the paper-plane data block (still needed by `ai_chat.py` at this commit)**

After the `f"{PROJECT_ROOT / 'app'};app",` entry and before the first `--hidden-import`, insert:

```python
        # AI 助手悬浮图标（运行时经 ai_manager.resource_path 解析）
        "--add-data",
        f"{PROJECT_ROOT / '纸飞机.png'};.",
```

- [ ] **Step 3: Verify syntax and presence of all three changes**

```bash
cd host_app
../.venv/Scripts/python.exe -m py_compile build_exe.py
grep -n "codex-runtimes\|CUPEC_BUILD_ROOT\|纸飞机.png" build_exe.py
```

Expected: `py_compile` exits 0; grep finds the PATH filter, the build-root variable, and the paper-plane line.

- [ ] **Step 4: Commit**

```bash
cd "C:/Users/16866/Documents/CUPEC_2026"
git add host_app/build_exe.py
git diff --cached --stat
git commit -m "build: make PyInstaller output relocatable and sanitize PATH"
```

---

### Task 5: Switch the host app AI to the offline agent analysis

**Files:**
- Create: `host_app/app/panels/agent_analysis.py`
- Create: `host_app/app/utils/docx_preview.py`
- Create: `host_app/tests/test_offline_agent.py`
- Create: `ai/CUPEC_2026_20261109_磁场扫描实验报告.docx`
- Create: `ai/使用说明.txt`
- Delete: `host_app/app/panels/ai_chat.py`
- Modify: `host_app/app/main_window.py` (take A's version)
- Modify: `README.md` (take A's version, then add the chapter-7 TOC entry)
- Modify: `host_app/build_exe.py` (remove the paper-plane data block)

**Interfaces:**
- Consumes: `FusionAnalysisInterface.shutdown()` from Task 1.
- Produces: `app.panels.agent_analysis.AgentAnalysisInterface` with `NAV_TITLE`, `shutdown()`; `app.utils.docx_preview.find_prepared_report()` and `extract_docx_preview()`; 5-page `MainWindow`.

- [ ] **Step 1: Copy the offline test first and run it (red)**

```bash
cd "C:/Users/16866/Documents/CUPEC_2026"
cp "C:/Users/16866/Documents/CUPEC_2026-main/host_app/tests/test_offline_agent.py" host_app/tests/test_offline_agent.py
cd host_app
QT_QPA_PLATFORM=offscreen ../.venv/Scripts/python.exe -m pytest tests/test_offline_agent.py -q
```

Expected: FAIL during collection with `ModuleNotFoundError: No module named 'app.panels.agent_analysis'`.

- [ ] **Step 2: Copy the new modules and report assets**

```bash
cd "C:/Users/16866/Documents/CUPEC_2026"
cp "C:/Users/16866/Documents/CUPEC_2026-main/host_app/app/panels/agent_analysis.py" host_app/app/panels/agent_analysis.py
cp "C:/Users/16866/Documents/CUPEC_2026-main/host_app/app/utils/docx_preview.py" host_app/app/utils/docx_preview.py
mkdir -p ai
cp "C:/Users/16866/Documents/CUPEC_2026-main/ai/CUPEC_2026_20261109_磁场扫描实验报告.docx" ai/
cp "C:/Users/16866/Documents/CUPEC_2026-main/ai/使用说明.txt" ai/
```

- [ ] **Step 3: Copy A's `main_window.py` and `README.md`; delete `ai_chat.py`**

```bash
cp "C:/Users/16866/Documents/CUPEC_2026-main/host_app/app/main_window.py" host_app/app/main_window.py
cp "C:/Users/16866/Documents/CUPEC_2026-main/README.md" README.md
git rm host_app/app/panels/ai_chat.py
```

- [ ] **Step 4: Remove the paper-plane data block from `build_exe.py`**

Delete exactly:

```python
        # AI 助手悬浮图标（运行时经 ai_manager.resource_path 解析）
        "--add-data",
        f"{PROJECT_ROOT / '纸飞机.png'};.",
```

- [ ] **Step 5: Add chapter 7 to the README table of contents**

After the line `6. [上位机操作故障排查](#6-上位机操作故障排查)`, add:

```markdown
7. [离线智能体分析与预制实验报告](#7-离线智能体分析与预制实验报告)
```

- [ ] **Step 6: Green check — imports, offline tests, and exactly one report**

```bash
cd host_app
QT_QPA_PLATFORM=offscreen ../.venv/Scripts/python.exe -c "import app.panels.agent_analysis, app.utils.docx_preview, app.main_window; print('imports ok')"
QT_QPA_PLATFORM=offscreen ../.venv/Scripts/python.exe -m pytest tests/test_offline_agent.py -q
cd ..
find ai -maxdepth 1 -type f -name "*.docx" ! -name "~\$*" | wc -l
```

Expected: `imports ok`; 6 offline tests pass; the DOCX count prints `1`.

- [ ] **Step 7: Commit**

```bash
git add host_app/app/panels/agent_analysis.py host_app/app/utils/docx_preview.py host_app/tests/test_offline_agent.py ai/CUPEC_2026_20261109_磁场扫描实验报告.docx ai/使用说明.txt host_app/app/main_window.py README.md host_app/build_exe.py
git diff --cached --stat
git commit -m "feat: switch host app AI to offline agent analysis"
```

Expected: 1 deletion (`ai_chat.py`), 5 additions, and modifications to `main_window.py`, `README.md`, `build_exe.py`.

---

### Task 6: Reorder the fusion analysis tabs

**Files:**
- Modify: `host_app/app/panels/fusion_panel.py`
- Modify: `host_app/tests/test_fusion_panel_integration.py`
- Modify: `README.md:319`
- Modify: `docs/上位机使用指南.md` (8.3 list, 8.4 line 344, 8.5 line 478)

**Interfaces:**
- Produces: tab order `0=蝶形图`, `1=融合后 3D 模型`, `2=通道对比`, `3=融合总览`; default tab is 蝶形图.

- [ ] **Step 1: Update the test assertions first and run them (red)**

In `host_app/tests/test_fusion_panel_integration.py`, change the assertions in `test_fusion_panel_has_3d_tab` to:

```python
    assert panel._tabs.tabText(0) == "蝶形图"
    assert panel._tabs.tabText(1) == "融合后 3D 模型"
    assert panel._tabs.tabText(2) == "通道对比"
    assert panel._tabs.tabText(3) == "融合总览"
```

Keep the `count() == 4`, `hasattr(panel, "_view3d")`, and `is_gl_available() is False` assertions. In `test_four_tabs_include_butterfly`, change `tabText(3)` to `tabText(0)`.

```bash
cd "C:/Users/16866/Documents/CUPEC_2026/host_app"
QT_QPA_PLATFORM=offscreen ../.venv/Scripts/python.exe -m pytest tests/test_fusion_panel_integration.py -q
```

Expected: FAIL on the tab-text assertions.

- [ ] **Step 2: Reorder `_create_tabs` and update the module docstring**

Replace the body of `FusionAnalysisInterface._create_tabs` with:

```python
    def _create_tabs(self) -> QWidget:
        self._tabs = QTabWidget()
        self._butterfly = FusionButterflyView()
        self._tabs.addTab(self._butterfly, "蝶形图")
        self._view3d = Fusion3DView()
        self._view3d.calibration_changed.connect(self._on_calibration_changed)
        self._tabs.addTab(self._view3d, "融合后 3D 模型")
        self._tabs.addTab(self._create_compare_tab(), "通道对比")
        self._tabs.addTab(self._create_overview_tab(), "融合总览")
        return self._tabs
```

Change the module docstring line

`四 Tab（融合总览 / 通道对比 / 融合后 3D 模型 / 蝶形图）`

to

`四 Tab（蝶形图 / 融合后 3D 模型 / 通道对比 / 融合总览）`.

- [ ] **Step 3: Green check**

```bash
cd "C:/Users/16866/Documents/CUPEC_2026/host_app"
QT_QPA_PLATFORM=offscreen ../.venv/Scripts/python.exe -m pytest tests/test_fusion_panel_integration.py -q
```

Expected: PASS. The default tab is index 0, i.e. 蝶形图.

- [ ] **Step 4: Update README and the user guide ordinals**

- `README.md:319`: change `融合分析页第三个 Tab「融合后 3D 模型」` to `融合分析页第二个 Tab「融合后 3D 模型」`.
- `docs/上位机使用指南.md` 8.3: reorder the four bullets to 蝶形图（第一个 Tab）、融合后 3D 模型（第二个 Tab）、通道对比（第三个 Tab）、融合总览（第四个 Tab）. Keep each bullet's existing body; only move it and add/correct the ordinal.
- `docs/上位机使用指南.md:344`: change `融合分析页的第三个 Tab` to `融合分析页的第二个 Tab`.
- `docs/上位机使用指南.md:478`: change `融合分析页的第四个 Tab` to `融合分析页的第一个 Tab`.

- [ ] **Step 5: Verify the final tab texts**

```bash
cd "C:/Users/16866/Documents/CUPEC_2026/host_app"
QT_QPA_PLATFORM=offscreen ../.venv/Scripts/python.exe -c "from PyQt6.QtWidgets import QApplication; app=QApplication([]); from app.models.data_store import DataStore; from app.panels.fusion_panel import FusionAnalysisInterface; p=FusionAnalysisInterface(DataStore()); print([p._tabs.tabText(i) for i in range(p._tabs.count())]); print('current:', p._tabs.tabText(p._tabs.currentIndex()))"
```

Expected: `['蝶形图', '融合后 3D 模型', '通道对比', '融合总览']` and `current: 蝶形图`.

- [ ] **Step 6: Commit**

```bash
cd "C:/Users/16866/Documents/CUPEC_2026"
git add host_app/app/panels/fusion_panel.py host_app/tests/test_fusion_panel_integration.py README.md "docs/上位机使用指南.md"
git diff --cached --stat
git commit -m "feat: reorder fusion analysis tabs"
```

---

### Task 7: Full verification and push

**Files:** none (verification only).

- [ ] **Step 1: Run the full host-app test suite**

```bash
cd "C:/Users/16866/Documents/CUPEC_2026/host_app"
QT_QPA_PLATFORM=offscreen ../.venv/Scripts/python.exe -m pytest tests -q
```

Expected: baseline count + 7 passed (6 offline tests + 1 light-theme test); GL skips match the Task 1 baseline. If any test fails, stop and report before pushing.

- [ ] **Step 2: Compare the final tree against A**

```bash
cd "C:/Users/16866/Documents/CUPEC_2026"
diff -rq --strip-trailing-cr \
  -x .git -x .venv -x .pio -x build -x dist -x __pycache__ -x .trae -x .vscode -x .claude \
  "C:/Users/16866/Documents/CUPEC_2026-main" "C:/Users/16866/Documents/CUPEC_2026" \
  > /tmp/tree_diff.txt || true
cat /tmp/tree_diff.txt
```

Every remaining line must be one of these expected differences; anything else is a defect:

```text
Only in A: CUPEC_Controller.exe
Only in B: CUPEC_Controller.spec
Only in B: src/config_secrets.h
Only in B: docs/superpowers/specs/2026-11-12-import-offline-agent-baseline-design.md
Only in B: docs/superpowers/plans/2026-11-12-import-offline-agent-baseline.md
Files .../README.md and .../README.md differ
Files .../docs/上位机使用指南.md and .../docs/上位机使用指南.md differ
Files .../host_app/app/panels/fusion_panel.py and .../host_app/app/panels/fusion_panel.py differ
Files .../host_app/tests/test_fusion_panel_integration.py and .../host_app/tests/test_fusion_panel_integration.py differ
Files .../host_app/CUPEC_Controller.spec and .../host_app/CUPEC_Controller.spec differ
```

`host_app/CUPEC_Controller.spec` exists on both sides (both ignored); its only difference is the absolute build path (`F:/CUPEC_2026-main(2)/...` vs `C:/Users/16866/Documents/CUPEC_2026/...`).

- [ ] **Step 3: Confirm the working tree and commit sequence**

```bash
git status --short
git log --oneline origin/main..main
```

Expected: `git status --short` is empty; the log shows 7 commits (design+plan docs, then the six implementation commits).

- [ ] **Step 4: Recheck the remote and push**

```bash
git fetch origin
git ls-remote origin main
git push origin main
```

Expected before push: `a49fdf4a11f9973e17966ca98191e709d599cf8f`. If it differs, stop and report. Expected after push: the push succeeds without force.

- [ ] **Step 5: Verify the remote HEAD**

```bash
git ls-remote origin main
git rev-parse HEAD
```

Expected: both print the same SHA.

- [ ] **Step 6: Report**

Summarize: the six implementation commit SHAs, the test pass/skip counts, the tree-diff result, the remote HEAD, and any deviations.
