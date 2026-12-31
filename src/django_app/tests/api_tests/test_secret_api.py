import pytest
from rest_framework.test import APIClient

from tables.models import Secret
from rbac.models import Organization, OrganizationUser, Role
from rbac.models.enums import BuiltInRole
from tables.services.secrets import secret_encryption
from tests.error_envelope import details_by_attr


# ---- fixtures ----


@pytest.fixture
def role_org_admin(db):
    return Role.objects.get(
        name=BuiltInRole.ORG_ADMIN, is_built_in=True, org__isnull=True
    )


@pytest.fixture
def role_member(db):
    return Role.objects.get(name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True)


@pytest.fixture
def org_a(db):
    return Organization.objects.create(name="Org A")


@pytest.fixture
def org_b(db):
    return Organization.objects.create(name="Org B")


@pytest.fixture
def admin_a(db, django_user_model, org_a, role_org_admin):
    user = django_user_model.objects.create_user(
        email="admin_a@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org_a, role=role_org_admin)
    return user


@pytest.fixture
def member_a(db, django_user_model, org_a, role_member):
    user = django_user_model.objects.create_user(
        email="member_a@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org_a, role=role_member)
    return user


@pytest.fixture
def client_a(admin_a, org_a):
    client = APIClient()
    client.force_authenticate(user=admin_a)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org_a.id))
    return client


@pytest.fixture
def member_client_a(member_a, org_a):
    client = APIClient()
    client.force_authenticate(user=member_a)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org_a.id))
    return client


def _results(resp):
    body = resp.data
    return body["results"] if isinstance(body, dict) and "results" in body else body


# ---- tests ----


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["get", "delete"])
def test_detail_cross_org_returns_404(client_a, org_b, method):
    other = Secret.objects.create(name="B_SECRET", value="ciphertext-b", org=org_b)
    resp = getattr(client_a, method)(f"/api/secrets/{other.id}/")
    assert resp.status_code == 404
    other.refresh_from_db()
    assert other.name == "B_SECRET"


@pytest.mark.django_db
def test_name_is_unique_per_org(client_a, org_a, org_b):
    Secret.objects.create(name="SHARED_NAME", value="ciphertext", org=org_b)
    payload = {"name": "SHARED_NAME", "value": "sk-live-abc123"}

    assert client_a.post("/api/secrets/", payload, format="json").status_code == 201
    duplicate = client_a.post("/api/secrets/", payload, format="json")

    assert duplicate.status_code == 400
    # The form shows the error under the field that holds the taken name.
    assert [(error["attr"], error["code"]) for error in duplicate.data["errors"]] == [("name", "unique")]
    assert Secret.objects.filter(org=org_a, name="SHARED_NAME").count() == 1


@pytest.mark.django_db
def test_value_never_appears_in_any_response(client_a):
    create_resp = client_a.post(
        "/api/secrets/",
        {"name": "OPENAI_KEY", "value": "sk-live-abc123"},
        format="json",
    )
    assert "value" not in create_resp.data
    assert create_resp.data["tail"] == "c123"
    secret_id = create_resp.data["id"]

    assert "value" not in client_a.get(f"/api/secrets/{secret_id}/").data
    for item in _results(client_a.get("/api/secrets/")):
        assert "value" not in item


@pytest.mark.django_db
@pytest.mark.parametrize(
    "posted",
    [
        pytest.param("sk-live-abc123", id="plain"),
        # A paste artifact (trailing newline, leading space) is not part of a credential.
        pytest.param("  sk-live-abc123\n", id="surrounding-whitespace-trimmed"),
    ],
)
def test_created_row_stores_the_value_encrypted(client_a, posted):
    resp = client_a.post(
        "/api/secrets/", {"name": "OPENAI_KEY", "value": posted}, format="json"
    )
    assert resp.status_code == 201
    secret = Secret.objects.get(id=resp.data["id"])
    assert secret.value != "sk-live-abc123"
    assert secret_encryption.decrypt(encryptedtext=secret.value) == "sk-live-abc123"


@pytest.mark.django_db
@pytest.mark.parametrize("verb", ["patch", "put"])
def test_name_and_value_cannot_be_changed_through_the_resource(client_a, org_a, verb):
    """The value changes only through PUT /api/secrets/{id}/value/; the name never."""
    secret = Secret.objects.create(name="IMMUTABLE", value="ciphertext", org=org_a)

    resp = getattr(client_a, verb)(
        f"/api/secrets/{secret.id}/",
        {"name": "RENAMED", "value": "sk-live-new"},
        format="json",
    )

    assert resp.status_code == 403
    secret.refresh_from_db()
    assert (secret.name, secret.value) == ("IMMUTABLE", "ciphertext")


@pytest.mark.django_db
@pytest.mark.parametrize(
    "method, path, payload",
    [
        ("get", "/api/secrets/", None),
        ("get", "/api/secrets/{id}/", None),
        ("post", "/api/secrets/", {"name": "X", "value": "sk-live-x"}),
        ("delete", "/api/secrets/{id}/", None),
    ],
)
def test_member_is_denied_every_action(member_client_a, org_a, method, path, payload):
    secret = Secret.objects.create(name="OPENAI_KEY", value="ciphertext", org=org_a)
    resp = getattr(member_client_a, method)(
        path.format(id=secret.id), payload, format="json"
    )
    assert resp.status_code == 403
    assert Secret.objects.filter(org=org_a).count() == 1


@pytest.mark.django_db
def test_api_key_auth_cannot_access_secrets(admin_a, org_a, issue_api_key):
    # admin_a would succeed over JWT: the API-key path itself is blocked.
    raw, _ = issue_api_key(user=admin_a)
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=raw, HTTP_X_ORGANIZATION_ID=str(org_a.id))
    resp = client.get("/api/secrets/")
    assert resp.status_code == 403


@pytest.mark.django_db
def test_system_secrets_are_hidden_from_list_and_detail(client_a, org_a):
    Secret.objects.create(name="USER_SECRET", value="ciphertext-u", org=org_a)
    system_secret = Secret.objects.create(
        name="system_minio_org_user", value="ciphertext-s", org=org_a, system=True
    )

    names = {s["name"] for s in _results(client_a.get("/api/secrets/"))}
    assert names == {"USER_SECRET"}
    assert client_a.get(f"/api/secrets/{system_secret.id}/").status_code == 404


@pytest.mark.django_db
def test_posting_system_true_is_ignored_and_creates_a_non_system_secret(client_a):
    resp = client_a.post(
        "/api/secrets/",
        {"name": "OPENAI_KEY", "value": "sk-live-abc123", "system": True},
        format="json",
    )
    assert resp.status_code == 201
    assert Secret.objects.get(id=resp.data["id"]).system is False


@pytest.mark.django_db
@pytest.mark.parametrize("sent", [{}, {"is_placeholder": True}], ids=["not-sent", "sent-as-true"])
def test_a_secret_created_by_a_user_is_never_a_placeholder(client_a, sent):
    created = client_a.post(
        "/api/secrets/", {"name": "OPENAI_KEY", "value": "sk-live-abc123", **sent}, format="json"
    )

    assert created.status_code == 201
    assert created.json().get("is_placeholder") is False
    detail = client_a.get(f"/api/secrets/{created.data['id']}/")
    assert detail.json().get("is_placeholder") is False


@pytest.mark.django_db
@pytest.mark.parametrize(
    "name",
    ["KEY{exec(input())}", 'x") or __import__("os', "scope:KEY", "KEY\nimport os"],
    ids=["fstring-expression", "quote", "colon", "newline"],
)
def test_create_with_disallowed_character_in_name_returns_400(client_a, org_a, name):
    resp = client_a.post(
        "/api/secrets/", {"name": name, "value": "sk-live-abc123"}, format="json"
    )

    assert resp.status_code == 400
    assert "name" in details_by_attr(resp.data)
    assert not Secret.all_objects.filter(org=org_a).exists()


@pytest.mark.django_db
def test_create_with_spaces_underscores_dashes_dots_and_non_ascii_letters_in_name_succeeds(
    client_a,
):
    resp = client_a.post(
        "/api/secrets/",
        {"name": "My API-key_2 Ключ.v1", "value": "sk-live-abc123"},
        format="json",
    )

    assert resp.status_code == 201
    assert Secret.objects.get(id=resp.data["id"]).name == "My API-key_2 Ключ.v1"
