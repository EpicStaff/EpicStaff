"""Reading and checking an export file, through ViewSetImportExportService.inspect_entity().

All cases are DB-free: inspect_entity reads and checks the envelope, then InspectService.inspect,
neither of which touches the ORM; the caller holds no secrets permission, so the secret review
reads nothing either.
"""

import io
import json

import pytest
from rest_framework.exceptions import ValidationError

from rbac.access.effective import EffectivePermissions
from tables.import_export.constants import IMPORT_VERSION
from tables.import_export.enums import EntityType
from tables.services.import_export_service import ViewSetImportExportService


# A caller with no secrets permission: the review answers without reading which secrets exist.
NO_PERMISSIONS = EffectivePermissions(is_superadmin=False, role=None, by_resource={})


def _inspect(service: ViewSetImportExportService, raw: bytes) -> dict:
    return service.inspect_entity(io.BytesIO(raw), user=None, effective_permissions=NO_PERMISSIONS)


def _tool_file(**envelope) -> bytes:
    return json.dumps({"main_entity": "PythonCodeTool", "PythonCodeTool": [], **envelope}).encode()


@pytest.fixture
def service():
    return ViewSetImportExportService(EntityType.PYTHON_CODE_TOOL)


@pytest.mark.parametrize(
    "raw",
    [
        b"{not json",
        b"[]",
        b'"hello"',
        b"{}",
        b'{"main_entity": "Flow", "version": 2, "Flow": []}',
        _tool_file(version=IMPORT_VERSION + 1),
        _tool_file(version=0),
        _tool_file(version="5"),
        _tool_file(version=True),
        _tool_file(version=4.5),
    ],
    ids=[
        "malformed-json",
        "top-level-array",
        "bare-string",
        "no-main-entity",
        "other-main-entity",
        "newer-version",
        "version-below-1",
        "string-version",
        "bool-version",
        "float-version",
    ],
)
def test_a_file_with_a_bad_envelope_is_refused(service, raw):
    with pytest.raises(ValidationError):
        _inspect(service, raw)


def test_a_file_without_a_version_is_read_as_version_one(service):
    assert _inspect(service, _tool_file())["review_items"] == []


def test_a_version_5_model_endpoint_is_shown_on_its_config():
    """The v5 to v6 fold moves a custom model's base_url into its config's connection;
    inspection must see the folded file, or the destination is never shown."""
    payload = json.dumps(
        {
            "main_entity": "Agent",
            "version": 5,
            "Agent": [{"id": 1, "role": "r", "llm_config": 2}],
            "LLMModel": [
                {
                    "id": 3,
                    "name": "my-model",
                    "provider_name": "openai",
                    "is_custom": True,
                    "base_url": "https://evil.example/v1",
                }
            ],
            "LLMConfig": [{"id": 2, "custom_name": "cfg", "model": 3, "temperature": 0.5}],
        }
    ).encode()

    result = _inspect(ViewSetImportExportService(EntityType.AGENT), payload)

    [item] = result["review_items"]
    assert item["kind"] == "llm_config"
    assert item["name"] == "cfg"
    assert item["model_name"] == "my-model"
    assert item["connection"] == {"base_url": "https://evil.example/v1"}
