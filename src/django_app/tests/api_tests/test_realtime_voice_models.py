"""Voice configurations are checked against the voice models of the model catalog.

GET `/api/realtime-models/` lists what can be chosen; writes to the three provider config
endpoints refuse a model that is not offered; a stored one that is not offered any more
stays and is reported by `needs_review` / `review_reasons`. An OpenAI config with its own
`base_url` talks to its own server, which may serve any model.
"""

from datetime import date

import pytest
from rbac.models.enums import Permission
from realtime.models import (
    ElevenLabsRealtimeConfig,
    GeminiRealtimeConfig,
    OpenAIRealtimeConfig,
)

from tests.ai_models_tests.factories import freeze_catalog_today
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.error_envelope import details_by_attr
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

MODELS_URL = "/api/realtime-models/"
OPENAI_CONFIGS = "/api/openai-realtime-configs/"

# Every model of the catalog is still offered on this day.
BEFORE_ANY_SHUTDOWN = date(2026, 12, 30)
OWN_SERVER = "https://my-proxy.internal/v1"
STALE_MODEL = "voice-model-of-yesterday"

# route, model class, a model of the provider, a model of another provider
PROVIDERS = [
    pytest.param(
        "openai-realtime-configs", OpenAIRealtimeConfig, "gpt-realtime-2.1", "eleven_v4", id="openai"
    ),
    pytest.param(
        "elevenlabs-realtime-configs", ElevenLabsRealtimeConfig, "eleven_v4", "gemini-live-1", id="elevenlabs"
    ),
    pytest.param(
        "gemini-realtime-configs", GeminiRealtimeConfig, "gemini-live-1", "gpt-realtime-2.1", id="gemini"
    ),
]
# Two offered models per provider that a refusal must name.
OFFERED_MODELS = {
    OpenAIRealtimeConfig: ("gpt-realtime-2.1", "gpt-realtime-1.5"),
    ElevenLabsRealtimeConfig: ("eleven_v4", "eleven_turbo_v2_5"),
    GeminiRealtimeConfig: ("gemini-live-1", "gemini-3.1-flash-live-preview"),
}


@pytest.fixture(autouse=True)
def before_any_shutdown(monkeypatch):
    freeze_catalog_today(monkeypatch, BEFORE_ANY_SHUTDOWN)


@pytest.fixture
def client(org_client_as, admin_acme, acme):
    return org_client_as(admin_acme, acme)


def _review(client, route, config_id):
    response = client.get(f"/api/{route}/{config_id}/")
    assert response.status_code == 200, response.data
    return response.data["needs_review"], response.data["review_reasons"]


def _entries(*models):
    return [{"name": name, "shutdown_date": shutdown_date} for name, shutdown_date in models]


def test_the_endpoint_lists_each_providers_models_and_defaults(client):
    response = client.get(MODELS_URL)

    assert response.status_code == 200, response.content
    assert response.json() == {
        "openai": {
            "models": _entries(
                ("gpt-realtime-2.1", None),
                ("gpt-realtime-2.1-mini", None),
                ("gpt-realtime-1.5", None),
                ("gpt-realtime-2", "2027-06-01"),
                ("gpt-realtime", "2027-01-20"),
                ("gpt-realtime-2025-08-28", "2027-01-20"),
                ("gpt-realtime-mini", "2027-01-20"),
                ("gpt-realtime-mini-2025-12-15", "2027-01-20"),
            ),
            "default_model": "gpt-realtime-1.5",
            "transcription_models": _entries(
                ("gpt-transcribe", None),
                ("whisper-1", "2027-02-26"),
                ("gpt-4o-transcribe", "2027-02-26"),
                ("gpt-4o-mini-transcribe", "2027-02-26"),
            ),
            "default_transcription_model": "gpt-transcribe",
        },
        "elevenlabs": {
            "models": _entries(
                ("eleven_v4_turbo", None),
                ("eleven_v4", None),
                ("eleven_v3_conversational", None),
                ("eleven_multilingual_v2", None),
                ("eleven_flash_v2_5", None),
                ("eleven_flash_v2", None),
                ("eleven_turbo_v2_5", None),
                ("eleven_turbo_v2", None),
            ),
            "default_model": "eleven_turbo_v2_5",
        },
        "gemini": {
            "models": _entries(
                ("gemini-live-1", None),
                ("gemini-4-live", None),
                ("gemini-3.8-live", None),
                ("gemini-3.8-live-extended-thinking", None),
                ("gemini-3.1-flash-live-preview", None),
            ),
            "default_model": "gemini-3.1-flash-live-preview",
        },
    }


def test_the_endpoint_leaves_out_models_past_their_shutdown_date(client, monkeypatch):
    freeze_catalog_today(monkeypatch, date(2027, 2, 27))

    response = client.get(MODELS_URL)

    assert response.status_code == 200, response.content
    openai = response.json()["openai"]
    assert [model["name"] for model in openai["models"]] == [
        "gpt-realtime-2.1",
        "gpt-realtime-2.1-mini",
        "gpt-realtime-1.5",
        "gpt-realtime-2",
    ]
    assert [model["name"] for model in openai["transcription_models"]] == ["gpt-transcribe"]


def test_the_endpoint_needs_read_on_llm_configs(custom_role_client, acme):
    voice_only = custom_role_client(acme, {"voice": Permission.READ}, "voice-reader")
    llm_reader = custom_role_client(acme, {"llm_configs": Permission.READ}, "llm-configs-reader")

    assert voice_only.get(MODELS_URL).status_code == 403
    assert llm_reader.get(MODELS_URL).status_code == 200


@pytest.mark.parametrize("via", ["create", "update"])
@pytest.mark.parametrize(("route", "model", "offered", "of_another_provider"), PROVIDERS)
def test_only_an_offered_model_of_the_provider_is_stored(
    client, acme, via, route, model, offered, of_another_provider
):
    def save(model_name):
        body = {"custom_name": f"voice {model_name}", "model_name": model_name}
        if via == "create":
            return client.post(f"/api/{route}/", body, format="json")
        config, _ = model.objects.get_or_create(org=acme, custom_name="stored")
        return client.patch(f"/api/{route}/{config.id}/", {"model_name": model_name}, format="json")

    refusals = {name: save(name) for name in ("voice-imaginary", of_another_provider)}
    accepted = save(offered)

    for name, refusal in refusals.items():
        assert refusal.status_code == 400, refusal.data
        details = details_by_attr(refusal.data)
        assert list(details) == ["model_name"]
        # The refusal tells the user what was wrong and what to pick instead.
        [detail] = details["model_name"]
        assert all(named in detail for named in (name, *OFFERED_MODELS[model]))
    assert accepted.status_code in (200, 201), accepted.data
    assert [config.model_name for config in model.objects.filter(org=acme)] == [offered]


@pytest.mark.parametrize(
    ("field", "name", "shutdown_date", "day_after"),
    [
        ("model_name", "gpt-realtime-2", date(2027, 6, 1), date(2027, 6, 2)),
        ("transcription_model_name", "whisper-1", date(2027, 2, 26), date(2027, 2, 27)),
    ],
    ids=["voice", "transcription"],
)
def test_a_model_is_accepted_on_its_shutdown_date_and_refused_the_day_after(
    client, monkeypatch, field, name, shutdown_date, day_after
):
    # Neither other name has a shutdown date.
    body = {"model_name": "gpt-realtime-1.5", "transcription_model_name": None, field: name}

    freeze_catalog_today(monkeypatch, shutdown_date)
    on_the_date = client.post(OPENAI_CONFIGS, {"custom_name": "last day", **body}, format="json")
    freeze_catalog_today(monkeypatch, day_after)
    after_it = client.post(OPENAI_CONFIGS, {"custom_name": "too late", **body}, format="json")

    assert on_the_date.status_code == 201, on_the_date.data
    assert after_it.status_code == 400, after_it.data
    assert list(details_by_attr(after_it.data)) == [field]


@pytest.mark.parametrize("resent", [False, True], ids=["model-omitted", "model-resent"])
@pytest.mark.parametrize(("route", "model", "offered", "of_another_provider"), PROVIDERS)
def test_renaming_a_config_with_a_stale_model_saves_and_keeps_the_model(
    client, acme, route, model, offered, of_another_provider, resent
):
    config = model.objects.create(org=acme, custom_name="old", model_name=STALE_MODEL)
    body = {"custom_name": "new", **({"model_name": STALE_MODEL} if resent else {})}

    renamed = client.patch(f"/api/{route}/{config.id}/", body, format="json")
    changed = client.patch(
        f"/api/{route}/{config.id}/", {"model_name": f"{STALE_MODEL}-2"}, format="json"
    )

    assert renamed.status_code == 200, renamed.data
    # Only the stored name is excused, not another unavailable one.
    assert changed.status_code == 400, changed.data
    config.refresh_from_db()
    assert (config.custom_name, config.model_name) == ("new", STALE_MODEL)


def test_a_config_with_its_own_server_takes_any_names_and_needs_no_review(client):
    created = client.post(
        OPENAI_CONFIGS,
        {
            "custom_name": "own server",
            "base_url": OWN_SERVER,
            "model_name": "local-voice",
            "transcription_model_name": "local-whisper",
        },
        format="json",
    )
    assert created.status_code == 201, created.data
    config_id = created.data["id"]

    updated = client.patch(
        f"{OPENAI_CONFIGS}{config_id}/", {"model_name": "local-voice-2"}, format="json"
    )

    assert updated.status_code == 200, updated.data
    assert OpenAIRealtimeConfig.objects.get(id=config_id).model_name == "local-voice-2"
    assert _review(client, "openai-realtime-configs", config_id) == (False, [])


@pytest.mark.parametrize("cleared_base_url", [None, ""], ids=["null", "blank"])
@pytest.mark.parametrize("resent", [False, True], ids=["model-omitted", "model-resent"])
def test_clearing_the_own_server_checks_the_stored_voice_model(
    client, acme, cleared_base_url, resent
):
    # The transcription model of the same move: test_openai_realtime_transcription_model.py.
    def clear(model_name):
        config = OpenAIRealtimeConfig.objects.create(
            org=acme, custom_name=model_name, base_url=OWN_SERVER, model_name=model_name
        )
        body = {"base_url": cleared_base_url, **({"model_name": model_name} if resent else {})}
        response = client.patch(f"{OPENAI_CONFIGS}{config.id}/", body, format="json")
        config.refresh_from_db()
        return response, config.base_url

    refused, kept_base_url = clear("local-voice")
    accepted, new_base_url = clear("gpt-realtime-2.1")

    assert refused.status_code == 400, refused.data
    assert list(details_by_attr(refused.data)) == ["model_name"]
    assert kept_base_url == OWN_SERVER
    assert accepted.status_code == 200, accepted.data
    assert new_base_url == cleared_base_url


def test_clearing_the_own_server_names_every_stored_model_that_is_not_offered(client, acme):
    config = OpenAIRealtimeConfig.objects.create(
        org=acme,
        custom_name="own server",
        base_url=OWN_SERVER,
        model_name="local-voice",
        transcription_model_name="local-whisper",
    )

    response = client.patch(f"{OPENAI_CONFIGS}{config.id}/", {"base_url": None}, format="json")

    assert response.status_code == 400, response.data
    assert set(details_by_attr(response.data)) == {"model_name", "transcription_model_name"}
    config.refresh_from_db()
    assert config.base_url == OWN_SERVER


@pytest.mark.parametrize(
    ("route", "model", "fields", "reasons"),
    [
        (
            "openai-realtime-configs",
            OpenAIRealtimeConfig,
            {"model_name": STALE_MODEL, "transcription_model_name": "whisper-0"},
            [
                f"Voice model '{STALE_MODEL}' is not available.",
                "Transcription model 'whisper-0' is not available.",
            ],
        ),
        (
            "openai-realtime-configs",
            OpenAIRealtimeConfig,
            # A blank base_url means OpenAI itself.
            {"model_name": "gpt-realtime-1.5", "transcription_model_name": "whisper-0", "base_url": ""},
            ["Transcription model 'whisper-0' is not available."],
        ),
        (
            "openai-realtime-configs",
            OpenAIRealtimeConfig,
            {"model_name": "gpt-realtime-1.5", "transcription_model_name": "whisper-1"},
            [],
        ),
        (
            # No transcription model means the default one, not an unavailable one.
            "openai-realtime-configs",
            OpenAIRealtimeConfig,
            {"model_name": "gpt-realtime-1.5", "transcription_model_name": None},
            [],
        ),
        (
            "elevenlabs-realtime-configs",
            ElevenLabsRealtimeConfig,
            {"model_name": STALE_MODEL},
            [f"Voice model '{STALE_MODEL}' is not available."],
        ),
        ("elevenlabs-realtime-configs", ElevenLabsRealtimeConfig, {"model_name": "eleven_v4"}, []),
        (
            "gemini-realtime-configs",
            GeminiRealtimeConfig,
            {"model_name": STALE_MODEL},
            [f"Voice model '{STALE_MODEL}' is not available."],
        ),
        ("gemini-realtime-configs", GeminiRealtimeConfig, {"model_name": "gemini-live-1"}, []),
    ],
    ids=[
        "openai-both-stale",
        "openai-transcription-stale",
        "openai-valid",
        "openai-no-transcription",
        "elevenlabs-stale",
        "elevenlabs-valid",
        "gemini-stale",
        "gemini-valid",
    ],
)
def test_a_config_says_whether_its_models_need_review(client, acme, route, model, fields, reasons):
    config = model.objects.create(org=acme, custom_name="voice", **fields)

    assert _review(client, route, config.id) == (bool(reasons), reasons)
