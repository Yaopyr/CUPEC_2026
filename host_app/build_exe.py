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
        "--add-data",
        f"{PROJECT_ROOT / 'app'};app",
        "--hidden-import=serial.tools.list_ports",
        "--collect-data=pyqtgraph",
        "--collect-submodules=pyqtgraph",
        "--hidden-import=qfluentwidgets",
        "--collect-data=qfluentwidgets",
        # 仅剔除确认未使用的大型库
        "--exclude-module=scipy",
        "--exclude-module=matplotlib",
        "--exclude-module=pyqtgraph.examples",
        # 环境中同时装有 PyQt5/PySide，PyInstaller 不允许冻结多个 Qt 绑定
        "--exclude-module=PyQt5",
        "--exclude-module=PySide2",
        "--exclude-module=PySide6",
        "--exclude-module=qt_material",
        "--exclude-module=IPython",
        "--exclude-module=jupyter",
        "--exclude-module=pytest",
        "--exclude-module=pygame",
        "--exclude-module=tkinter",
    ]
)
