"""Model catalog and config-validation helpers shared by the model, config and secret tests."""

import httpx

from helpers.api import ApiClient, describe_response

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


def assert_config_rejected(response: httpx.Response, *fields: str) -> dict:
    """Assert a catalog validation 400 that names every dotted `field` (e.g. `parameters.temperature`).

    ConfigValidationError renders the `{status_code, code, message, errors}` envelope with one
    `errors` entry per message; the message text starts with the part and the field name.
    """
    assert response.status_code == 400, describe_response(response)
    envelope = response.json()
    assert envelope["code"] == CONFIG_VALIDATION_CODE, describe_response(response)
    error_fields = {entry["field"] for entry in envelope.get("errors", [])}
    for field in fields:
        assert field in error_fields, f"{field!r} not named in errors {sorted(error_fields)}"
        assert field.split(".")[-1] in envelope["message"], describe_response(response)
    return envelope


def error_reasons(envelope: dict, field: str) -> list[str]:
    return [entry["reason"] for entry in envelope["errors"] if entry["field"] == field]
