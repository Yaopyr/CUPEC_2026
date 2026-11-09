"""数据分析页缺陷标记功能已删除：无残留控件/方法，模块不再可导入。"""

import pytest


def test_defect_marking_removed(qapp):
    from app.panels.data_analysis import DataAnalysisInterface
    # DataStore 是 QObject，不能作为 QWidget 的父对象；页面本身不依赖它
    page = DataAnalysisInterface()
    for name in ("_hm_defects_cb", "_hm2_defects_cb", "_hm_boundary_cb",
                 "_defects_label", "_annotate_defects", "_set_pane_defects"):
        assert not hasattr(page, name), name


def test_defect_detector_module_removed():
    import importlib
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("app.models.defect_detector")
