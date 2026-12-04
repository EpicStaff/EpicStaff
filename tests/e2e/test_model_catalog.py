"""Model catalog and custom model rows.

The catalog (`ai_models/data/catalog.json`, served at `/api/ai-models/`) is one file for every
organization: providers, their models and per-model limits. The built-in model rows
(`/api/llm-models/`, `/api/embedding-models/`) are seeded from it at startup. On top of that an
organization owns custom model rows: they are created, renamed and deleted through the model
APIs, show up in the model picker (`custom: true`) of that organization only, and another
organization gets 404 for them, as for any other row it does not own.
"""

from datetime import UTC, date, datetime

import pytest

from fixtures.llm import MOCK_LLM_BASE_URL_IN_STACK
from helpers.api import ApiClient, assert_error, page_results
from helpers.bootstrap import unique_suffix
from helpers.model_catalog import EMBEDDING_KIND, LLM_KIND, catalog_models


def provider_names(client: ApiClient, kind: str) -> list[str]:
    providers = client.get("/api/ai-models/providers/", params={"kind": kind}).json()
    return [provider["name"] for provider in providers]


def test_llm_providers_are_listed_recommended_first(user_client: ApiClient) -> None:
    providers = user_client.get("/api/ai-models/providers/", params={"kind": LLM_KIND}).json()
    by_name = {provider["name"]: provider for provider in providers}
    assert by_name["openai"]["recommended"] is True
    assert by_name["openai"]["custom_models"] is True
    assert {"name", "label", "recommended", "custom_models"} <= by_name["openai"].keys()
    assert "anthropic" in by_name
    recommended_flags = [provider["recommended"] for provider in providers]
    # Recommended providers come first, then the rest: the flags never go False -> True.
    assert recommended_flags == sorted(recommended_flags, reverse=True)


def test_embedding_providers_differ_from_llm_providers(user_client: ApiClient) -> None:
    embedding_providers = provider_names(user_client, EMBEDDING_KIND)
    assert "openai" in embedding_providers
    # anthropic has chat models only.
    assert "anthropic" not in embedding_providers
    assert "anthropic" in provider_names(user_client, LLM_KIND)


def test_provider_list_rejects_an_unknown_kind(user_client: ApiClient) -> None:
    response = user_client.get("/api/ai-models/providers/", params={"kind": "banana"}, expect=None)
    envelope = assert_error(response, 400, "invalid")
    assert "kind" in envelope["message"]


def test_models_list_requires_a_provider(user_client: ApiClient) -> None:
    response = user_client.get("/api/ai-models/models/", params={"kind": LLM_KIND}, expect=None)
    envelope = assert_error(response, 400, "invalid")
    assert "provider" in envelope["message"]


def test_provider_rows_list_openai(user_client: ApiClient, openai_provider_id: int) -> None:
    listed = user_client.get("/api/providers/", params={"model_type": "llm", "limit": 1000}).json()
    assert "openai" in [provider["name"] for provider in page_results(listed)]
    provider = user_client.get(f"/api/providers/{openai_provider_id}/").json()
    assert provider == {"id": openai_provider_id, "name": "openai"}


def test_catalog_lists_openai_llm_models(user_client: ApiClient) -> None:
    models = catalog_models(user_client, LLM_KIND, "openai")
    by_name = {model["name"]: model for model in models if not model["custom"]}
    gpt_4o = by_name["gpt-4o"]
    assert gpt_4o["recommended"] is True
    assert gpt_4o["deprecation_date"] is None
    assert gpt_4o["custom"] is False
    assert gpt_4o["is_favorite"] is False
    assert gpt_4o["limits"]["max_output_tokens"] > 0
    assert "gpt-4o-mini" in by_name


def test_catalog_models_are_recommended_first_and_none_is_deprecated(user_client: ApiClient) -> None:
    catalog = [model for model in catalog_models(user_client, LLM_KIND, "openai") if not model["custom"]]
    recommended_flags = [model["recommended"] for model in catalog]
    assert recommended_flags == sorted(recommended_flags, reverse=True)
    today = datetime.now(UTC).date()
    deprecation_dates = [model["deprecation_date"] for model in catalog if model["deprecation_date"]]
    assert all(date.fromisoformat(deprecation) >= today for deprecation in deprecation_dates)


def test_catalog_search_matches_part_of_the_name(user_client: ApiClient) -> None:
    models = user_client.get(
        "/api/ai-models/models/", params={"kind": LLM_KIND, "provider": "openai", "search": "GPT-4O"}
    ).json()
    names = [model["name"] for model in models]
    assert "gpt-4o" in names
    assert all("gpt-4o" in name.lower() for name in names)


def test_catalog_lists_openai_embedding_models(user_client: ApiClient) -> None:
    models = catalog_models(user_client, EMBEDDING_KIND, "openai")
    by_name = {model["name"]: model for model in models}
    assert by_name["text-embedding-3-small"]["recommended"] is True
    assert by_name["text-embedding-3-large"]["custom"] is False


def test_builtin_llm_models_are_seeded_from_the_catalog(
    user_client: ApiClient, builtin_llm_models: list[dict]
) -> None:
    by_name = {model["name"]: model for model in builtin_llm_models}
    gpt_4o = by_name["gpt-4o"]
    assert gpt_4o["predefined"] is True
    assert gpt_4o["is_custom"] is False
    assert gpt_4o["org"] is None
    offered = catalog_models(user_client, LLM_KIND, "openai")
    catalog_names = {model["name"] for model in offered if not model["custom"]}
    # Every model the catalog offers has a built-in row (rows also keep the deprecated ones).
    assert catalog_names <= by_name.keys()


def test_builtin_embedding_models_are_seeded_from_the_catalog(builtin_embedding_models: list[dict]) -> None:
    by_name = {model["name"]: model for model in builtin_embedding_models}
    assert by_name["text-embedding-3-small"]["predefined"] is True
    assert by_name["text-embedding-3-small"]["org"] is None


def test_builtin_model_cannot_be_edited_or_deleted(
    user_client: ApiClient, superadmin_client: ApiClient, builtin_llm_models: list[dict]
) -> None:
    [gpt_4o] = [model for model in builtin_llm_models if model["name"] == "gpt-4o"]
    path = f"/api/llm-models/{gpt_4o['id']}/"
    # rbac/scoping/mixins.py BuiltInWriteProtectedMixin -> BuiltInModelImmutableError.
    refused = user_client.patch(path, json={"description": "edited"}, expect=None)
    assert_error(refused, 403, "built_in_model_immutable")
    # A predefined row is outside the destroy queryset (BasePredefinedRestrictedViewSet): a 404.
    assert_error(superadmin_client.delete(path, expect=None), 404, "not_found")
    assert user_client.get(path).json()["description"] == gpt_4o["description"]


# Custom LLM models


def create_custom_llm_model(client: ApiClient, provider_id: int) -> dict:
    return client.post(
        "/api/llm-models/",
        json={"name": f"e2e-custom-llm-{unique_suffix()}", "llm_provider": provider_id},
        expect=201,
    ).json()


def test_custom_llm_model_is_created_in_the_organization(
    user_client: ApiClient, openai_provider_id: int, org_id: int
) -> None:
    model = create_custom_llm_model(user_client, openai_provider_id)
    assert model["llm_provider"] == openai_provider_id
    assert model["is_custom"] is True
    assert model["predefined"] is False
    assert model["org"] == org_id
    listed = page_results(user_client.get("/api/llm-models/", params={"name": model["name"]}).json())
    assert [row["id"] for row in listed] == [model["id"]]


def test_custom_llm_model_shows_in_the_model_picker(user_client: ApiClient, openai_provider_id: int) -> None:
    model = create_custom_llm_model(user_client, openai_provider_id)
    picker = catalog_models(user_client, LLM_KIND, "openai")
    entry = next(row for row in picker if row["name"] == model["name"])
    assert entry == {
        "name": model["name"],
        "recommended": False,
        "deprecation_date": None,
        "limits": {},
        "custom": True,
        "is_favorite": False,
    }


def test_custom_llm_model_name_is_unique_per_provider(user_client: ApiClient, openai_provider_id: int) -> None:
    model = create_custom_llm_model(user_client, openai_provider_id)
    duplicate = user_client.post(
        "/api/llm-models/", json={"name": model["name"], "llm_provider": openai_provider_id}, expect=None
    )
    assert_error(duplicate, 400, "invalid")


def test_custom_llm_model_refuses_the_removed_connection_fields(
    user_client: ApiClient, openai_provider_id: int
) -> None:
    refused = user_client.post(
        "/api/llm-models/",
        json={
            "name": f"e2e-custom-llm-{unique_suffix()}",
            "llm_provider": openai_provider_id,
            "base_url": MOCK_LLM_BASE_URL_IN_STACK,
        },
        expect=None,
    )
    envelope = assert_error(refused, 400, "invalid")
    assert "base_url" in envelope["message"]


def test_custom_llm_model_is_renamed(user_client: ApiClient, openai_provider_id: int) -> None:
    model = create_custom_llm_model(user_client, openai_provider_id)
    new_name = f"e2e-renamed-llm-{unique_suffix()}"
    updated = user_client.patch(f"/api/llm-models/{model['id']}/", json={"name": new_name}).json()
    assert updated["name"] == new_name
    assert user_client.get(f"/api/llm-models/{model['id']}/").json()["name"] == new_name
    picker_names = {row["name"] for row in catalog_models(user_client, LLM_KIND, "openai")}
    assert new_name in picker_names
    assert model["name"] not in picker_names


def test_custom_llm_model_is_deleted(
    user_client: ApiClient, superadmin_client: ApiClient, openai_provider_id: int
) -> None:
    model = create_custom_llm_model(user_client, openai_provider_id)
    path = f"/api/llm-models/{model['id']}/"
    # The test role has no `llm_configs:delete`.
    assert_error(user_client.delete(path, expect=None), 403, "permission_denied")
    superadmin_client.delete(path, expect=204)
    assert_error(user_client.get(path, expect=None), 404, "not_found")
    assert model["name"] not in {row["name"] for row in catalog_models(user_client, LLM_KIND, "openai")}


def test_custom_llm_model_in_use_is_not_deleted(
    user_client: ApiClient, superadmin_client: ApiClient, openai_provider_id: int
) -> None:
    model = create_custom_llm_model(user_client, openai_provider_id)
    config = user_client.post(
        "/api/llm-configs/",
        json={"custom_name": f"e2e-uses-custom-{unique_suffix()}", "model": model["id"]},
        expect=201,
    ).json()
    # ai_models/views/model_view_sets.py: RestrictedError -> InUseRestrictedError (403).
    refused = superadmin_client.delete(f"/api/llm-models/{model['id']}/", expect=None)
    envelope = assert_error(refused, 403, "in_use_restricted")
    assert config["custom_name"] in envelope["message"]
    superadmin_client.delete(f"/api/llm-configs/{config['id']}/", expect=204)
    superadmin_client.delete(f"/api/llm-models/{model['id']}/", expect=204)


def test_other_organization_does_not_see_the_custom_llm_model(
    user_client: ApiClient, other_org_superadmin_client: ApiClient, openai_provider_id: int
) -> None:
    model = create_custom_llm_model(user_client, openai_provider_id)
    path = f"/api/llm-models/{model['id']}/"
    assert_error(other_org_superadmin_client.get(path, expect=None), 404, "not_found")
    assert_error(other_org_superadmin_client.patch(path, json={"name": "stolen"}, expect=None), 404, "not_found")
    assert_error(other_org_superadmin_client.delete(path, expect=None), 404, "not_found")
    other_rows = page_results(
        other_org_superadmin_client.get("/api/llm-models/", params={"name": model["name"]}).json()
    )
    assert other_rows == []
    other_picker = {row["name"] for row in catalog_models(other_org_superadmin_client, LLM_KIND, "openai")}
    assert model["name"] not in other_picker
    # Untouched for its owner.
    assert user_client.get(path).json()["name"] == model["name"]


def test_other_organization_cannot_point_a_config_at_the_custom_llm_model(
    user_client: ApiClient, other_org_superadmin_client: ApiClient, openai_provider_id: int
) -> None:
    model = create_custom_llm_model(user_client, openai_provider_id)
    refused = other_org_superadmin_client.post(
        "/api/llm-configs/",
        json={"custom_name": f"e2e-cross-org-{unique_suffix()}", "model": model["id"]},
        expect=None,
    )
    # OrgVisiblePrimaryKeyRelatedField: another organization's row is rejected like a missing pk.
    envelope = assert_error(refused, 400, "invalid")
    assert "model" in envelope["message"]


# Custom embedding models


def create_custom_embedding_model(client: ApiClient, provider_id: int) -> dict:
    return client.post(
        "/api/embedding-models/",
        json={"name": f"e2e-custom-embed-{unique_suffix()}", "embedding_provider": provider_id},
        expect=201,
    ).json()


def test_custom_embedding_model_lifecycle(
    user_client: ApiClient, superadmin_client: ApiClient, openai_provider_id: int, org_id: int
) -> None:
    model = create_custom_embedding_model(user_client, openai_provider_id)
    assert model["embedding_provider"] == openai_provider_id
    assert model["is_custom"] is True
    assert model["predefined"] is False
    assert model["org"] == org_id
    picker = {row["name"]: row for row in catalog_models(user_client, EMBEDDING_KIND, "openai")}
    assert picker[model["name"]]["custom"] is True

    new_name = f"e2e-renamed-embed-{unique_suffix()}"
    updated = user_client.patch(f"/api/embedding-models/{model['id']}/", json={"name": new_name}).json()
    assert updated["name"] == new_name

    duplicate = user_client.post(
        "/api/embedding-models/", json={"name": new_name, "embedding_provider": openai_provider_id}, expect=None
    )
    assert_error(duplicate, 400, "invalid")

    superadmin_client.delete(f"/api/embedding-models/{model['id']}/", expect=204)
    assert_error(user_client.get(f"/api/embedding-models/{model['id']}/", expect=None), 404, "not_found")


def test_other_organization_does_not_see_the_custom_embedding_model(
    user_client: ApiClient, other_org_superadmin_client: ApiClient, openai_provider_id: int
) -> None:
    model = create_custom_embedding_model(user_client, openai_provider_id)
    path = f"/api/embedding-models/{model['id']}/"
    assert_error(other_org_superadmin_client.get(path, expect=None), 404, "not_found")
    assert_error(other_org_superadmin_client.delete(path, expect=None), 404, "not_found")
    other_picker = {row["name"] for row in catalog_models(other_org_superadmin_client, EMBEDDING_KIND, "openai")}
    assert model["name"] not in other_picker


def test_builtin_embedding_model_cannot_be_edited(
    user_client: ApiClient, builtin_embedding_models: list[dict]
) -> None:
    [small] = [model for model in builtin_embedding_models if model["name"] == "text-embedding-3-small"]
    refused = user_client.patch(f"/api/embedding-models/{small['id']}/", json={"is_visible": False}, expect=None)
    assert_error(refused, 403, "built_in_model_immutable")


@pytest.mark.parametrize(
    ("path", "provider_field"),
    [("/api/llm-models/", "llm_provider"), ("/api/embedding-models/", "embedding_provider")],
)
def test_model_rows_cannot_be_created_as_predefined(
    user_client: ApiClient, openai_provider_id: int, path: str, provider_field: str
) -> None:
    created = user_client.post(
        path,
        json={"name": f"e2e-not-builtin-{unique_suffix()}", provider_field: openai_provider_id, "predefined": True},
        expect=201,
    ).json()
    # `predefined` is read-only: it is ignored, not honoured.
    assert created["predefined"] is False
    assert created["is_custom"] is True
