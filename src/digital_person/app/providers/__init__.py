"""真实模型 Provider 集合。"""

from digital_person.app.providers.anthropic_provider import AnthropicProvider
from digital_person.app.providers.openai_compat import OpenAICompatProvider

__all__ = ["AnthropicProvider", "OpenAICompatProvider"]
