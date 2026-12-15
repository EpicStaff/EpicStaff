"""Unit tests for RealtimeService's config-override whitelist.

Follow-up to the org_id fail-closed guard investigation: the
`config` dict (from `InitRealtimeSerializer.config`, a bare `DictField`) used
to be `setattr`'d onto the already pydantic-validated `RealtimeAgentChatData`
for ANY key matching a field name via `hasattr` -- with zero type/value
checking, bypassing pydantic entirely. These tests pin down the fixed
`_apply_config_overrides` behavior: only the whitelisted audio-format keys
are applied; anything else (including sensitive fields like `org_id` or
`rt_api_key`) is ignored rather than silently overwritten.
"""

import pytest
from src.shared.models import RealtimeAgentChatData
from realtime.services.realtime_service import _apply_config_overrides


def _make_chat_data(**overrides) -> RealtimeAgentChatData:
    """Minimal valid RealtimeAgentChatData for override testing."""
    defaults = dict(
        role="assistant",
        goal="assist user",
        backstory="helpful assistant",
        org_id=1,
        knowledge_collection_id=None,
        llm=None,
        rt_model_name="test-model",
        temperature=0.5,
        memory=True,
        connection_key="conn-key-1",
        wake_word="wake",
        stop_prompt="stop",
        language="en",
        voice_recognition_prompt="say something",
        voice="voice1",
        input_audio_format="pcm16",
        output_audio_format="pcm16",
    )
    defaults.update(overrides)
    return RealtimeAgentChatData(**defaults)


@pytest.mark.parametrize(
    ("field", "attempted"),
    [
        ("org_id", 999),
        ("rt_api_key_secret_id", 99),
        ("rt_api_key", "attacker-supplied-key"),
    ],
)
def test_sensitive_field_cannot_be_overridden(field, attempted):
    """A client-controlled config key naming a sensitive field must not overwrite it."""
    data = _make_chat_data(rt_api_key_secret_id=11)
    before = getattr(data, field)

    _apply_config_overrides(data, {field: attempted})

    assert getattr(data, field) == before


def test_only_whitelisted_audio_format_keys_are_applied():
    data = _make_chat_data(input_audio_format="pcm16", output_audio_format="pcm16")

    _apply_config_overrides(
        data,
        {
            "input_audio_format": "g711_ulaw",
            "output_audio_format": "g711_ulaw",
            "org_id": 999,
            "tools": ["x"],
        },
    )

    assert data.input_audio_format == "g711_ulaw"
    assert data.output_audio_format == "g711_ulaw"
    assert data.org_id == 1
    assert data.tools == []
