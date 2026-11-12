"""PyInstaller 打包脚本 — 生成单文件、无控制台的 CUPEC_Controller.exe。

用法：在 host_app/ 下执行 python build_exe.py，产物落在 dist/。
"""

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent

# PyInstaller follows PATH when resolving DLLs. The Codex/Poppler runtime can
# contain incompatible ICU/UCRT DLLs with names also used by Qt.
path_parts = [
    part for part in os.environ.get("PATH", "").split(os.pathsep)
    if part and "codex-runtimes" not in part.lower()
]
os.environ["PATH"] = os.pathsep.join(path_parts)

import PyInstaller.__main__

BUILD_ROOT = Path(os.environ.get(
    "CUPEC_BUILD_ROOT", str(PROJECT_ROOT / "build")
))
DIST_ROOT = Path(os.environ.get(
    "CUPEC_DIST_ROOT", str(PROJECT_ROOT / "dist")
))

PyInstaller.__main__.run(
    [
        str(PROJECT_ROOT / "main.py"),
        "--name=CUPEC_Controller",
        "--onefile",
        "--windowed",
        "--clean",
        "--noconfirm",
        f"--specpath={BUILD_ROOT / 'spec'}",
        f"--workpath={BUILD_ROOT / 'work'}",
        f"--distpath={DIST_ROOT}",
        # 包数据
        "--add-data",
        f"{PROJECT_ROOT / 'app'};app",
        # AI 助手悬浮图标（运行时经 ai_manager.resource_path 解析）
        "--add-data",
        f"{PROJECT_ROOT / '纸飞机.png'};.",
        # 隐式导入 — PyInstaller 无法自动检测的模块
        "--hidden-import=serial.tools.list_ports",
        "--hidden-import=numpy",
        "--hidden-import=numpy._core.multiarray",
        "--hidden-import=numpy.linalg._linalg",
        "--hidden-import=app.models.baseline",
        "--hidden-import=qfluentwidgets",
        # pyqtgraph.opengl 运行时动态导入 PyOpenGL，需显式声明
        "--hidden-import=OpenGL",
        # Fluent 主题资源
        "--collect-data=qfluentwidgets",
        # pyqtgraph 的配色表数据和子模块
        "--collect-data=pyqtgraph",
        "--collect-submodules=pyqtgraph",
        # 排除不需要的大型模块，减小体积
        "--exclude-module=matplotlib",
        "--exclude-module=PIL",
        "--exclude-module=scipy",
        "--exclude-module=pandas",
    ]
)
