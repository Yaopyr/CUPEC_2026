"""扫描中基线校正控件禁用：只禁用，不改勾选值；扫描结束恢复。"""

from app.panels.heatmap_panel import HeatmapPanel


def test_baseline_widgets_disabled_while_scanning(qapp):
    panel = HeatmapPanel()
    panel._baseline_cb.setChecked(True)
    panel.set_baseline_enabled(False)
    assert not panel._baseline_cb.isEnabled()
    assert not panel._order_combo.isEnabled()
    assert not panel._robust_cb.isEnabled()
    assert panel._baseline_cb.isChecked()      # 值保持不变
    panel.set_baseline_enabled(True)
    assert panel._baseline_cb.isEnabled()
