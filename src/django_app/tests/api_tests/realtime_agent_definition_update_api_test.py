"""PATCH/PUT `/api/realtime-agent-definitions/<pk>/`.

Regression coverage for a reported "update appears to succeed but the
provider config doesn't end up persisted" bug. Root cause investigation
(see RealtimeAgentDefinitionSerializer.validate()) found the serializer's
`agent_definition` field — the model's own primary key (a OneToOneField) —
was writable on update with no guard against it differing from the instance
being updated. Had a caller ever sent a mismatched `agent_definition`,
Django's `save()` would have attempted an UPDATE affecting 0 rows and
silently fallen back to an INSERT, orphaning a new row while leaving the
real target completely untouched — which looks exactly like a silent no-op.

These tests confirm:
- The exact reported payload shape (agent_definition matching the URL's own
  pk, one provider config set, the other two explicit null) persists
  correctly via both PATCH and PUT.
- A payload with an `agent_definition` different from the instance being
  updated is now rejected with 400, instead of silently doing nothing to
  the intended target.
"""

import pytest
from django.urls import reverse

from agents.models import AgentDefinition
from realtime.models import (
    ElevenLabsRealtimeConfig,
    GeminiRealtimeConfig,
    RealtimeAgentDefinition,
)
from tests.fixtures import *  # noqa: F401,F403
from tests.error_envelope import details_by_attr


@pytest.fixture
def agent_definition(default_org, llm_config):
    return AgentDefinition.objects.create(
        org=default_org,
        name="voice-agent",
        description="Helps with voice tasks",
        instruction_list=[{"name": "Instruction_1.md", "content": "Be concise and helpful"}],
        llm_config=llm_config,
    )


@pytest.fixture
def other_agent_definition(default_org, llm_config):
    return AgentDefinition.objects.create(
        org=default_org,
        name="other-voice-agent",
        llm_config=llm_config,
    )


@pytest.fixture
def rt_agent_definition(agent_definition):
    return RealtimeAgentDefinition.objects.create(agent_definition=agent_definition)


def _base_payload(rt_agent_definition, openai_config_id):
    return {
        "agent_definition": rt_agent_definition.pk,
        "openai_config": openai_config_id,
        "elevenlabs_config": None,
        "gemini_config": None,
        "wake_word": "Banana Lover",
        "stop_prompt": "stop",
        "language": None,
        "voice_recognition_prompt": None,
        "voice": "alloy",
    }


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["patch", "put"])
def test_update_sets_new_provider_config(
    auth_client, rt_agent_definition, openai_realtime_provider_config, method
):
    url = reverse("realtimeagentdefinition-detail", args=[rt_agent_definition.pk])
    payload = _base_payload(rt_agent_definition, openai_realtime_provider_config.pk)

    resp = getattr(auth_client, method)(url, payload, format="json")

    assert resp.status_code == 200, resp.data
    rt_agent_definition.refresh_from_db()
    assert rt_agent_definition.openai_config_id == openai_realtime_provider_config.pk
    assert rt_agent_definition.wake_word == "Banana Lover"


@pytest.mark.django_db
def test_patch_with_mismatched_agent_definition_rejected(
    auth_client,
    rt_agent_definition,
    other_agent_definition,
    openai_realtime_provider_config,
):
    """A payload whose `agent_definition` doesn't match the instance being
    updated (URL pk) must be rejected explicitly, not silently no-op or
    orphan-insert a new row under `other_agent_definition`."""
    url = reverse("realtimeagentdefinition-detail", args=[rt_agent_definition.pk])
    payload = _base_payload(rt_agent_definition, openai_realtime_provider_config.pk)
    payload["agent_definition"] = other_agent_definition.pk

    resp = auth_client.patch(url, payload, format="json")

    assert resp.status_code == 400, resp.data
    assert "agent_definition" in str(resp.data)

    rt_agent_definition.refresh_from_db()
    assert rt_agent_definition.openai_config_id is None
    assert not RealtimeAgentDefinition.objects.filter(
        agent_definition=other_agent_definition
    ).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "language, status_code, stored",
    [
        ("EN", 400, "de"),
        ("eng", 400, "de"),
        ("en", 200, "en"),
        ("", 200, None),
    ],
)
def test_patch_language_accepts_only_iso_639_1_and_stores_blank_as_null(
    auth_client, rt_agent_definition, language, status_code, stored
):
    RealtimeAgentDefinition.objects.filter(pk=rt_agent_definition.pk).update(language="de")
    url = reverse("realtimeagentdefinition-detail", args=[rt_agent_definition.pk])

    resp = auth_client.patch(url, {"language": language}, format="json")

    assert resp.status_code == status_code, resp.data
    if status_code == 400:
        assert list(details_by_attr(resp.data)) == ["language"]
    rt_agent_definition.refresh_from_db()
    assert rt_agent_definition.language == stored


@pytest.mark.django_db
@pytest.mark.parametrize(
    "wake_and_stop_words",
    [{}, {"wake_word": "", "stop_prompt": ""}],
    ids=["omitted", "blank"],
)
def test_new_definition_starts_without_wake_word_and_stop_word(
    auth_client, default_org, llm_config, openai_realtime_provider_config, wake_and_stop_words
):
    """Empty means off: neither the agent's name nor "stop" is filled in for the user."""
    agent_definition = AgentDefinition.objects.create(
        org=default_org, name="Jarvis", llm_config=llm_config
    )
    payload = {
        "agent_definition": agent_definition.pk,
        "openai_config": openai_realtime_provider_config.pk,
        **wake_and_stop_words,
    }

    resp = auth_client.post(reverse("realtimeagentdefinition-list"), payload, format="json")

    assert resp.status_code == 201, resp.data
    assert (resp.data["wake_word"], resp.data["stop_prompt"]) == (None, None)
    stored = RealtimeAgentDefinition.objects.get(pk=agent_definition.pk)
    assert (stored.wake_word, stored.stop_prompt) == (None, None)


@pytest.mark.django_db
def test_patch_blank_stop_prompt_turns_the_stop_word_off(auth_client, rt_agent_definition):
    RealtimeAgentDefinition.objects.filter(pk=rt_agent_definition.pk).update(stop_prompt="stop")
    url = reverse("realtimeagentdefinition-detail", args=[rt_agent_definition.pk])

    resp = auth_client.patch(url, {"stop_prompt": ""}, format="json")

    assert resp.status_code == 200, resp.data
    assert resp.data["stop_prompt"] is None
    rt_agent_definition.refresh_from_db()
    assert rt_agent_definition.stop_prompt is None


# --- Voice is checked against the provider's catalog -------------------------

PROVIDER_CONFIG_FIELDS = ("openai_config", "elevenlabs_config", "gemini_config")


@pytest.fixture
def provider_configs(default_org, openai_realtime_provider_config):
    return {
        "openai_config": openai_realtime_provider_config,
        "elevenlabs_config": ElevenLabsRealtimeConfig.objects.create(
            org=default_org, custom_name="ElevenLabs voice"
        ),
        "gemini_config": GeminiRealtimeConfig.objects.create(
            org=default_org, custom_name="Gemini voice"
        ),
    }


def _provider_payload(provider_configs, provider_field):
    return {
        field: (provider_configs[field].pk if field == provider_field else None)
        for field in PROVIDER_CONFIG_FIELDS
    }


def _error_codes_and_attrs(body) -> list[tuple[str, str | None]]:
    return [(item["code"], item["attr"]) for item in body["errors"]]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "provider_field, voice, status_code",
    [
        ("gemini_config", "alloy", 400),
        ("gemini_config", "Kore", 200),
        ("openai_config", "Kore", 400),
        ("openai_config", "marin", 200),
        ("elevenlabs_config", "21m00Tcm4TlvDq8ikWAM", 200),
        ("elevenlabs_config", "v" * 100, 200),
        ("gemini_config", "", 200),
        ("openai_config", "", 200),
    ],
    ids=[
        "gemini-rejects-openai-voice",
        "gemini-catalog-voice",
        "openai-rejects-gemini-voice",
        "openai-catalog-voice",
        "elevenlabs-free-form-voice-id",
        "elevenlabs-100-characters",
        "gemini-blank-means-default",
        "openai-blank-means-default",
    ],
)
def test_voice_must_be_in_the_selected_providers_catalog(
    auth_client, rt_agent_definition, provider_configs, provider_field, voice, status_code
):
    RealtimeAgentDefinition.objects.filter(pk=rt_agent_definition.pk).update(voice="ash")
    url = reverse("realtimeagentdefinition-detail", args=[rt_agent_definition.pk])
    payload = {**_provider_payload(provider_configs, provider_field), "voice": voice}

    response = auth_client.patch(url, payload, format="json")

    assert response.status_code == status_code, response.data
    rt_agent_definition.refresh_from_db()
    if status_code == 400:
        assert _error_codes_and_attrs(response.data) == [("invalid", "voice")]
        assert rt_agent_definition.voice == "ash"
    else:
        assert rt_agent_definition.voice == voice


@pytest.mark.django_db
@pytest.mark.parametrize(
    "stored, request_payload",
    [
        ({"provider": "gemini_config", "voice": "Kore"}, {"voice": "alloy"}),
        ({"provider": "openai_config", "voice": "alloy"}, {"switch_to": "gemini_config"}),
    ],
    ids=["voice-only-against-stored-gemini", "switch-to-gemini-keeps-openai-voice"],
)
def test_voice_check_uses_the_resulting_provider_and_voice(
    auth_client, rt_agent_definition, provider_configs, stored, request_payload
):
    """Either half of the pair may come from the stored row; the pair is what gets checked."""
    RealtimeAgentDefinition.objects.filter(pk=rt_agent_definition.pk).update(
        voice=stored["voice"], **{stored["provider"]: provider_configs[stored["provider"]]}
    )
    url = reverse("realtimeagentdefinition-detail", args=[rt_agent_definition.pk])
    payload = (
        _provider_payload(provider_configs, request_payload["switch_to"])
        if "switch_to" in request_payload
        else request_payload
    )

    response = auth_client.patch(url, payload, format="json")

    assert response.status_code == 400, response.data
    assert _error_codes_and_attrs(response.data) == [("invalid", "voice")]
    rt_agent_definition.refresh_from_db()
    assert rt_agent_definition.voice == stored["voice"]
    assert getattr(rt_agent_definition, f"{stored['provider']}_id") is not None


@pytest.mark.django_db
def test_patch_touching_neither_voice_nor_provider_keeps_a_stored_invalid_voice(
    auth_client, rt_agent_definition, provider_configs
):
    """Existing Gemini agents may still hold an OpenAI voice; editing other settings must not fail."""
    RealtimeAgentDefinition.objects.filter(pk=rt_agent_definition.pk).update(
        voice="alloy", gemini_config=provider_configs["gemini_config"]
    )
    url = reverse("realtimeagentdefinition-detail", args=[rt_agent_definition.pk])

    response = auth_client.patch(url, {"language": "en"}, format="json")

    assert response.status_code == 200, response.data
    rt_agent_definition.refresh_from_db()
    assert (rt_agent_definition.language, rt_agent_definition.voice) == ("en", "alloy")


@pytest.mark.django_db
def test_gemini_definition_created_without_a_voice_uses_the_providers_default(
    auth_client, default_org, llm_config, provider_configs
):
    agent_definition = AgentDefinition.objects.create(
        org=default_org, name="Gemini agent", llm_config=llm_config
    )
    payload = {
        "agent_definition": agent_definition.pk,
        **_provider_payload(provider_configs, "gemini_config"),
    }

    response = auth_client.post(reverse("realtimeagentdefinition-list"), payload, format="json")

    assert response.status_code == 201, response.data
    assert response.data["voice"] == ""
    assert RealtimeAgentDefinition.objects.get(pk=agent_definition.pk).voice == ""
