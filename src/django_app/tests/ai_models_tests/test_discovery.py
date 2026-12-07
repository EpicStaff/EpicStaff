import pytest
from ai_models.domain.discovery import (
    EmbeddingParameterDiscoveryStrategy,
    LLMParameterDiscoveryStrategy,
    TranscriptionParameterDiscoveryStrategy,
)
from ai_models.domain.specs import ModelKind

from tests.ai_models_tests.factories import FakeLiteLLMAdapter, make_model, make_registry


@pytest.mark.parametrize(
    ("strategy_class", "adapter", "registry", "model", "expected"),
    [
        # LiteLLM's list, sorted, with hidden names (tools, stream) never offered as settings.
        (
            LLMParameterDiscoveryStrategy,
            FakeLiteLLMAdapter(llm={"gpt-4o": ("top_p", "tools", "temperature", "stream")}),
            make_registry(),
            make_model(name="gpt-4o"),
            ("temperature", "top_p"),
        ),
        # The registry's per-provider list wins over LiteLLM's.
        (
            EmbeddingParameterDiscoveryStrategy,
            FakeLiteLLMAdapter(embedding={"openai": ("encoding_format", "user")}),
            make_registry(kind_parameters={ModelKind.EMBEDDING: {"openai": ("dimensions",)}}),
            make_model(kind=ModelKind.EMBEDDING),
            ("dimensions",),
        ),
        # An empty registry list means the provider offers no settings at all.
        (
            TranscriptionParameterDiscoveryStrategy,
            FakeLiteLLMAdapter(transcription={"openai": ("language",)}),
            make_registry(kind_parameters={ModelKind.TRANSCRIPTION: {"openai": ()}}),
            make_model(kind=ModelKind.TRANSCRIPTION),
            (),
        ),
        # Without a registry list LiteLLM answers, still without hidden names.
        (
            EmbeddingParameterDiscoveryStrategy,
            FakeLiteLLMAdapter(embedding={"voyage": ("tools", "encoding_format", "dimensions")}),
            make_registry(),
            make_model(provider="voyage", kind=ModelKind.EMBEDDING),
            ("dimensions", "encoding_format"),
        ),
        # Neither the registry nor LiteLLM knows the provider.
        (
            TranscriptionParameterDiscoveryStrategy,
            FakeLiteLLMAdapter(),
            make_registry(),
            make_model(provider="aihubmix", kind=ModelKind.TRANSCRIPTION),
            (),
        ),
    ],
    ids=["llm-hidden-dropped", "registry-wins", "empty-registry-list", "litellm-fallback", "unknown-provider"],
)
def test_discovered_settings(strategy_class, adapter, registry, model, expected):
    assert strategy_class(adapter, registry).discover(model) == expected
