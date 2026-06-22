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
        # 隐式导入 — PyInstaller 无法自动检测的模块
        "--hidden-import=serial.tools.list_ports",
        "--hidden-import=numpy",
        "--hidden-import=numpy._core.multiarray",
        "--hidden-import=numpy.linalg._linalg",
        "--hidden-import=app.models.baseline",
        "--hidden-import=qt_material",
        "--hidden-import=jinja2",
        # 主题数据
        "--collect-data=qt_material",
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
