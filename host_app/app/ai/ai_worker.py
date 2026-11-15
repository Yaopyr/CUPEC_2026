"""AI 分析异步工作线程。复用项目已有的 QThread 模式。"""

from PyQt6.QtCore import QObject, pyqtSignal

from app.ai.base_client import BaseAIClient
from app.ai.prompt_builder import PromptBuilder
from app.utils.logger import logger


class AIWorker(QObject):
    """AI 分析工作线程（单次分析）。"""

    analysis_started = pyqtSignal()
    analysis_done = pyqtSignal(str)         # 完整 Markdown 报告
    analysis_error = pyqtSignal(str)        # 错误信息

    def __init__(self, client: BaseAIClient, scan_overview: dict,
                 stats: dict, defects: list, calibration: dict) -> None:
        super().__init__()
        self._client = client
        self._scan_overview = scan_overview
        self._stats = stats
        self._defects = defects
        self._calibration = calibration

    def run(self) -> None:
        self.analysis_started.emit()
        try:
            prompts = PromptBuilder.build(
                self._scan_overview, self._stats,
                self._defects, self._calibration,
            )
            logger.info(f"AI analysis started: "
                        f"defects={len(self._defects)}, "
                        f"user_prompt={len(prompts['user'])} chars, "
                        f"system_prompt={len(prompts['system'])} chars")

            result = self._client.chat(prompts["system"], prompts["user"])
            
            logger.info(f"AI raw response ({len(result)} chars): {result[:500]}...")

            if not result or len(result.strip()) < 20:
                raise RuntimeError(
                    f"AI 返回内容过短 (仅 {len(result)} 字符)，"
                    f"可能分析失败。原始内容: {repr(result[:200])}")

            logger.info(f"AI analysis done: {len(result)} chars")
            self.analysis_done.emit(result)

        except Exception as e:
            logger.error(f"AI analysis failed: {e}", exc_info=True)
            self.analysis_error.emit(str(e))


class ChatWorker(QObject):
    """多轮对话工作线程。传入完整 messages 列表，返回 AI 回复。"""

    chat_started = pyqtSignal()
    chat_done = pyqtSignal(str)            # AI 回复文本
    chat_error = pyqtSignal(str)           # 错误信息

    def __init__(self, client: BaseAIClient, messages: list[dict]) -> None:
        super().__init__()
        self._client = client
        self._messages = messages

    def run(self) -> None:
        self.chat_started.emit()
        try:
            logger.info(f"Chat started: {len(self._messages)} messages in history")
            result = self._client.chat_history(self._messages)

            if not result or len(result.strip()) < 2:
                raise RuntimeError("AI 返回内容为空")

            logger.info(f"Chat done: {len(result)} chars")
            self.chat_done.emit(result)

        except Exception as e:
            logger.error(f"Chat failed: {e}")
            self.chat_error.emit(str(e))
