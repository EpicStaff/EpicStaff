"""RBAC/org-scoping on the three provider realtime-config
endpoints (OpenAI / ElevenLabs / Gemini) and their org-scoped secret references.

Follows the org_a/org_b + client_member pattern from
test_org_scoping_global_runtime.py.
"""

import itertools

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from tables.models.realtime_models import (
    ElevenLabsRealtimeConfig,
    GeminiRealtimeConfig,
    OpenAIRealtimeConfig,
)
from rbac.models import Organization, OrganizationUser, Role
from rbac.models.enums import BuiltInRole
from tables.services.secrets import secret_service

_secret_name_counter = itertools.count()


def _make_secret(org, text):
    return secret_service.create(
        text=text,
        org=org,
        name=f"realtime-provider-test-secret-{next(_secret_name_counter)}",
    )


@pytest.fixture
def org_b(db):
    return Organization.objects.create(name="Org B")


def _org_admin(django_user_model, org, email):
    role = Role.objects.get(
        name=BuiltInRole.ORG_ADMIN, is_built_in=True, org__isnull=True
    )
    user = django_user_model.objects.create_user(email=email, password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=org, role=role)
    return user


def _client(user, org):
    c = APIClient()
    c.force_authenticate(user=user)
    c.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return c


@pytest.fixture
def client_org_b(db, django_user_model, org_b):
    return _client(
        _org_admin(django_user_model, org_b, "orgb-admin@example.com"), org_b
    )


# ---------------------------------------------------------------------------
# Per-model config (url basename, model class, minimal create payload)
# ---------------------------------------------------------------------------

CONFIG_CASES = [
    pytest.param(
        "openairealtimeconfig",
        OpenAIRealtimeConfig,
        {"custom_name": "openai-cfg"},
        id="openai",
    ),
    pytest.param(
        "elevenlabsrealtimeconfig",
        ElevenLabsRealtimeConfig,
        {"custom_name": "elevenlabs-cfg"},
        id="elevenlabs",
    ),
    pytest.param(
        "geminirealtimeconfig",
        GeminiRealtimeConfig,
        {"custom_name": "gemini-cfg"},
        id="gemini",
    ),
]


@pytest.mark.django_db
@pytest.mark.parametrize("basename, model, payload", CONFIG_CASES)
def test_provider_configs_are_visible_and_editable_only_in_their_org(
    auth_client, client_org_b, default_org, org_b, basename, model, payload
):
    own = model.objects.create(org=default_org, **payload)
    theirs = model.objects.create(org=org_b, **payload)

    listed = auth_client.get(reverse(f"{basename}-list"))

    assert listed.status_code == 200
    assert {row["id"] for row in listed.data["results"]} == {own.id}
    assert auth_client.get(reverse(f"{basename}-detail", args=[own.pk])).status_code == 200
    assert auth_client.get(reverse(f"{basename}-detail", args=[theirs.pk])).status_code == 404
    # A member of org_b cannot edit a config owned by another org.
    patched = client_org_b.patch(reverse(f"{basename}-detail", args=[own.pk]), {"custom_name": "hacked"}, format="json")
    assert patched.status_code == 404
    own.refresh_from_db()
    assert own.custom_name != "hacked"


# ---------------------------------------------------------------------------
# api_key / transcription_api_key are no longer raw
# plaintext fields; each config references an existing org-scoped `Secret`
# by id (api_key_secret_id / transcription_api_key_secret_id), matching
# TwilioChannel.auth_token_secret_id exactly. The plaintext itself never
# appears in a request or response body — only the Secret's pk does — and
# an OrgScopedPrimaryKeyRelatedField means a Secret from another org is
# simply invisible (rejected as "does not exist"), never leaked or reused.
# ---------------------------------------------------------------------------

SECRET_FIELD_CASES = [
    pytest.param(
        "openairealtimeconfig",
        OpenAIRealtimeConfig,
        {"custom_name": "openai-cfg"},
        "api_key_secret_id",
        "api_key_secret",
        id="openai-api_key_secret_id",
    ),
    pytest.param(
        "openairealtimeconfig",
        OpenAIRealtimeConfig,
        {"custom_name": "openai-cfg"},
        "transcription_api_key_secret_id",
        "transcription_api_key_secret",
        id="openai-transcription_api_key_secret_id",
    ),
    pytest.param(
        "elevenlabsrealtimeconfig",
        ElevenLabsRealtimeConfig,
        {"custom_name": "elevenlabs-cfg"},
        "api_key_secret_id",
        "api_key_secret",
        id="elevenlabs-api_key_secret_id",
    ),
    pytest.param(
        "geminirealtimeconfig",
        GeminiRealtimeConfig,
        {"custom_name": "gemini-cfg"},
        "api_key_secret_id",
        "api_key_secret",
        id="gemini-api_key_secret_id",
    ),
]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "basename, model, payload, secret_field, fk_field", SECRET_FIELD_CASES
)
def test_provider_config_create_accepts_own_org_secret_id(
    auth_client, default_org, basename, model, payload, secret_field, fk_field
):
    secret = _make_secret(default_org, "sk-supersecretvalue1234")
    url = reverse(f"{basename}-list")
    resp = auth_client.post(url, {**payload, secret_field: secret.id}, format="json")
    assert resp.status_code == 201, resp.data
    assert resp.data[secret_field] == secret.id
    assert "sk-supersecretvalue1234" not in str(resp.data)

    instance = model.objects.get(pk=resp.data["id"])
    assert getattr(instance, f"{fk_field}_id") == secret.id


@pytest.mark.django_db
@pytest.mark.parametrize(
    "basename, model, payload, secret_field, fk_field", SECRET_FIELD_CASES
)
def test_provider_config_create_rejects_cross_org_secret_id(
    auth_client, default_org, org_b, basename, model, payload, secret_field, fk_field
):
    cross_org_secret = _make_secret(org_b, "org-b-secret")
    url = reverse(f"{basename}-list")
    resp = auth_client.post(
        url, {**payload, secret_field: cross_org_secret.id}, format="json"
    )
    assert resp.status_code == 400, resp.data
    assert "does not exist" in str(resp.data).lower()
