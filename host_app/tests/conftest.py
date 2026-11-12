import os
import sys
from pathlib import Path

# 允许从仓库根目录运行 pytest（把 host_app 加入导入路径，使 `from app...` 生效）
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest


_APP = None


@pytest.fixture(scope="session")
def qapp():
    global _APP
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    _APP = app
    yield app
    for widget in list(app.topLevelWidgets()):
        try:
            widget.close()
            widget.deleteLater()
        except RuntimeError:
            pass
    app.processEvents()
