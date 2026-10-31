import os
import sys
from pathlib import Path

# 允许从仓库根目录运行 pytest（把 host_app 加入导入路径，使 `from app...` 生效）
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest


@pytest.fixture(scope="session")
def qapp():
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app
