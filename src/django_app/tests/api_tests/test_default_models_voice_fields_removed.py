"""The deprecated realtime registry is gone from the API.

`/api/default-models/` no longer carries the two voice defaults that pointed at the
deprecated generic realtime configs, and a client that still sends them is not refused.
The four registry routes answer 404 for every method.
"""

import pytest

from ai_models.models import DefaultModels, LLMConfig

REMOVED_DEFAULT_MODEL_FIELDS = ("voice_llm_config", "transcription_llm_config")


@pytest.mark.django_db
def test_default_models_have_no_voice_fields_and_ignore_them_on_write(auth_client, default_org):
    agent_config = LLMConfig.objects.create(custom_name="agent-default", org=default_org)

    read = auth_client.get("/api/default-models/")
    written = auth_client.put(
        "/api/default-models/",
        {
            "agent_llm_config": agent_config.id,
            "voice_llm_config": 1,
            "transcription_llm_config": 1,
        },
        format="json",
    )

    assert read.status_code == 200, read.data
    assert written.status_code == 200, written.data
    for field_name in REMOVED_DEFAULT_MODEL_FIELDS:
        assert field_name not in read.data
        assert field_name not in written.data
    assert written.data["agent_llm_config"] == agent_config.id
    assert DefaultModels.load_for_org(default_org.id).agent_llm_config_id == agent_config.id


REMOVED_REGISTRY_PREFIXES = (
    "realtime-models",
    "realtime-model-configs",
    "realtime-transcription-models",
    "realtime-transcription-model-configs",
)


@pytest.mark.django_db
@pytest.mark.parametrize("prefix", REMOVED_REGISTRY_PREFIXES)
@pytest.mark.parametrize(
    "send",
    [
        lambda client, url: client.get(url),
        lambda client, url: client.post(url, {"name": "gpt-realtime-future"}, format="json"),
    ],
    ids=["list", "create"],
)
def test_registry_routes_are_gone(auth_client, prefix, send):
    # The collection route only: a detail id answers 404 already while the route exists
    # (no row with that id), so it could not tell a removed route from a missing row.
    response = send(auth_client, f"/api/{prefix}/")

    assert response.status_code == 404
