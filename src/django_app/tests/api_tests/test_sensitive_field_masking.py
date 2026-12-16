import pytest
from rest_framework.test import APIClient

from tables.models import Secret
from ai_models.models import EmbeddingConfig, EmbeddingModel, LLMConfig, LLMModel
from tables.models.mcp_models import McpTool
from rbac.models import Organization, OrganizationUser, Role
from rbac.models.enums import BuiltInRole
from tables.services.secrets import secret_encryption, secret_service


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Org Masking")


@pytest.fixture
def client_a(db, django_user_model, org):
    role = Role.objects.get(
        name=BuiltInRole.ORG_ADMIN, is_built_in=True, org__isnull=True
    )
    user = django_user_model.objects.create_user(
        email="admin_masking@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org, role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


def _llm_config_body(org):
    model = LLMModel.objects.create(name="gpt-4o", llm_provider=None, org=org)
    return {"custom_name": "cfg", "model": model.id}


def _embedding_config_body(org):
    model = EmbeddingModel.objects.create(name="text-embedding-3", org=org)
    return {"custom_name": "embed-cfg", "model": model.id}


def _mcp_tool_body(org):
    return {"name": "tool-a", "transport": "https://example.com/sse", "tool_name": "search"}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url, model_class, body_for, field_name",
    [
        ("/api/llm-configs/", LLMConfig, _llm_config_body, "api_key_secret_id"),
        ("/api/embedding-configs/", EmbeddingConfig, _embedding_config_body, "api_key_secret_id"),
        ("/api/mcp-tools/", McpTool, _mcp_tool_body, "auth_secret_id"),
    ],
)
def test_create_attaches_an_existing_secret_by_id(
    client_a, org, url, model_class, body_for, field_name
):
    secret = secret_service.create(text="Bearer sk-live-abc123", org=org, name="attached-key")

    response = client_a.post(url, {**body_for(org), field_name: secret.id}, format="json")

    assert response.status_code == 201, response.content
    assert response.data[field_name] == secret.id
    assert "sk-live-abc123" not in response.content.decode()
    assert getattr(model_class.objects.get(id=response.data["id"]), field_name) == secret.id
    # The existing row is reused, no new Secret is created.
    assert Secret.objects.filter(org=org).count() == 1


@pytest.mark.django_db
def test_llm_config_swaps_and_detaches_secret(client_a, org):
    model = LLMModel.objects.create(name="gpt-4o", llm_provider=None, org=org)
    first = secret_service.create(text="sk-first", org=org, name="first-key")
    second = secret_service.create(text="sk-second", org=org, name="second-key")
    config = LLMConfig.objects.create(
        custom_name="cfg", model=model, org=org, api_key_secret=first
    )

    swap = client_a.patch(
        f"/api/llm-configs/{config.id}/",
        {"api_key_secret_id": second.id},
        format="json",
    )
    assert swap.status_code == 200, swap.content
    config.refresh_from_db()
    assert config.api_key_secret_id == second.id
    # Swapping must not mutate or delete the secret being swapped away from.
    first.refresh_from_db()
    assert secret_encryption.decrypt(encryptedtext=first.value) == "sk-first"

    detach = client_a.patch(
        f"/api/llm-configs/{config.id}/",
        {"api_key_secret_id": None},
        format="json",
    )
    assert detach.status_code == 200, detach.content
    config.refresh_from_db()
    assert config.api_key_secret_id is None
    # Detaching leaves both Secret rows intact.
    assert Secret.objects.filter(id__in=[first.id, second.id]).count() == 2


@pytest.mark.django_db
def test_omitting_the_field_leaves_the_existing_secret_attached(client_a, org):
    model = LLMModel.objects.create(name="gpt-4o", llm_provider=None, org=org)
    secret = secret_service.create(text="sk-keep", org=org, name="keep-key")
    config = LLMConfig.objects.create(
        custom_name="cfg", model=model, org=org, api_key_secret=secret
    )

    resp = client_a.patch(
        f"/api/llm-configs/{config.id}/", {"custom_name": "renamed"}, format="json"
    )
    assert resp.status_code == 200, resp.content
    config.refresh_from_db()
    assert config.custom_name == "renamed"
    assert config.api_key_secret_id == secret.id
