from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
from ai_models.domain.specs import ModelKind
from ai_models.models import OrganizationModelPolicy
from ai_models.repository import CatalogRepository
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rbac.access.gates import RestrictApiKeyToUserKeyReads
from rbac.models import OrganizationUser, Role, RolePermission
from rbac.models.enums import Permission
from rest_framework import status
from rest_framework.test import APIClient
from src.shared.models import UserAction
from user_audit import recorder

from tests.error_envelope import attr_details, error_codes
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

GPT_41 = {"provider": "openai", "model": "gpt-4.1"}
GPT_41_MINI = {"provider": "openai", "model": "gpt-4.1-mini"}
GEMINI_FLASH = {"provider": "gemini", "model": "gemini/gemini-2.5-flash"}
EMBEDDING_SMALL = {"provider": "openai", "model": "text-embedding-3-small"}
LIST_FIELDS = (
    "granted_llm_models",
    "granted_embedding_models",
    "enabled_llm_models",
    "enabled_embedding_models",
)


def policy_url(org_id):
    return f"/api/admin/organizations/{org_id}/model-policy/"


def models_url(org_id, kind, tier):
    return f"/api/admin/organizations/{org_id}/model-policy/models/?kind={kind}&tier={tier}"


def stored_policy(org):
    return OrganizationModelPolicy.objects.filter(org=org).first()


def make_organizations_role_user(django_user_model, org, email, permissions):
    role = Role.objects.create(name=f"custom-{email}", org=org, is_built_in=False)
    RolePermission.objects.create(
        role=role, resource_type="organizations", permissions=int(permissions)
    )
    user = django_user_model.objects.create_user(email=email, password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=org, role=role)
    return user


@pytest.fixture
def sent_events(monkeypatch, settings):
    settings.USER_AUDIT_TRAIL_ENABLED = True
    events = []
    monkeypatch.setattr(
        recorder, "get_user_audit_sender", lambda: MagicMock(send=events.extend)
    )
    return events


# ---- GET ----


@pytest.mark.django_db
def test_get_defaults_without_row(client_as, admin_acme, acme):
    response = client_as(admin_acme).get(policy_url(acme.id))

    assert response.status_code == status.HTTP_200_OK
    body = response.json()
    assert all(body[field] is None for field in LIST_FIELDS)
    assert body["custom_models_allowed"] is True
    assert body["updated_at"] is None
    assert body["updated_by"] is None
    assert body["catalog_counts"]["llm"] > 0
    assert body["catalog_counts"]["embedding"] > 0
    assert stored_policy(acme) is None


@pytest.mark.django_db
def test_get_returns_the_stored_policy(client_as, admin_acme, acme):
    OrganizationModelPolicy.objects.create(
        org=acme, granted_llm_models=[GPT_41], enabled_llm_models=[], custom_models_allowed=False
    )

    body = client_as(admin_acme).get(policy_url(acme.id)).json()

    assert body["granted_llm_models"] == [GPT_41]
    assert body["enabled_llm_models"] == []
    assert body["granted_embedding_models"] is None
    assert body["custom_models_allowed"] is False


# ---- PATCH: who may write what ----


@pytest.mark.django_db
def test_superadmin_sets_granted_and_switch(client_as, superadmin, acme):
    response = client_as(superadmin).patch(
        policy_url(acme.id),
        {
            "granted_llm_models": [GPT_41, GPT_41_MINI],
            "granted_embedding_models": [],
            "custom_models_allowed": False,
        },
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK
    body = response.json()
    assert body["granted_llm_models"] == [GPT_41, GPT_41_MINI]
    assert body["granted_embedding_models"] == []
    assert body["custom_models_allowed"] is False
    assert body["pruned"] == {"llm": 0, "embedding": 0}
    assert body["updated_by"]["id"] == superadmin.id
    assert body["updated_at"] is not None
    policy = stored_policy(acme)
    assert policy.granted_llm_models == [GPT_41, GPT_41_MINI]
    assert policy.granted_embedding_models == []
    assert policy.custom_models_allowed is False
    assert policy.updated_by_id == superadmin.id
    assert policy.updated_at is not None
    assert policy.created_by_id == superadmin.id


@pytest.mark.django_db
def test_superadmin_may_also_set_enabled(client_as, superadmin, acme):
    response = client_as(superadmin).patch(
        policy_url(acme.id),
        {"granted_llm_models": [GPT_41, GPT_41_MINI], "enabled_llm_models": [GPT_41]},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK
    assert stored_policy(acme).enabled_llm_models == [GPT_41]


@pytest.mark.django_db
def test_org_admin_sets_enabled_within_granted(client_as, admin_acme, acme):
    OrganizationModelPolicy.objects.create(org=acme, granted_llm_models=[GPT_41, GPT_41_MINI])

    response = client_as(admin_acme).patch(
        policy_url(acme.id),
        {"enabled_llm_models": [GPT_41_MINI], "enabled_embedding_models": [EMBEDDING_SMALL]},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["enabled_llm_models"] == [GPT_41_MINI]
    policy = stored_policy(acme)
    assert policy.enabled_llm_models == [GPT_41_MINI]
    # Granted embedding list is null: everything is granted.
    assert policy.enabled_embedding_models == [EMBEDDING_SMALL]
    assert policy.updated_by_id == admin_acme.id


@pytest.mark.django_db
@pytest.mark.parametrize(
    "body",
    [
        {"granted_llm_models": [GPT_41]},
        {"granted_embedding_models": None},
        {"custom_models_allowed": False},
        {"enabled_llm_models": [GPT_41], "custom_models_allowed": True},
    ],
)
def test_org_admin_cannot_set_granted_or_switch(client_as, admin_acme, acme, body):
    response = client_as(admin_acme).patch(policy_url(acme.id), body, format="json")

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert error_codes(response.json()) == ["permission_denied"]
    assert stored_policy(acme) is None


@pytest.mark.django_db
def test_null_enabled_list_means_everything_granted(client_as, admin_acme, acme):
    OrganizationModelPolicy.objects.create(
        org=acme, granted_llm_models=[GPT_41], enabled_llm_models=[GPT_41]
    )

    response = client_as(admin_acme).patch(
        policy_url(acme.id), {"enabled_llm_models": None}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK
    assert stored_policy(acme).enabled_llm_models is None


# ---- PATCH: validation ----


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("stored_granted", "body", "refused_entry"),
    [
        ([GPT_41], {"enabled_llm_models": [GPT_41_MINI]}, GPT_41_MINI),
        ([], {"enabled_llm_models": [GPT_41]}, GPT_41),
        # The same request shrinks granted and asks for an entry it no longer grants.
        (
            [GPT_41, GPT_41_MINI],
            {"granted_llm_models": [GPT_41], "enabled_llm_models": [GPT_41_MINI]},
            GPT_41_MINI,
        ),
    ],
)
def test_enabled_outside_granted_is_refused(
    client_as, superadmin, acme, stored_granted, body, refused_entry
):
    OrganizationModelPolicy.objects.create(org=acme, granted_llm_models=stored_granted)

    response = client_as(superadmin).patch(policy_url(acme.id), body, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    (error,) = response.json()["errors"]
    assert (error["attr"], error["detail"]) == ("enabled_llm_models", "Not in the granted models.")
    # The refused entry is not echoed back.
    assert refused_entry["model"] not in response.content.decode()
    policy = stored_policy(acme)
    assert policy.granted_llm_models == stored_granted
    assert policy.enabled_llm_models is None


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("field", "entry"),
    [
        ("enabled_llm_models", {"provider": "openai", "model": "gpt-does-not-exist"}),
        ("enabled_llm_models", {"provider": "no-such-provider", "model": "gpt-4.1"}),
        # An embedding model is unknown as an LLM.
        ("enabled_llm_models", EMBEDDING_SMALL),
        ("enabled_embedding_models", GPT_41),
        ("enabled_llm_models", {"provider": "openai"}),
        ("enabled_llm_models", "gpt-4.1"),
    ],
)
def test_unknown_entry_is_refused(client_as, admin_acme, acme, field, entry):
    response = client_as(admin_acme).patch(
        policy_url(acme.id), {field: [GPT_41, entry] if field == "enabled_llm_models" else [entry]},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    (error,) = response.json()["errors"]
    kind = "llm" if field == "enabled_llm_models" else "embedding"
    assert (error["attr"], error["detail"]) == (field, f"Not a catalog {kind} model.")
    assert stored_policy(acme) is None


@pytest.mark.django_db
def test_several_unknown_entries_in_one_field_give_one_error(client_as, admin_acme, acme):
    response = client_as(admin_acme).patch(
        policy_url(acme.id),
        {
            "enabled_llm_models": [
                {"provider": "openai", "model": "gpt-does-not-exist"},
                {"provider": "openai", "model": "gpt-also-missing"},
            ]
        },
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert attr_details(response.json()) == [
        {"attr": "enabled_llm_models", "detail": "Not a catalog llm model."}
    ]
    assert "gpt-also-missing" not in response.content.decode()
    assert stored_policy(acme) is None


@pytest.mark.django_db
@pytest.mark.parametrize("value", [{"provider": "openai", "model": "gpt-4.1"}, "all", 5])
def test_list_field_that_is_not_a_list_or_null_is_refused(client_as, admin_acme, acme, value):
    response = client_as(admin_acme).patch(
        policy_url(acme.id), {"enabled_llm_models": value}, format="json"
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["errors"][0]["attr"] == "enabled_llm_models"


@pytest.mark.django_db
@pytest.mark.parametrize("value", ["false", 0, None])
def test_custom_models_switch_must_be_a_boolean(client_as, superadmin, acme, value):
    response = client_as(superadmin).patch(
        policy_url(acme.id), {"custom_models_allowed": value}, format="json"
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert attr_details(response.json()) == [
        {"attr": "custom_models_allowed", "detail": "Must be true or false."}
    ]


@pytest.mark.django_db
@pytest.mark.parametrize("body", [{}, {"name": "renamed"}])
def test_body_without_a_policy_field_is_refused(client_as, admin_acme, acme, body):
    response = client_as(admin_acme).patch(policy_url(acme.id), body, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    (error,) = response.json()["errors"]
    assert error["attr"] is None
    assert error["detail"].startswith("Send at least one of:")
    assert stored_policy(acme) is None


@pytest.mark.django_db
def test_alias_provider_is_stored_canonical(client_as, superadmin, acme):
    response = client_as(superadmin).patch(
        policy_url(acme.id),
        {"granted_llm_models": [{"provider": "google_ai", "model": "gemini-2.5-flash"}]},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK
    assert stored_policy(acme).granted_llm_models == [GEMINI_FLASH]


@pytest.mark.django_db
def test_duplicate_entries_are_stored_once(client_as, superadmin, acme):
    response = client_as(superadmin).patch(
        policy_url(acme.id),
        {
            "granted_llm_models": [
                GPT_41,
                GEMINI_FLASH,
                GPT_41,
                {"provider": "google_ai", "model": "gemini/gemini-2.5-flash"},
            ]
        },
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK
    assert stored_policy(acme).granted_llm_models == [GPT_41, GEMINI_FLASH]


# ---- PATCH: pruning ----


@pytest.mark.django_db
def test_shrinking_granted_prunes_enabled(client_as, superadmin, acme):
    OrganizationModelPolicy.objects.create(
        org=acme,
        granted_llm_models=[GPT_41, GPT_41_MINI],
        enabled_llm_models=[GPT_41, GPT_41_MINI],
        granted_embedding_models=[EMBEDDING_SMALL],
        enabled_embedding_models=[EMBEDDING_SMALL],
    )
    client = client_as(superadmin)

    first = client.patch(policy_url(acme.id), {"granted_llm_models": [GPT_41]}, format="json")
    emptied = client.patch(policy_url(acme.id), {"granted_embedding_models": []}, format="json")

    assert first.status_code == status.HTTP_200_OK
    assert first.json()["pruned"] == {"llm": 1, "embedding": 0}
    assert first.json()["enabled_llm_models"] == [GPT_41]
    assert emptied.json()["pruned"] == {"llm": 0, "embedding": 1}
    policy = stored_policy(acme)
    assert policy.enabled_llm_models == [GPT_41]
    assert policy.enabled_embedding_models == []


@pytest.mark.django_db
def test_granted_back_to_all_leaves_enabled_untouched(client_as, superadmin, acme):
    OrganizationModelPolicy.objects.create(
        org=acme, granted_llm_models=[GPT_41], enabled_llm_models=[GPT_41]
    )

    response = client_as(superadmin).patch(
        policy_url(acme.id), {"granted_llm_models": None}, format="json"
    )

    assert response.json()["pruned"] == {"llm": 0, "embedding": 0}
    assert stored_policy(acme).enabled_llm_models == [GPT_41]


@pytest.mark.django_db
def test_granted_all_then_restricted_prunes_again(client_as, superadmin, admin_acme, acme):
    OrganizationModelPolicy.objects.create(org=acme, granted_llm_models=[GPT_41, GPT_41_MINI])
    superadmin_client = client_as(superadmin)
    superadmin_client.patch(policy_url(acme.id), {"granted_llm_models": None}, format="json")
    client_as(admin_acme).patch(
        policy_url(acme.id), {"enabled_llm_models": [GPT_41, GEMINI_FLASH]}, format="json"
    )

    response = superadmin_client.patch(
        policy_url(acme.id), {"granted_llm_models": [GPT_41_MINI]}, format="json"
    )

    assert response.json()["pruned"] == {"llm": 2, "embedding": 0}
    assert stored_policy(acme).enabled_llm_models == []


@pytest.mark.django_db
def test_update_locks_the_row(client_as, admin_acme, acme):
    OrganizationModelPolicy.objects.create(org=acme)

    with CaptureQueriesContext(connection) as queries:
        response = client_as(admin_acme).patch(
            policy_url(acme.id), {"enabled_llm_models": [GPT_41]}, format="json"
        )

    assert response.status_code == status.HTTP_200_OK
    assert any(
        "organizationmodelpolicy" in query["sql"] and "FOR UPDATE" in query["sql"]
        for query in queries.captured_queries
    )


# ---- audit ----


@pytest.mark.django_db
def test_change_is_recorded_in_user_audit(
    client_as, admin_acme, acme, sent_events, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        response = client_as(admin_acme).patch(
            policy_url(acme.id), {"enabled_llm_models": [GPT_41]}, format="json"
        )

    assert response.status_code == status.HTTP_200_OK
    assert [(event.action, event.org_id, event.target_type, event.target_name) for event in sent_events] == [
        (UserAction.UPDATED, acme.id, "organization", acme.name)
    ]


@pytest.mark.django_db
def test_unchanged_patch_records_nothing(
    client_as, admin_acme, acme, sent_events, django_capture_on_commit_callbacks
):
    OrganizationModelPolicy.objects.create(org=acme, enabled_llm_models=[GPT_41])

    with django_capture_on_commit_callbacks(execute=True):
        response = client_as(admin_acme).patch(
            policy_url(acme.id), {"enabled_llm_models": [GPT_41]}, format="json"
        )

    assert response.status_code == status.HTTP_200_OK
    assert sent_events == []


# ---- access ----


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["get", "patch", "models"])
def test_member_of_other_org_gets_404(client_as, admin_acme, beta, method):
    client = client_as(admin_acme)

    if method == "get":
        response = client.get(policy_url(beta.id))
    elif method == "patch":
        response = client.patch(policy_url(beta.id), {"enabled_llm_models": []}, format="json")
    else:
        response = client.get(models_url(beta.id, "llm", "enabled"))

    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert error_codes(response.json()) == ["organization_not_found"]
    assert stored_policy(beta) is None


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["get", "patch", "models"])
def test_member_without_organizations_permission_is_denied(client_as, member_only, acme, method):
    client = client_as(member_only)

    if method == "get":
        response = client.get(policy_url(acme.id))
    elif method == "patch":
        response = client.patch(policy_url(acme.id), {"enabled_llm_models": []}, format="json")
    else:
        response = client.get(models_url(acme.id, "llm", "enabled"))

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert stored_policy(acme) is None


@pytest.mark.django_db
def test_reader_without_update_cannot_patch(client_as, django_user_model, acme):
    reader = make_organizations_role_user(django_user_model, acme, "policy-reader@example.com", Permission.READ)

    get_response = client_as(reader).get(policy_url(acme.id))
    patch_response = client_as(reader).patch(
        policy_url(acme.id), {"enabled_llm_models": []}, format="json"
    )

    assert get_response.status_code == status.HTTP_200_OK
    assert patch_response.status_code == status.HTTP_403_FORBIDDEN
    assert stored_policy(acme) is None


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["get", "patch", "models"])
def test_superadmin_gets_404_for_missing_org(client_as, superadmin, method):
    client = client_as(superadmin)

    if method == "get":
        response = client.get(policy_url(999_999))
    elif method == "patch":
        response = client.patch(policy_url(999_999), {"enabled_llm_models": []}, format="json")
    else:
        response = client.get(models_url(999_999, "llm", "granted"))

    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert error_codes(response.json()) == ["organization_not_found"]


@pytest.mark.django_db
def test_api_key_cannot_write(issue_api_key, admin_acme, acme):
    raw_key, _ = issue_api_key(user=admin_acme, name="model-policy-user-key")
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=raw_key)

    read = client.get(policy_url(acme.id))
    write = client.patch(policy_url(acme.id), {"enabled_llm_models": []}, format="json")

    assert read.status_code == status.HTTP_200_OK
    assert write.status_code == status.HTTP_403_FORBIDDEN
    assert write.json()["errors"][0]["detail"] == RestrictApiKeyToUserKeyReads.write_message
    assert stored_policy(acme) is None


@pytest.mark.django_db
def test_api_key_cannot_read_another_org(issue_api_key, superadmin, acme, beta):
    raw_key, _ = issue_api_key(user=superadmin, org=acme, name="model-policy-superadmin-key")
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=raw_key)

    response = client.get(policy_url(beta.id))

    assert response.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.django_db
def test_unauthenticated_request_is_401(acme):
    assert APIClient().get(policy_url(acme.id)).status_code == status.HTTP_401_UNAUTHORIZED


# ---- models/ read ----


@pytest.mark.django_db
def test_models_read_returns_catalog_for_granted_and_granted_for_enabled(
    client_as, admin_acme, acme
):
    OrganizationModelPolicy.objects.create(
        org=acme, granted_llm_models=[GPT_41_MINI, GEMINI_FLASH, GPT_41]
    )
    client = client_as(admin_acme)
    llm_count = client.get(policy_url(acme.id)).json()["catalog_counts"]["llm"]

    catalog = client.get(models_url(acme.id, "llm", "granted"))
    enabled = client.get(models_url(acme.id, "llm", "enabled"))

    assert catalog.status_code == status.HTTP_200_OK
    catalog_by_provider = {item["provider"]: item for item in catalog.json()}
    assert catalog_by_provider["anthropic"]["label"] == "Anthropic"
    assert {"gpt-4.1", "gpt-4.1-mini"} <= set(catalog_by_provider["openai"]["models"])
    assert "text-embedding-3-small" not in catalog_by_provider["openai"]["models"]
    assert all(item["models"] for item in catalog.json())
    assert sum(len(item["models"]) for item in catalog.json()) == llm_count

    assert enabled.status_code == status.HTTP_200_OK
    assert sorted(enabled.json(), key=lambda item: item["provider"]) == [
        {"provider": "gemini", "label": "Gemini", "models": ["gemini/gemini-2.5-flash"]},
        {"provider": "openai", "label": "OpenAI", "models": ["gpt-4.1", "gpt-4.1-mini"]},
    ]


@pytest.mark.django_db
def test_models_read_lists_a_deprecated_catalog_model(client_as, superadmin, acme):
    today = datetime.now(UTC).date()
    deprecated = next(
        model.name
        for model in CatalogRepository.default().models(ModelKind.LLM, "openai", include_deprecated=True)
        if model.deprecation_date is not None and model.deprecation_date < today
    )
    # Granted before it was deprecated: the editor must still show it, or saving drops it.
    OrganizationModelPolicy.objects.create(
        org=acme, granted_llm_models=[{"provider": "openai", "model": deprecated}]
    )
    client = client_as(superadmin)

    granted = client.get(models_url(acme.id, "llm", "granted")).json()
    enabled = client.get(models_url(acme.id, "llm", "enabled")).json()
    llm_count = client.get(policy_url(acme.id)).json()["catalog_counts"]["llm"]

    openai_models = next(item["models"] for item in granted if item["provider"] == "openai")
    assert deprecated in openai_models
    assert sum(len(item["models"]) for item in granted) == llm_count
    assert enabled == [{"provider": "openai", "label": "OpenAI", "models": [deprecated]}]


@pytest.mark.django_db
@pytest.mark.parametrize("policy", [None, {"granted_embedding_models": None}])
def test_models_read_for_enabled_is_the_whole_catalog_when_granted_is_all(
    client_as, admin_acme, acme, policy
):
    if policy is not None:
        OrganizationModelPolicy.objects.create(org=acme, **policy)
    client = client_as(admin_acme)

    enabled = client.get(models_url(acme.id, "embedding", "enabled"))
    catalog = client.get(models_url(acme.id, "embedding", "granted"))

    assert enabled.status_code == status.HTTP_200_OK
    assert enabled.json() == catalog.json()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "query", ["kind=llm", "tier=granted", "kind=transcription&tier=granted", "kind=llm&tier=all"]
)
def test_models_read_needs_a_valid_kind_and_tier(client_as, admin_acme, acme, query):
    response = client_as(admin_acme).get(f"{policy_url(acme.id)}models/?{query}")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
