"""Model catalog and config-validation helpers shared by the model, config and secret tests."""

import httpx

from helpers.api import ApiClient, assert_field_error, error_items

LLM_KIND = "llm"
EMBEDDING_KIND = "embedding"
CONFIG_VALIDATION_CODE = "invalid"
# config_validation.py: the reasons the catalog check gives for a key or a missing field.
UNKNOWN_KEY_REASON = "Not supported for this provider and model."
REQUIRED_REASON = "This field is required."
DEPRECATED_REASON = "Deprecated model."


def catalog_models(client: ApiClient, kind: str, provider: str) -> list[dict]:
    """`GET /api/ai-models/models/`: the organization's custom models, then the offered catalog models."""
    return client.get("/api/ai-models/models/", params={"kind": kind, "provider": provider}).json()


def catalog_schemas(client: ApiClient, kind: str, provider: str, model: str) -> dict:
    """`GET /api/ai-models/schemas/`: `parameters` and `connection` JSON Schemas and the `defaults`."""
    return client.get(
        "/api/ai-models/schemas/", params={"kind": kind, "provider": provider, "model": model}
    ).json()


def assert_config_rejected(response: httpx.Response, *fields: str) -> list[dict]:
    """Assert a catalog validation 400 that names every dotted `field` (e.g. `parameters.temperature`).

    ConfigValidationError gives one error per message, each with code `invalid` and the dotted
    field as `attr`. Returns the errors, for `error_reasons`.
    """
    errors = error_items(response, 400)
    for field in fields:
        assert_field_error(response, 400, field, CONFIG_VALIDATION_CODE)
    return errors


def error_reasons(errors: list[dict], field: str) -> list[str]:
    """The messages the catalog check gives for `field`: the only thing that tells an unknown
    key from a missing one, since both carry the code `invalid`."""
    return [error["detail"] for error in errors if error["attr"] == field]
