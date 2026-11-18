import numpy as np
from app.ui.panels.heatmap_panel import HeatmapPanel


def test_update_and_clear(qapp):
    p = HeatmapPanel()
    x = np.array([0.0, 1.0])
    y = np.array([0.0, 1.0, 2.0])
    grid = np.arange(6, dtype=float).reshape(3, 2)
    p.update_heatmap(x, y, grid)
    assert p._img_item.image is not None
    p.clear()
    assert p._img_item.image is None


def test_empty_grid_does_not_crash(qapp):
    p = HeatmapPanel()
    p.update_heatmap(np.array([]), np.array([]), np.array([[]]))
    p.clear()
