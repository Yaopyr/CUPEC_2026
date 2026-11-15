"""AI 客户端抽象接口。所有 AI 服务接入必须继承此类。"""

from abc import ABC, abstractmethod


class BaseAIClient(ABC):
    """AI 客户端抽象基类。

    定义统一的 AI 服务调用接口，具体实现由子类完成。
    目前支持：OpenAI 兼容接口（DeepSeek / Qwen / GLM / Kimi / Ollama 等）。
    扩展其他协议只需新增子类，无需修改调用方代码。
    """

    @abstractmethod
    def configure(self, base_url: str, api_key: str, model: str) -> None:
        """配置 API 连接参数。

        Args:
            base_url: API 端点地址
            api_key: API 密钥
            model: 模型名称
        """
        ...

    @abstractmethod
    def chat(self, system_prompt: str, user_prompt: str) -> str:
        """发送对话请求，返回 AI 回复文本。

        Args:
            system_prompt: 系统提示（角色设定 + 格式要求）
            user_prompt: 用户提示（数据摘要）

        Returns:
            AI 生成的回复文本

        Raises:
            ConnectionError: 网络连接失败
            ValueError: API 返回错误（如 API Key 无效）
        """
        ...

    @abstractmethod
    def chat_history(self, messages: list[dict]) -> str:
        """发送多轮对话请求，传入完整历史 messages。

        Args:
            messages: 完整的消息列表，每项 {"role": "system"|"user"|"assistant", "content": str}

        Returns:
            AI 生成的回复文本
        """
        ...

    @abstractmethod
    def is_configured(self) -> bool:
        """检查是否已完成配置（base_url / api_key / model 均已设置）。"""
        ...
