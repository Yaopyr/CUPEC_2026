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
    ]
)
