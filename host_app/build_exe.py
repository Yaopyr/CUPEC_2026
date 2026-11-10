"""PyInstaller 打包脚本 — 生成单文件、无控制台的 CUPEC_Controller.exe。

用法：在 host_app/ 下执行 python build_exe.py，产物落在 dist/。
"""

import PyInstaller.__main__
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent

PyInstaller.__main__.run(
    [
        str(PROJECT_ROOT / "main.py"),
        "--name=CUPEC_Controller",
        "--onefile",
        "--windowed",
        "--clean",
        "--noconfirm",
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
