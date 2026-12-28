"""Provider defaults come from one mapping."""

import pytest

from terminal_agent.providers.anthropic_provider import AnthropicProvider
from terminal_agent.providers.base import DEFAULT_MODELS
from terminal_agent.providers.gemini_provider import GeminiProvider
from terminal_agent.providers.ollama_provider import OllamaProvider
from terminal_agent.providers.openai_provider import OpenAIProvider


@pytest.mark.parametrize(
    "name, provider_cls",
    [
        ("ollama", OllamaProvider),
        ("openai", OpenAIProvider),
        ("anthropic", AnthropicProvider),
        ("gemini", GeminiProvider),
    ],
)
def test_provider_default_model(name, provider_cls):
    assert provider_cls().model_name == DEFAULT_MODELS[name]
