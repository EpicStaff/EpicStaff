from contextlib import contextmanager

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from rbac.identity.passwords.token_repository import PasswordResetTokenRepository
from rbac.models import ApiKey, OrganizationConfig, OrganizationUser
from rbac.models.enums import Permission, ResourceType

from user_audit import background, middleware
from user_audit.context import user_action_context

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

PASSWORD = "StrongPass123!"


@pytest.fixture
def admin_in_two_orgs(admin_acme, beta, role_member):
    OrganizationUser.objects.create(user=admin_acme, org=beta, role=role_member)
    return admin_acme


@pytest.fixture
def request_contexts(monkeypatch):
    """The user-action context of each request served, to read its `recorded` flag."""
    contexts = []

    @contextmanager
    def capturing(request):
        with user_action_context(request) as context:
            contexts.append(context)
            yield context

    monkeypatch.setattr(middleware, "user_action_context", capturing)
    return contexts


def _make_key(owner, org, name):
    return ApiKey.objects.create(
        name=name,
        key_type=ApiKey.KeyType.USER,
        prefix="es-test",
        key_hash=f"hash-{owner.pk}-{name}",
        created_by=owner,
        org=org,
    )


def _jwt_client(user):
    # Key creation is bound to the caller's session token, which force_authenticate lacks.
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")
    return client


def _login(client, email, password):
    return client.post(reverse("login"), {"email": email, "password": password}, format="json")


def _summary(events):
    return sorted((event.action, event.org_id, event.actor_email) for event in events)


def test_login_success_records_signed_in_in_each_org(
    api_client, admin_in_two_orgs, acme, beta, sent_events, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        response = _login(api_client, admin_in_two_orgs.email, PASSWORD)

    assert response.status_code == status.HTTP_200_OK
    email = admin_in_two_orgs.email
    assert _summary(sent_events) == sorted(
        [("signed_in", acme.id, email), ("signed_in", beta.id, email)]
    )
    assert {event.actor_user_id for event in sent_events} == {admin_in_two_orgs.id}


def test_login_wrong_password_records_sign_in_failed(
    api_client, admin_acme, acme, sent_events, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        response = _login(api_client, admin_acme.email, "not-the-password")

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert _summary(sent_events) == [("sign_in_failed", acme.id, admin_acme.email)]
    assert "not-the-password" not in repr(sent_events)


class _HeldJobs:
    """An executor that keeps each job, so a test can see the request did none of its work."""

    def __init__(self):
        self.jobs = []

    def submit(self, fn, /, *args, **kwargs):
        self.jobs.append((fn, args, kwargs))

    def run_all(self):
        for fn, args, kwargs in self.jobs:
            fn(*args, **kwargs)


def _queries_of_failed_login(api_client, email):
    with CaptureQueriesContext(connection) as queries:
        response = _login(api_client, email, "not-the-password")
    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    return len(queries)


def test_a_failed_login_does_the_same_work_whether_or_not_the_account_exists(
    api_client, admin_in_two_orgs, acme, beta, monkeypatch, sent_events,
    django_capture_on_commit_callbacks,
):
    held = _HeldJobs()
    monkeypatch.setattr(background, "executor", held)

    unknown = _queries_of_failed_login(api_client, "nobody@example.com")
    known = _queries_of_failed_login(api_client, admin_in_two_orgs.email)

    # The account's lookup and its per-org records wait for the job, after the response.
    assert known == unknown
    assert sent_events == []
    with django_capture_on_commit_callbacks(execute=True):
        held.run_all()
    assert _summary(sent_events) == sorted(
        [
            ("sign_in_failed", acme.id, admin_in_two_orgs.email),
            ("sign_in_failed", beta.id, admin_in_two_orgs.email),
        ]
    )


def test_login_unknown_email_records_nothing(
    api_client, admin_acme, sent_events, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        response = _login(api_client, "nobody@example.com", PASSWORD)

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert sent_events == []


def test_login_with_missing_password_records_nothing(
    api_client, admin_acme, sent_events, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        response = api_client.post(reverse("login"), {"email": admin_acme.email}, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert sent_events == []


def test_logout_records_signed_out(
    client_as, admin_in_two_orgs, acme, beta, sent_events, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        response = client_as(admin_in_two_orgs).post(reverse("logout"))

    assert response.status_code == status.HTTP_205_RESET_CONTENT
    email = admin_in_two_orgs.email
    assert _summary(sent_events) == sorted(
        [("signed_out", acme.id, email), ("signed_out", beta.id, email)]
    )


def test_admin_password_reset_records_password_reset_in_each_target_org(
    client_as,
    superadmin,
    admin_in_two_orgs,
    acme,
    beta,
    sent_events,
    django_capture_on_commit_callbacks,
):
    with django_capture_on_commit_callbacks(execute=True):
        response = client_as(superadmin).post(
            "/api/auth/admin/password-reset/",
            {"user_id": admin_in_two_orgs.id, "new_password": "BrandNewPass456!"},
            format="json",
        )

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert sorted((event.org_id, event.actor_email) for event in sent_events) == sorted(
        [(acme.id, superadmin.email), (beta.id, superadmin.email)]
    )
    for event in sent_events:
        assert (event.action, event.target_type, event.target_name) == (
            "password_reset",
            "user",
            admin_in_two_orgs.email,
        )


def test_change_role_records_updated_member_with_previous_role(
    client_as,
    admin_acme,
    acme,
    role_member,
    role_viewer,
    django_user_model,
    sent_events,
    django_capture_on_commit_callbacks,
):
    bob = django_user_model.objects.create_user(email="bob@example.com", password=PASSWORD)
    membership = OrganizationUser.objects.create(user=bob, org=acme, role=role_member)

    with django_capture_on_commit_callbacks(execute=True):
        response = client_as(admin_acme).patch(
            f"/api/admin/memberships/{membership.id}/",
            {"role_id": role_viewer.id},
            format="json",
        )

    assert response.status_code == status.HTTP_200_OK
    (event,) = sent_events
    assert (event.action, event.org_id, event.actor_email) == (
        "updated",
        acme.id,
        admin_acme.email,
    )
    assert (event.target_type, event.target_id, event.target_name) == (
        "member",
        str(membership.id),
        "bob@example.com",
    )
    assert event.previous_name == role_member.name


def test_change_role_to_the_same_role_records_nothing(
    request_contexts,
    client_as,
    admin_acme,
    acme,
    role_member,
    django_user_model,
    sent_events,
    django_capture_on_commit_callbacks,
):
    bob = django_user_model.objects.create_user(email="bob@example.com", password=PASSWORD)
    membership = OrganizationUser.objects.create(user=bob, org=acme, role=role_member)

    with django_capture_on_commit_callbacks(execute=True):
        client_as(admin_acme).patch(
            f"/api/admin/memberships/{membership.id}/",
            {"role_id": role_member.id},
            format="json",
        )

    assert sent_events == []
    assert request_contexts[-1].recorded is True


def test_add_member_records_created_member(
    client_as,
    admin_acme,
    acme,
    role_member,
    django_user_model,
    sent_events,
    django_capture_on_commit_callbacks,
):
    django_user_model.objects.create_user(email="new@example.com", password=PASSWORD)

    with django_capture_on_commit_callbacks(execute=True):
        response = client_as(admin_acme).post(
            "/api/admin/memberships/",
            {"org_id": acme.id, "email": "new@example.com", "role_id": role_member.id},
            format="json",
        )

    assert response.status_code == status.HTTP_201_CREATED
    (event,) = sent_events
    assert event.target_id == str(response.json()["id"])
    assert (event.action, event.org_id, event.target_type, event.target_name) == (
        "created",
        acme.id,
        "member",
        "new@example.com",
    )


def test_remove_member_records_deleted_member(
    client_as,
    admin_acme,
    acme,
    role_member,
    django_user_model,
    sent_events,
    django_capture_on_commit_callbacks,
):
    bob = django_user_model.objects.create_user(email="bob@example.com", password=PASSWORD)
    membership = OrganizationUser.objects.create(user=bob, org=acme, role=role_member)

    with django_capture_on_commit_callbacks(execute=True):
        response = client_as(admin_acme).delete(f"/api/admin/memberships/{membership.id}/")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    (event,) = sent_events
    assert event.target_id == str(membership.id)
    assert (event.action, event.org_id, event.target_type, event.target_name) == (
        "deleted",
        acme.id,
        "member",
        "bob@example.com",
    )


def test_role_create_update_and_delete_record_the_role_name(
    client_as, admin_acme, acme, sent_events, django_capture_on_commit_callbacks
):
    client = client_as(admin_acme)
    with django_capture_on_commit_callbacks(execute=True):
        created = client.post(
            "/api/admin/roles/",
            {"org_id": acme.id, "name": "Auditor", "description": "", "permissions": []},
            format="json",
        )
    assert created.status_code == status.HTTP_201_CREATED
    role_id = created.json()["id"]
    with django_capture_on_commit_callbacks(execute=True):
        client.patch(f"/api/admin/roles/{role_id}/", {"description": "Reads"}, format="json")
    with django_capture_on_commit_callbacks(execute=True):
        deleted = client.delete(f"/api/admin/roles/{role_id}/")
    assert deleted.status_code == status.HTTP_200_OK

    assert [(e.action, e.target_type, e.target_id, e.target_name, e.org_id) for e in sent_events] == [
        (action, "role", str(role_id), "Auditor", acme.id)
        for action in ("created", "updated", "deleted")
    ]


def test_role_duplicate_records_created_for_the_copy_only(
    client_as, admin_acme, acme, sent_events, django_capture_on_commit_callbacks
):
    client = client_as(admin_acme)
    source = client.post(
        "/api/admin/roles/", {"org_id": acme.id, "name": "Auditor", "permissions": []}, format="json"
    )
    sent_events.clear()

    with django_capture_on_commit_callbacks(execute=True):
        copied = client.post(
            f"/api/admin/roles/{source.json()['id']}/duplicate/", {"name": "Auditor copy"}, format="json"
        )

    assert copied.status_code == status.HTTP_201_CREATED, copied.content
    assert [(e.action, e.target_type, e.target_id, e.target_name, e.org_id) for e in sent_events] == [
        ("created", "role", str(copied.json()["id"]), "Auditor copy", acme.id)
    ]


def test_refused_role_duplicate_records_nothing(
    client_as, admin_acme, acme, sent_events, django_capture_on_commit_callbacks
):
    client = client_as(admin_acme)
    source = client.post(
        "/api/admin/roles/", {"org_id": acme.id, "name": "Auditor", "permissions": []}, format="json"
    )
    sent_events.clear()

    with django_capture_on_commit_callbacks(execute=True):
        refused = client.post(
            f"/api/admin/roles/{source.json()['id']}/duplicate/", {"name": "auditor"}, format="json"
        )

    assert refused.json()["code"] == "role_name_conflict"
    assert sent_events == []


def test_role_duplicate_refused_by_the_ceiling_records_nothing(
    client_as, admin_acme, custom_role_user, acme, sent_events, django_capture_on_commit_callbacks
):
    source = client_as(admin_acme).post(
        "/api/admin/roles/",
        {
            "org_id": acme.id,
            "name": "Flow cleaner",
            "permissions": [{"resource_type": "flows", "actions": ["read", "delete"]}],
        },
        format="json",
    )
    copier = custom_role_user(
        acme,
        "role-copier@example.com",
        {ResourceType.ROLES: Permission.READ | Permission.CREATE, ResourceType.FLOWS: Permission.READ},
    )
    sent_events.clear()

    with django_capture_on_commit_callbacks(execute=True):
        refused = client_as(copier).post(
            f"/api/admin/roles/{source.json()['id']}/duplicate/", {"name": "Cleaner copy"}, format="json"
        )

    assert refused.json()["code"] == "permission_escalation_denied"
    assert sent_events == []


@pytest.mark.parametrize(
    "change, expected",
    [
        ({"name": "Reviewer"}, [("renamed", "Reviewer", "Auditor")]),
        ({"description": "Reads flows"}, [("updated", "Auditor", None)]),
        (
            {"permissions": [{"resource_type": "flows", "actions": ["read", "update"]}]},
            [("updated", "Auditor", None)],
        ),
        (
            {"name": "Reviewer", "permissions": [], "keep_existing_item_actions": True},
            [("renamed", "Reviewer", "Auditor"), ("updated", "Reviewer", None)],
        ),
        (
            {
                "name": "Auditor",
                "description": "Reads",
                "permissions": [{"resource_type": "flows", "actions": ["read"]}],
            },
            [],
        ),
        (
            {
                "permissions": [
                    {"resource_type": "flows", "actions": ["read"]},
                    {"resource_type": "agents", "actions": []},
                ]
            },
            [],
        ),
    ],
    ids=[
        "rename",
        "description",
        "permissions",
        "rename-and-permissions",
        "unchanged",
        "unchanged-with-a-resource-granted-nothing",
    ],
)
def test_role_update_records_a_rename_and_other_changes_apart(
    change,
    expected,
    request_contexts,
    client_as,
    admin_acme,
    acme,
    sent_events,
    django_capture_on_commit_callbacks,
):
    client = client_as(admin_acme)
    created = client.post(
        "/api/admin/roles/",
        {
            "org_id": acme.id,
            "name": "Auditor",
            "description": "Reads",
            "permissions": [{"resource_type": "flows", "actions": ["read"]}],
        },
        format="json",
    )
    assert created.status_code == status.HTTP_201_CREATED, created.content
    role_id = created.json()["id"]
    sent_events.clear()

    with django_capture_on_commit_callbacks(execute=True):
        response = client.patch(f"/api/admin/roles/{role_id}/", change, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert all(event.route is None for event in sent_events)
    assert [
        (event.action, event.target_name, event.previous_name) for event in sent_events
    ] == expected
    assert all(event.target_id == str(role_id) for event in sent_events)
    assert request_contexts[-1].recorded is True


def test_api_key_create_records_created_in_the_keys_org_only(
    admin_in_two_orgs, beta, sent_events, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        response = _jwt_client(admin_in_two_orgs).post(
            "/api/profile/api-keys/", {"name": "mcp-laptop", "org_id": beta.id}, format="json"
        )

    assert response.status_code == status.HTTP_201_CREATED, response.content
    key = ApiKey.objects.get(name="mcp-laptop")
    assert [
        (e.action, e.org_id, e.target_type, e.target_id, e.target_name) for e in sent_events
    ] == [("created", beta.id, "API key", str(key.id), "mcp-laptop")]


def test_api_key_revoke_records_updated_once(
    request_contexts,
    admin_acme, acme, sent_events, django_capture_on_commit_callbacks
):
    client = _jwt_client(admin_acme)
    key_id = client.post(
        "/api/profile/api-keys/", {"name": "ci", "org_id": acme.id}, format="json"
    ).json()["id"]
    sent_events.clear()

    with django_capture_on_commit_callbacks(execute=True):
        client.post(f"/api/profile/api-keys/{key_id}/revoke/")
        client.post(f"/api/profile/api-keys/{key_id}/revoke/")

    assert [(e.action, e.org_id, e.target_id, e.target_name) for e in sent_events] == [
        ("updated", acme.id, str(key_id), "ci")
    ]
    # The repeat revoke changed nothing, yet its request counts as handled.
    assert request_contexts[-1].recorded is True


def test_api_key_delete_records_deleted_with_the_key_name(
    admin_acme, acme, sent_events, django_capture_on_commit_callbacks
):
    client = _jwt_client(admin_acme)
    key_id = client.post(
        "/api/profile/api-keys/", {"name": "ci", "org_id": acme.id}, format="json"
    ).json()["id"]
    sent_events.clear()

    with django_capture_on_commit_callbacks(execute=True):
        response = client.delete(f"/api/profile/api-keys/{key_id}/")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert [(e.action, e.org_id, e.target_id, e.target_name) for e in sent_events] == [
        ("deleted", acme.id, str(key_id), "ci")
    ]


def test_admin_revoke_and_delete_record_in_the_keys_org_only(
    client_as,
    admin_acme,
    member_only,
    acme,
    beta,
    role_member,
    sent_events,
    django_capture_on_commit_callbacks,
):
    # The owner also belongs to beta, where the acme admin has no say.
    OrganizationUser.objects.create(user=member_only, org=beta, role=role_member)
    key = _make_key(member_only, acme, "owned")
    client = client_as(admin_acme)

    with django_capture_on_commit_callbacks(execute=True):
        assert client.post(f"/api/admin/api-keys/{key.id}/revoke/").status_code == 200
        assert client.post(f"/api/admin/api-keys/{key.id}/revoke/").status_code == 200
        assert client.delete(f"/api/admin/api-keys/{key.id}/").status_code == 204

    assert [
        (e.action, e.org_id, e.target_id, e.target_name, e.actor_email) for e in sent_events
    ] == [
        (action, acme.id, str(key.id), "owned", admin_acme.email)
        for action in ("updated", "deleted")
    ]


def test_password_reset_confirm_records_password_reset_in_the_users_active_orgs(
    api_client,
    admin_in_two_orgs,
    acme,
    beta,
    sent_events,
    django_capture_on_commit_callbacks,
):
    beta.is_active = False
    beta.save(update_fields=["is_active"])
    _, raw_token = PasswordResetTokenRepository().create_for_user(admin_in_two_orgs)

    with django_capture_on_commit_callbacks(execute=True):
        response = api_client.post(
            reverse("password_reset_confirm"),
            {"token": raw_token, "new_password": "BrandNewPass456!"},
            format="json",
        )

    assert response.status_code == status.HTTP_200_OK
    assert [
        (e.action, e.org_id, e.actor_email, e.target_type, e.target_id, e.target_name)
        for e in sent_events
    ] == [
        (
            "password_reset",
            acme.id,
            admin_in_two_orgs.email,
            "user",
            str(admin_in_two_orgs.id),
            admin_in_two_orgs.email,
        )
    ]


def test_retention_change_records_updated_organization(
    client_as, admin_acme, acme, sent_events, django_capture_on_commit_callbacks
):
    OrganizationConfig.objects.create(org=acme)

    with django_capture_on_commit_callbacks(execute=True):
        response = client_as(admin_acme).patch(
            f"/api/admin/organizations/{acme.id}/retention/",
            {"sessions_days": 90},
            format="json",
        )

    assert response.status_code == status.HTTP_200_OK
    (event,) = sent_events
    assert (event.action, event.org_id, event.target_type, event.target_name) == (
        "updated",
        acme.id,
        "organization",
        acme.name,
    )


def test_retention_resent_unchanged_records_nothing_but_marks_the_request_handled(
    request_contexts,
    client_as,
    admin_acme,
    acme,
    sent_events,
    django_capture_on_commit_callbacks,
):
    OrganizationConfig.objects.create(org=acme, retention_sessions_days=90)

    with django_capture_on_commit_callbacks(execute=True):
        response = client_as(admin_acme).patch(
            f"/api/admin/organizations/{acme.id}/retention/",
            {"sessions_days": 90},
            format="json",
        )

    assert response.status_code == status.HTTP_200_OK
    assert sent_events == []
    assert request_contexts[-1].recorded is True


def test_organization_rename_to_the_same_name_records_nothing_but_marks_handled(
    request_contexts, client_as, admin_acme, acme, sent_events, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        response = client_as(admin_acme).patch(
            f"/api/admin/organizations/{acme.id}/", {"name": acme.name}, format="json"
        )

    assert response.status_code == status.HTTP_200_OK
    assert sent_events == []
    assert request_contexts[-1].recorded is True


def test_organization_rename_records_renamed_with_previous_name(
    client_as, admin_acme, acme, sent_events, django_capture_on_commit_callbacks
):
    previous_name = acme.name

    with django_capture_on_commit_callbacks(execute=True):
        response = client_as(admin_acme).patch(
            f"/api/admin/organizations/{acme.id}/", {"name": "Acme Renamed"}, format="json"
        )

    assert response.status_code == status.HTTP_200_OK
    (event,) = sent_events
    assert (event.action, event.target_type, event.target_name, event.previous_name) == (
        "renamed",
        "organization",
        "Acme Renamed",
        previous_name,
    )


def test_role_update_dry_run_records_nothing(
    request_contexts, client_as, admin_acme, acme, sent_events, django_capture_on_commit_callbacks
):
    client = client_as(admin_acme)
    created = client.post(
        "/api/admin/roles/",
        {"org_id": acme.id, "name": "Auditor", "description": "", "permissions": []},
        format="json",
    )
    assert created.status_code == status.HTTP_201_CREATED, created.content
    sent_events.clear()

    with django_capture_on_commit_callbacks(execute=True):
        response = client.patch(
            f"/api/admin/roles/{created.json()['id']}/?dry_run=true",
            {"name": "Reviewer", "description": "Reads"},
            format="json",
        )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert sent_events == []
    assert request_contexts[-1].recorded is True
