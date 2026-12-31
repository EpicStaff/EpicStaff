"""The OpenAI voice config's transcription model must be one a voice session supports.

The model catalog lists more OpenAI transcription models than a realtime session accepts
for its input transcription; only the voice transcription models of the catalog may be set
through the API. A config with its own `base_url` is the exception (the tests at the end).
"""

from datetime import date

import pytest
from realtime.models import OpenAIRealtimeConfig

from tests.ai_models_tests.factories import freeze_catalog_today
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.error_envelope import details_by_attr

pytestmark = pytest.mark.django_db

CONFIGS = "/api/openai-realtime-configs/"

ALLOWED_MODELS = ("gpt-transcribe", "whisper-1", "gpt-4o-mini-transcribe", "gpt-4o-transcribe")
# OpenAI refuses it in a realtime session's input transcription, though the catalog lists it.
DIARIZE_MODEL = "gpt-4o-transcribe-diarize"
# Another OpenAI transcription model of the catalog that is not in the allowed set.
OTHER_CATALOG_MODEL = "gpt-live-transcribe"
# A config with its own base_url talks to its own OpenAI-compatible server, which may serve
# other transcription models.
OWN_SERVER = "https://my-proxy.internal/v1"
CUSTOM_MODEL = "local-whisper-large"
# The client shows it as is when the user sends an empty name.
EMPTY_NAME_MESSAGE = (
    "Enter a transcription model name, or leave it unset to use the default model."
)
# Marks a request that leaves transcription_model_name out.
OMITTED = object()


@pytest.fixture(autouse=True)
def before_any_shutdown(monkeypatch):
    freeze_catalog_today(monkeypatch, date(2026, 12, 30))


@pytest.fixture
def client(org_client_as, admin_acme, acme):
    return org_client_as(admin_acme, acme)


def _save(client, acme, via, transcription_model_name, **other_fields):
    # model_name keeps its default; only the transcription model is under test.
    body = {"transcription_model_name": transcription_model_name, **other_fields}
    if via == "create":
        return client.post(CONFIGS, {"custom_name": "voice", **body}, format="json")
    # Stored with no model, so every name sent on update is a change that must be checked.
    config = OpenAIRealtimeConfig.objects.create(
        custom_name="voice", org=acme, transcription_model_name=None
    )
    return client.patch(f"{CONFIGS}{config.id}/", body, format="json")


def _assert_nothing_saved(acme, via):
    if via == "create":
        assert not OpenAIRealtimeConfig.objects.filter(custom_name="voice").exists()
    else:
        stored = OpenAIRealtimeConfig.objects.get(custom_name="voice")
        assert (stored.base_url, stored.transcription_model_name) == (None, None)


def _assert_names_the_allowed_models(response):
    assert response.status_code == 400, response.data
    [detail] = details_by_attr(response.data)["transcription_model_name"]
    # The refusal tells the user what to pick instead.
    assert all(model in detail for model in ALLOWED_MODELS)


@pytest.mark.parametrize("via", ["create", "update"])
@pytest.mark.parametrize("name", [*ALLOWED_MODELS, None])
def test_a_supported_transcription_model_or_none_is_stored(client, acme, via, name):
    response = _save(client, acme, via, name)

    assert response.status_code in (200, 201), response.data
    stored = OpenAIRealtimeConfig.objects.get(id=response.data["id"])
    assert stored.transcription_model_name == name


@pytest.mark.parametrize("via", ["create", "update"])
@pytest.mark.parametrize(
    "name",
    [DIARIZE_MODEL, OTHER_CATALOG_MODEL, "whisper-imaginary", "gpt-4o"],
    ids=["diarize", "other-catalog-model", "unknown-name", "non-transcription-model"],
)
def test_a_transcription_model_a_voice_session_does_not_support_is_refused(
    client, acme, via, name
):
    response = _save(client, acme, via, name)

    _assert_names_the_allowed_models(response)
    _assert_nothing_saved(acme, via)


@pytest.mark.parametrize("via", ["create", "update"])
@pytest.mark.parametrize("base_url", [OMITTED, OWN_SERVER], ids=["openai", "own-server"])
def test_an_empty_transcription_model_name_is_refused(client, acme, via, base_url):
    other_fields = {} if base_url is OMITTED else {"base_url": base_url}

    response = _save(client, acme, via, "", **other_fields)

    assert response.status_code == 400, response.data
    assert details_by_attr(response.data) == {"transcription_model_name": [EMPTY_NAME_MESSAGE]}
    _assert_nothing_saved(acme, via)


def test_a_stored_unsupported_model_left_unchanged_still_saves(client, acme):
    # Saved before the allowed set was enforced.
    config = OpenAIRealtimeConfig.objects.create(
        custom_name="old", org=acme, transcription_model_name=DIARIZE_MODEL
    )

    response = client.patch(
        f"{CONFIGS}{config.id}/",
        {"custom_name": "new", "transcription_model_name": DIARIZE_MODEL},
        format="json",
    )

    assert response.status_code == 200, response.data
    config.refresh_from_db()
    assert (config.custom_name, config.transcription_model_name) == ("new", DIARIZE_MODEL)


@pytest.mark.parametrize("stored_base_url", [None, ""], ids=["stored-null", "stored-blank"])
@pytest.mark.parametrize("sent_base_url", [None, ""], ids=["sent-null", "sent-blank"])
def test_clearing_an_already_unset_server_keeps_a_stored_unsupported_model(
    client, acme, stored_base_url, sent_base_url
):
    # NULL and "" both mean OpenAI itself: the server kind does not change.
    config = OpenAIRealtimeConfig.objects.create(
        custom_name="old",
        org=acme,
        base_url=stored_base_url,
        transcription_model_name=DIARIZE_MODEL,
    )

    response = client.patch(
        f"{CONFIGS}{config.id}/", {"base_url": sent_base_url, "custom_name": "x"}, format="json"
    )

    assert response.status_code == 200, response.data
    config.refresh_from_db()
    assert (config.custom_name, config.transcription_model_name) == ("x", DIARIZE_MODEL)


def test_a_stored_unsupported_model_cannot_be_changed_to_another_unsupported_one(client, acme):
    config = OpenAIRealtimeConfig.objects.create(
        custom_name="old", org=acme, transcription_model_name=DIARIZE_MODEL
    )

    response = client.patch(
        f"{CONFIGS}{config.id}/",
        {"transcription_model_name": OTHER_CATALOG_MODEL},
        format="json",
    )

    assert response.status_code == 400, response.data
    assert list(details_by_attr(response.data)) == ["transcription_model_name"]
    config.refresh_from_db()
    assert config.transcription_model_name == DIARIZE_MODEL


@pytest.mark.parametrize("name", [DIARIZE_MODEL, CUSTOM_MODEL])
def test_a_config_with_its_own_server_is_created_with_any_transcription_model(client, name):
    response = client.post(
        CONFIGS,
        {"custom_name": "voice", "base_url": OWN_SERVER, "transcription_model_name": name},
        format="json",
    )

    assert response.status_code == 201, response.data
    stored = OpenAIRealtimeConfig.objects.get(id=response.data["id"])
    assert (stored.base_url, stored.transcription_model_name) == (OWN_SERVER, name)


def test_a_config_whose_stored_server_is_its_own_takes_any_transcription_model(client, acme):
    config = OpenAIRealtimeConfig.objects.create(
        custom_name="voice", org=acme, base_url=OWN_SERVER, transcription_model_name="whisper-1"
    )

    # Only the model is sent; the stored base_url decides.
    response = client.patch(
        f"{CONFIGS}{config.id}/", {"transcription_model_name": CUSTOM_MODEL}, format="json"
    )

    assert response.status_code == 200, response.data
    config.refresh_from_db()
    assert config.transcription_model_name == CUSTOM_MODEL


def _clear_own_server(client, acme, cleared_base_url, stored_name, sent_name):
    config = OpenAIRealtimeConfig.objects.create(
        custom_name="voice",
        org=acme,
        base_url=OWN_SERVER,
        transcription_model_name=stored_name,
    )
    body = {"base_url": cleared_base_url}
    if sent_name is not OMITTED:
        body["transcription_model_name"] = sent_name
    response = client.patch(f"{CONFIGS}{config.id}/", body, format="json")
    config.refresh_from_db()
    return response, config


@pytest.mark.parametrize("cleared_base_url", [None, ""], ids=["null", "blank"])
@pytest.mark.parametrize(
    "sent_name",
    [DIARIZE_MODEL, CUSTOM_MODEL, OMITTED],
    ids=["new-unsupported-name", "stored-name-resent", "name-omitted"],
)
def test_clearing_the_own_server_refuses_a_model_openai_does_not_support(
    client, acme, cleared_base_url, sent_name
):
    # The custom model was fine on the own server; on OpenAI itself it is not, whether the
    # request re-sends it or leaves it out.
    response, config = _clear_own_server(
        client, acme, cleared_base_url, stored_name=CUSTOM_MODEL, sent_name=sent_name
    )

    _assert_names_the_allowed_models(response)
    assert (config.base_url, config.transcription_model_name) == (OWN_SERVER, CUSTOM_MODEL)


@pytest.mark.parametrize("cleared_base_url", [None, ""], ids=["null", "blank"])
@pytest.mark.parametrize(
    ("stored_name", "sent_name"),
    [
        ("gpt-4o-mini-transcribe", "gpt-4o-mini-transcribe"),
        ("gpt-4o-mini-transcribe", OMITTED),
        (None, OMITTED),
    ],
    ids=["supported-name-resent", "supported-name-omitted", "no-name-omitted"],
)
def test_clearing_the_own_server_keeps_a_model_openai_supports(
    client, acme, cleared_base_url, stored_name, sent_name
):
    response, config = _clear_own_server(
        client, acme, cleared_base_url, stored_name=stored_name, sent_name=sent_name
    )

    assert response.status_code == 200, response.data
    assert (config.base_url, config.transcription_model_name) == (cleared_base_url, stored_name)
