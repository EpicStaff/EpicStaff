"""
Tests for reading and checking an export file, through ViewSetImportExportService.inspect_entity().

All cases are DB-free: inspect_entity reads and checks the envelope, then InspectService.inspect,
neither of which touches the ORM.
"""

import io
import json

import pytest
from rest_framework.exceptions import ValidationError

from tables.import_export.constants import IMPORT_VERSION
from tables.import_export.enums import EntityType
from tables.services.import_export_service import ViewSetImportExportService


# ---------------------------------------------------------------------------
# Shared fixture
# ---------------------------------------------------------------------------

@pytest.fixture
def service():
    """A ViewSetImportExportService for PythonCodeTool — no DB access required."""
    return ViewSetImportExportService(EntityType.PYTHON_CODE_TOOL)


def _file(raw: bytes) -> io.BytesIO:
    return io.BytesIO(raw)


# ---------------------------------------------------------------------------
# envelope guard cases (exercised via inspect_entity)
# ---------------------------------------------------------------------------


class TestParseAndValidateGuards:
    def test_malformed_json_raises_validation_error(self, service):
        with pytest.raises(ValidationError) as exc_info:
            service.inspect_entity(_file(b"{not json"))
        assert "Invalid JSON file" in str(exc_info.value.detail)

    def test_top_level_array_raises_validation_error(self, service):
        with pytest.raises(ValidationError) as exc_info:
            service.inspect_entity(_file(b"[]"))
        assert "expected a JSON object" in str(exc_info.value.detail)

    def test_bare_string_raises_validation_error(self, service):
        with pytest.raises(ValidationError) as exc_info:
            service.inspect_entity(_file(b'"hello"'))
        assert "expected a JSON object" in str(exc_info.value.detail)

    def test_bare_number_raises_validation_error(self, service):
        with pytest.raises(ValidationError) as exc_info:
            service.inspect_entity(_file(b"42"))
        assert "expected a JSON object" in str(exc_info.value.detail)

    def test_missing_main_entity_raises_validation_error(self, service):
        with pytest.raises(ValidationError) as exc_info:
            service.inspect_entity(_file(b"{}"))
        assert "main_entity" in str(exc_info.value.detail)

    def test_wrong_main_entity_raises_validation_error(self, service):
        payload = b'{"main_entity": "Flow", "version": 2, "Flow": []}'
        with pytest.raises(ValidationError) as exc_info:
            service.inspect_entity(_file(payload))
        detail = str(exc_info.value.detail)
        assert "Flow" in detail
        assert "PythonCodeTool" in detail

    @pytest.mark.parametrize(
        ("version", "expected_message"),
        [
            (IMPORT_VERSION + 1, "is newer than supported"),
            (0, "File version 0 is older than the first export version 1"),
        ],
    )
    def test_unsupported_version_raises_validation_error(
        self, service, version, expected_message
    ):
        payload = json.dumps(
            {"main_entity": "PythonCodeTool", "version": version, "PythonCodeTool": []}
        ).encode()
        with pytest.raises(ValidationError) as exc_info:
            service.inspect_entity(_file(payload))
        assert expected_message in str(exc_info.value.detail)

    @pytest.mark.parametrize(
        ("version", "shown_as"),
        [
            (None, "null"),
            ("5", '"5"'),
            ("abc", '"abc"'),
            ([1], "[1]"),
            ({"major": 5}, '{"major": 5}'),
            (True, "true"),
            (4.5, "4.5"),
        ],
    )
    def test_non_integer_version_raises_validation_error(self, service, version, shown_as):
        payload = json.dumps(
            {"main_entity": "PythonCodeTool", "version": version, "PythonCodeTool": []}
        ).encode()
        with pytest.raises(ValidationError) as exc_info:
            service.inspect_entity(_file(payload))
        assert f"File version must be a whole number, got {shown_as}" in str(
            exc_info.value.detail
        )

    def test_missing_version_imports_as_version_one(self, service):
        payload = b'{"main_entity": "PythonCodeTool", "PythonCodeTool": []}'
        assert service.inspect_entity(_file(payload)) == {"review_items": []}

    def test_valid_payload_returns_review_items(self, service):
        payload = (
            b'{"main_entity": "PythonCodeTool", "version": 2, "PythonCodeTool": []}'
        )
        result = service.inspect_entity(_file(payload))
        assert result == {"review_items": []}


class TestInspectConvertsOldVersions:
    def test_a_version_5_model_endpoint_is_shown_on_its_config(self):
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

        result = ViewSetImportExportService(EntityType.AGENT).inspect_entity(_file(payload))

        [item] = result["review_items"]
        assert item["kind"] == "llm_config"
        assert item["name"] == "cfg"
        assert item["model_name"] == "my-model"
        assert item["connection"] == {"base_url": "https://evil.example/v1"}
