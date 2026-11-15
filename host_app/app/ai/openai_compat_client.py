"""OpenAI 兼容接口客户端，支持 DeepSeek / Qwen / GLM / Kimi / Ollama 等服务商。"""

from openai import OpenAI

from app.ai.base_client import BaseAIClient
from app.utils.logger import logger

# 服务商预设配置
PROVIDER_PRESETS: dict[str, dict] = {
    "DeepSeek": {
        "base_url": "https://api.deepseek.com",
        "default_model": "deepseek-v4-flash",
        "models": ["deepseek-v4-flash", "deepseek-v4-pro"],
    },
    "通义千问 (Qwen)": {
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-plus",
        "models": ["qwen-plus", "qwen-max", "qwen-turbo"],
    },
    "智谱 GLM": {
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "default_model": "glm-4-flash",
        "models": ["glm-4-flash", "glm-4-plus"],
    },
    "Kimi (Moonshot)": {
        "base_url": "https://api.moonshot.cn/v1",
        "default_model": "moonshot-v1-8k",
        "models": ["moonshot-v1-8k", "moonshot-v1-32k", "moonshot-v1-128k"],
    },
    "Ollama (本地)": {
        "base_url": "http://localhost:11434/v1",
        "default_model": "qwen2.5:7b",
        "models": [],
    },
    "自定义": {
        "base_url": "",
        "default_model": "",
        "models": [],
    },
}


class OpenAICompatClient(BaseAIClient):
    """OpenAI 兼容接口通用客户端。

    通过 OpenAI SDK 调用任何兼容 OpenAI API 格式的服务。
    切换服务商只需修改 base_url 和 model，无需改代码。
    """

    def __init__(self):
        self._base_url: str = ""
        self._api_key: str = ""
        self._model: str = ""
        self._client: OpenAI | None = None

    def configure(self, base_url: str, api_key: str, model: str) -> None:
        self._base_url = base_url
        self._api_key = api_key
        self._model = model
        self._client = OpenAI(api_key=api_key, base_url=base_url)
        logger.info(f"AI client configured: {base_url} / {model}")

    def is_configured(self) -> bool:
        return bool(self._base_url and self._api_key and self._model)

    def chat(self, system_prompt: str, user_prompt: str) -> str:
        if not self.is_configured():
            raise ValueError("AI 客户端未配置，请先设置 API 参数")
        if self._client is None:
            self._client = OpenAI(api_key=self._api_key, base_url=self._base_url)

        try:
            # DeepSeek v4 默认开启思考模式，推理 token 可能耗尽导致 content 为空；
            # 显式关闭 thinking 确保所有 token 用于输出内容。
            extra = {}
            if "deepseek" in self._base_url.lower():
                extra["extra_body"] = {"thinking": {"type": "disabled"}}

            response = self._client.chat.completions.create(
                model=self._model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.2,        # 低温度保证输出一致、数据准确
                max_tokens=16384,       # 完整报告含 5~6 章约 6000~9000 tokens，防止截断
                stream=False,
                **extra,
            )
            msg = response.choices[0].message
            content = msg.content or ""
            # 兼容：如果 content 为空但 reasoning_content 有内容，取其摘要
            if not content and hasattr(msg, "reasoning_content") and msg.reasoning_content:
                content = msg.reasoning_content
            logger.info(f"AI response: {len(content)} chars, "
                        f"tokens={response.usage.total_tokens if response.usage else '?'}")
            return content

        except Exception as e:
            msg = str(e)
            if "401" in msg or "Invalid API Key" in msg:
                raise ValueError(f"API Key 无效: {msg}")
            elif "404" in msg:
                raise ValueError(f"模型不存在: {msg}")
            elif "Connection" in msg or "timeout" in msg.lower():
                raise ConnectionError(f"网络连接失败: {msg}")
            else:
                raise RuntimeError(f"AI 调用失败: {msg}")

    def test_connection(self) -> str:
        """测试 API 连通性，成功返回模型名，失败抛异常。"""
        result = self.chat(
            system_prompt="请用中文回复。",
            user_prompt="回复'连接成功'即可，不要说其他内容。",
        )
        return result.strip()

    def chat_history(self, messages: list[dict]) -> str:
        """多轮对话：传入完整历史 messages，返回 AI 回复。

        Args:
            messages: [{"role":"system",...}, {"role":"user",...},
                       {"role":"assistant",...}, ...]

        Returns:
            AI 生成的回复文本
        """
        if not self.is_configured():
            raise ValueError("AI 客户端未配置，请先设置 API 参数")
        if self._client is None:
            self._client = OpenAI(api_key=self._api_key, base_url=self._base_url)

        try:
            extra = {}
            if "deepseek" in self._base_url.lower():
                extra["extra_body"] = {"thinking": {"type": "disabled"}}

            response = self._client.chat.completions.create(
                model=self._model,
                messages=messages,
                temperature=0.3,
                max_tokens=4096,
                stream=False,
                **extra,
            )
            msg = response.choices[0].message
            content = msg.content or ""
            if not content and hasattr(msg, "reasoning_content") and msg.reasoning_content:
                content = msg.reasoning_content
            logger.info(f"AI chat response: {len(content)} chars, "
                        f"messages={len(messages)}, "
                        f"tokens={response.usage.total_tokens if response.usage else '?'}")
            return content
        except Exception as e:
            msg = str(e)
            if "401" in msg or "Invalid API Key" in msg:
                raise ValueError(f"API Key 无效: {msg}")
            elif "404" in msg:
                raise ValueError(f"模型不存在: {msg}")
            elif "Connection" in msg or "timeout" in msg.lower():
                raise ConnectionError(f"网络连接失败: {msg}")
            else:
                raise RuntimeError(f"AI 调用失败: {msg}")
