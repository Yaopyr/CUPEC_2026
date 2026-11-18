"""四个页面容器：测量 / 数据分析 / 智能体 / 设置。"""

from app.ui.pages.agent import AgentPage
from app.ui.pages.data_analysis import DataAnalysisPage
from app.ui.pages.measurement import MeasurementPage
from app.ui.pages.settings import SettingsPage

__all__ = ["MeasurementPage", "DataAnalysisPage", "AgentPage", "SettingsPage"]
