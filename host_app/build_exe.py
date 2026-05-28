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
        "--hidden-import=winrt.windows.foundation",
        "--hidden-import=winrt.windows.foundation.collections",
        "--hidden-import=winrt.windows.devices.bluetooth",
        "--hidden-import=winrt.windows.devices.bluetooth.genericattributeprofile",
        "--hidden-import=winrt.windows.devices.bluetooth.advertisement",
        "--hidden-import=winrt.windows.devices.enumeration",
        "--hidden-import=winrt.windows.storage.streams",
        "--collect-data=pyqtgraph",
        "--collect-submodules=pyqtgraph",
        "--collect-submodules=bleak",
    ]
)
