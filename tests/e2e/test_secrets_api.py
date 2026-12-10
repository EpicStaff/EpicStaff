"""Secrets API: create, list, retrieve, change the value in place, delete.

Secrets are closed to personal API keys (see test_rbac_negative.py), so every call here is the
superadmin's JWT. The value is write-only: no response body of any endpoint carries it, only
`tail` (its last four characters, empty for values shorter than nine). A secret's name never
changes; `PUT /api/secrets/<id>/value/` replaces the value and keeps the id and name, so every
resource bound to the secret uses the new value from its next run.

The last test proves that on a real run: an LLM config bound to the secret calls mock-llm, whose
call log keeps a fingerprint of the `Authorization` header (never the header itself). The
fingerprint of the first run is the one of the first value and, after the value is changed, the
second run carries the fingerprint of the new value.
"""

import hashlib

import httpx
import pytest

from fixtures.llm import MOCK_LLM_BASE_URL_IN_STACK
from helpers.api import ApiClient, assert_error, assert_field_error, page_results
from helpers.bootstrap import unique_suffix
from helpers.llm_flows import calls_for_model, run_llm_task_flow
from helpers.mock_llm import CHAT_COMPLETIONS_PATH, MockLlmClient
from helpers.redaction import Secret, register_secret

FINGERPRINT_LENGTH = 12


def new_secret_value(prefix: str = "e2e-secret") -> Secret:
    return register_secret(f"{prefix}-{unique_suffix()}{unique_suffix()}")


def create_secret(client: ApiClient, value: str, name: str | None = None) -> httpx.Response:
    return client.post(
        "/api/secrets/",
        json={"name": f"e2e_secret_{unique_suffix()}" if name is None else name, "value": value},
        expect=None,
    )


def assert_value_absent(response: httpx.Response, *values: str) -> None:
    body = response.json()
    assert "value" not in body, sorted(body)
    for value in values:
        assert value not in response.text, f"{response.request.method} {response.request.url.path} returned a value"


def assert_value_absent_in_text(response: httpx.Response, *values: str) -> None:
    for value in values:
        assert value not in response.text


def authorization_fingerprint(value: str) -> str:
    return hashlib.sha256(f"Bearer {value}".encode()).hexdigest()[:FINGERPRINT_LENGTH]


# Create, list, retrieve


def test_secret_is_created_without_its_value(superadmin_client: ApiClient, org_id: int) -> None:
    value = new_secret_value()
    response = create_secret(superadmin_client, value)
    assert response.status_code == 201, response.text
    created = response.json()
    assert_value_absent(response, value)
    assert created["tail"] == value[-4:]
    assert created["org"] == org_id
    assert created["usage_count"] == {"readable": 0, "hidden": 0}
    assert isinstance(created["id"], int)
    assert created["created_at"] and created["updated_at"]


def test_short_secret_value_has_no_tail(superadmin_client: ApiClient) -> None:
    response = create_secret(superadmin_client, "short-8")
    assert response.status_code == 201, response.text
    assert response.json()["tail"] == ""


def test_secret_is_listed_and_retrieved_without_its_value(superadmin_client: ApiClient) -> None:
    value = new_secret_value()
    created = create_secret(superadmin_client, value).json()
    listed = superadmin_client.get("/api/secrets/", params={"limit": 1000})
    assert value not in listed.text
    [row] = [secret for secret in page_results(listed.json()) if secret["id"] == created["id"]]
    assert row["name"] == created["name"]
    assert row["tail"] == value[-4:]
    assert "value" not in row
    retrieved = superadmin_client.get(f"/api/secrets/{created['id']}/")
    assert_value_absent(retrieved, value)
    assert retrieved.json()["name"] == created["name"]


def test_secret_name_is_unique_in_the_organization(superadmin_client: ApiClient) -> None:
    first = create_secret(superadmin_client, new_secret_value()).json()
    duplicate = create_secret(superadmin_client, new_secret_value(), name=first["name"])
    # The per-organization unique constraint names no single field.
    assert_error(duplicate, 400, "unique")


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("bad/name", "invalid_secret_name"),
        ('bad"quote', "invalid_secret_name"),
        ("bad(name)", "invalid_secret_name"),
        ("", "blank"),
    ],
    ids=["slash", "quote", "parens", "empty"],
)
def test_secret_name_with_forbidden_characters_is_refused(superadmin_client: ApiClient, name: str, code: str) -> None:
    assert_field_error(create_secret(superadmin_client, new_secret_value(), name=name), 400, "name", code)


def test_secret_without_a_value_is_refused(superadmin_client: ApiClient) -> None:
    response = superadmin_client.post("/api/secrets/", json={"name": f"e2e_secret_{unique_suffix()}"}, expect=None)
    assert_field_error(response, 400, "value", "required")


def test_other_organization_does_not_see_the_secret(
    superadmin_client: ApiClient, other_org_superadmin_client: ApiClient
) -> None:
    created = create_secret(superadmin_client, new_secret_value()).json()
    path = f"/api/secrets/{created['id']}/"
    assert_error(other_org_superadmin_client.get(path, expect=None), 404, "not_found")
    changed = other_org_superadmin_client.put(f"{path}value/", json={"value": "x" * 12}, expect=None)
    assert_error(changed, 404, "not_found")
    assert_error(other_org_superadmin_client.delete(path, expect=None), 404, "not_found")
    listed = other_org_superadmin_client.get("/api/secrets/", params={"limit": 1000}).json()
    assert created["id"] not in {secret["id"] for secret in page_results(listed)}


# Change the value in place


def test_value_is_changed_in_place(superadmin_client: ApiClient) -> None:
    old_value, new_value = new_secret_value(), new_secret_value("e2e-rotated")
    created = create_secret(superadmin_client, old_value).json()
    path = f"/api/secrets/{created['id']}/"
    response = superadmin_client.put(f"{path}value/", json={"value": new_value})
    assert_value_absent(response, old_value, new_value)
    changed = response.json()
    assert (changed["id"], changed["name"]) == (created["id"], created["name"])
    assert changed["tail"] == new_value[-4:]
    assert changed["updated_at"] >= created["updated_at"]
    retrieved = superadmin_client.get(path)
    assert_value_absent(retrieved, old_value, new_value)
    assert retrieved.json()["tail"] == new_value[-4:]
    listed = superadmin_client.get("/api/secrets/", params={"limit": 1000})
    assert old_value not in listed.text and new_value not in listed.text


def test_name_cannot_be_changed(superadmin_client: ApiClient) -> None:
    created = create_secret(superadmin_client, new_secret_value()).json()
    path = f"/api/secrets/{created['id']}/"
    assert_error(superadmin_client.patch(path, json={"name": "renamed"}, expect=None), 405, "method_not_allowed")
    replaced = superadmin_client.put(path, json={"name": "renamed", "value": "x" * 12}, expect=None)
    assert_error(replaced, 405, "method_not_allowed")
    assert superadmin_client.get(path).json()["name"] == created["name"]


def test_blank_or_missing_new_value_is_refused(superadmin_client: ApiClient) -> None:
    value = new_secret_value()
    created = create_secret(superadmin_client, value).json()
    path = f"/api/secrets/{created['id']}/value/"
    for body, code in (({"value": ""}, "blank"), ({}, "required")):
        assert_field_error(superadmin_client.put(path, json=body, expect=None), 400, "value", code)
    assert superadmin_client.get(f"/api/secrets/{created['id']}/").json()["tail"] == value[-4:]


def test_too_large_value_is_refused_on_create_and_on_change(superadmin_client: ApiClient) -> None:
    # SecretEncryption.MAX_TEXT_BYTES is 8192.
    too_large = "a" * 8193
    assert_error(create_secret(superadmin_client, too_large), 400, "secret_too_large")
    created = create_secret(superadmin_client, new_secret_value()).json()
    refused = superadmin_client.put(f"/api/secrets/{created['id']}/value/", json={"value": too_large}, expect=None)
    assert_error(refused, 400, "secret_too_large")


def test_changing_the_value_of_a_missing_secret_is_a_404(superadmin_client: ApiClient) -> None:
    created = create_secret(superadmin_client, new_secret_value()).json()
    superadmin_client.delete(f"/api/secrets/{created['id']}/", expect=204)
    assert_error(
        superadmin_client.put(f"/api/secrets/{created['id']}/value/", json={"value": "x" * 12}, expect=None),
        404,
        "not_found",
    )


# Delete


def test_secret_is_deleted(superadmin_client: ApiClient) -> None:
    created = create_secret(superadmin_client, new_secret_value()).json()
    path = f"/api/secrets/{created['id']}/"
    superadmin_client.delete(path, expect=204)
    assert_error(superadmin_client.get(path, expect=None), 404, "not_found")
    listed = superadmin_client.get("/api/secrets/", params={"limit": 1000}).json()
    assert created["id"] not in {secret["id"] for secret in page_results(listed)}


# A run uses the new value


def test_run_uses_the_new_value_after_it_is_changed(
    user_client: ApiClient, superadmin_client: ApiClient, mock_llm: MockLlmClient
) -> None:
    old_value, new_value = new_secret_value("e2e-key-old"), new_secret_value("e2e-key-new")
    secret = create_secret(superadmin_client, old_value).json()
    model_name = f"e2e-rotation-{unique_suffix()}"
    config = user_client.post(
        "/api/llm-configs/",
        json={
            "custom_name": f"e2e-rotation-{unique_suffix()}",
            "provider": "openai",
            "model_name": model_name,
            "api_key_secret_id": secret["id"],
            "connection": {"base_url": MOCK_LLM_BASE_URL_IN_STACK},
        },
        expect=201,
    ).json()

    usage = superadmin_client.get(f"/api/secrets/{secret['id']}/usage/")
    assert_value_absent_in_text(usage, old_value, new_value)
    assert usage.json()["readable_total"] == 1
    [llm_configs] = [category for category in usage.json()["categories"] if category["key"] == "llm_configs"]
    assert [item["name"] for item in llm_configs["items"]] == [config["custom_name"]]

    def fingerprints_of_a_run() -> set[str]:
        marker = mock_llm.marker()
        run_llm_task_flow(user_client, config["id"])
        calls = calls_for_model(mock_llm.calls_since(marker, CHAT_COMPLETIONS_PATH), model_name)
        assert calls, "mock-llm saw no chat completion for this config's model"
        return {call["authorization_fingerprint"] for call in calls}

    assert fingerprints_of_a_run() == {authorization_fingerprint(old_value)}
    superadmin_client.put(f"/api/secrets/{secret['id']}/value/", json={"value": new_value})
    assert fingerprints_of_a_run() == {authorization_fingerprint(new_value)}
    # The config still points at the same secret: only its value changed.
    assert user_client.get(f"/api/llm-configs/{config['id']}/").json()["api_key_secret_id"] == secret["id"]
