"""GET /api/secrets/ and /usage/ report only what the caller may read."""

import pytest
from rest_framework.test import APIClient

from rbac.models import Organization
from rbac.models import OrganizationUser, Role, RolePermission
from rbac.models.enums import Permission, ResourceType
from tables.services.secrets import secret_service

pytestmark = pytest.mark.django_db


def _client_reading(
    *, org: Organization, django_user_model, email: str, resource_types: list[str]
):
    """An APIClient for a user whose role holds READ on `resource_types` plus secrets."""
    role = Role.objects.create(name=f"role-{email}", org=org, is_built_in=False)
    RolePermission.objects.create(
        role=role,
        resource_type=ResourceType.SECRETS.value,
        permissions=int(Permission.READ),
    )
    for resource_type in resource_types:
        RolePermission.objects.create(
            role=role, resource_type=resource_type, permissions=int(Permission.READ)
        )
    user = django_user_model.objects.create_user(email=email, password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=org, role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


@pytest.fixture
def secret(default_org):
    return secret_service.create(text="sk-live", org=default_org, name="OPENAI_KEY")


@pytest.fixture
def used_secret(secret, llm_config):
    llm_config.api_key_secret = secret
    llm_config.save(update_fields=["api_key_secret"])
    return secret


def _link_by_api_key(*, llm_config, secret):
    llm_config.api_key_secret = secret
    llm_config.save(update_fields=["api_key_secret"])


def _link_by_header_marker(*, llm_config, secret):
    llm_config.extra_headers = {"Authorization": f"Bearer epicstaff_secret({secret.name})"}
    llm_config.save(update_fields=["extra_headers"])


# A config may use the secret through its API-key FK or by naming it in a marker; the
# caller's permissions decide visibility the same way for both.
LINKS = [
    pytest.param(_link_by_api_key, id="api-key"),
    pytest.param(_link_by_header_marker, id="header-marker"),
]


@pytest.fixture
def unused_secret(default_org):
    return secret_service.create(text="unused", org=default_org, name="UNUSED_KEY")


def _row(*, response, secret_id):
    """The one list row for this secret, whether or not the response is paginated."""
    body = response.json()
    rows = body["results"] if isinstance(body, dict) else body
    return next(row for row in rows if row["id"] == secret_id)


# The secret is used by one LLM config: readable to an LLM-config reader, hidden
# (but still counted) for a caller who cannot read LLM configs.
VISIBILITY = [
    pytest.param(
        ResourceType.FLOWS.value,
        {"readable": 0, "hidden": 1},
        {"readable_total": 0, "hidden_total": 1, "category_keys": []},
        id="cannot-read-the-resource",
    ),
    pytest.param(
        ResourceType.LLM_CONFIGS.value,
        {"readable": 1, "hidden": 0},
        {"readable_total": 1, "hidden_total": 0, "category_keys": ["llm_configs"]},
        id="can-read-the-resource",
    ),
]


@pytest.mark.parametrize("link", LINKS)
@pytest.mark.parametrize("resource_type, usage_count, usage_detail", VISIBILITY)
def test_usage_reports_only_what_the_caller_may_read(
    default_org,
    django_user_model,
    secret,
    llm_config,
    link,
    resource_type,
    usage_count,
    usage_detail,
):
    link(llm_config=llm_config, secret=secret)
    used_secret = secret
    client = _client_reading(
        org=default_org,
        django_user_model=django_user_model,
        email=f"reader_{resource_type}@example.com",
        resource_types=[resource_type],
    )

    listed = client.get("/api/secrets/")
    retrieved = client.get(f"/api/secrets/{used_secret.pk}/")
    detail = client.get(f"/api/secrets/{used_secret.pk}/usage/").json()

    assert listed.status_code == 200
    assert _row(response=listed, secret_id=used_secret.pk)["usage_count"] == usage_count
    assert retrieved.json()["usage_count"] == usage_count
    assert {
        "readable_total": detail["readable_total"],
        "hidden_total": detail["hidden_total"],
        "category_keys": [category["key"] for category in detail["categories"]],
    } == usage_detail


def test_unused_secret_is_distinguishable_from_fully_hidden(
    default_org, django_user_model, used_secret, unused_secret
):
    """0/0 means unused, 0/1 means used but invisible."""
    client = _client_reading(
        org=default_org,
        django_user_model=django_user_model,
        email="states@example.com",
        resource_types=[ResourceType.FLOWS.value],
    )

    response = client.get("/api/secrets/")

    assert _row(response=response, secret_id=unused_secret.pk)["usage_count"] == {
        "readable": 0,
        "hidden": 0,
    }
