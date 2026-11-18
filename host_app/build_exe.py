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
    ]
)
