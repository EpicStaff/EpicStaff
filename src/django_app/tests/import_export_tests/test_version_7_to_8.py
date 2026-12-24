"""Version 8 adds custom libraries to an export and renames the decision model configs.

A version 7 file names them the released way: a `SystemOneConfig` entry, and a prompt of
kind `system_one` linking it through `system_one_config`. Saved flow versions still say
version 7 after a migration has renamed them, so the new names occur in version 7 data too.

A version 7 file has no custom libraries. Version 7 readers drop the custom library marking of a venv library and would
resolve the name against a package index, so a file carrying one is written as
version 8, which those readers refuse.
"""

import copy
import io
import json

import pytest
from rest_framework.exceptions import ValidationError

from ai_models.models import DecisionConfig
from tables.import_export.constants import IMPORT_VERSION
from tables.import_export.enums import EntityType
from tables.import_export.preparation import convert_to_current_version
from tables.import_export.schemas import ImportSettings
from tables.models.graph_models import ClassificationDecisionTablePrompt
from tables.services.import_export_service import ViewSetImportExportService
from tests.rbac_cross_org_fixtures import beta, superadmin  # noqa: F401

QUESTIONS = {"is_engineering": {"type": "noul", "instructions": "Engineering?"}}


def _config_entry():
    return {
        "id": 8,
        "model_name": "typesafe/jev-1.13.0",
        "custom_name": "jev",
        "provider": "typesafe",
        "org": 4,
        "llm_config": None,
    }


def _prompt(**kind_fields):
    return {
        "id": 18,
        "prompt_key": "hundred_questions",
        "prompt_text": "",
        "llm_config": None,
        "questions": copy.deepcopy(QUESTIONS),
        "input_map": {"company": "variables.company"},
        "result_variable": "answers",
        **kind_fields,
    }


def _released_prompt():
    return _prompt(kind="system_one", system_one_config=8)


def _renamed_prompt():
    return _prompt(kind="decision", decision_config=8)


def _flow_entry(*prompts):
    return {
        "id": 3,
        "name": "decision-flow",
        "metadata": {},
        "nodes": [
            {
                "id": 5,
                "node_type": "ClassificationDecisionTableNode",
                "node_name": "cdt",
                "graph": 3,
                "prompt_configs": list(prompts),
            }
        ],
    }


def test_the_export_version_is_8():
    assert IMPORT_VERSION == 8


def test_a_version_7_venv_converts_unchanged():
    data = {
        "main_entity": "PythonCodeTool",
        "version": 7,
        "Venv": [{"id": 1, "name": "scraper-venv", "libs": [{"name": "httpx", "specification": ""}]}],
    }

    converted = convert_to_current_version(copy.deepcopy(data))

    assert converted["version"] == 8
    assert converted["Venv"] == data["Venv"]


@pytest.mark.django_db
def test_a_version_7_flow_file_imports_its_decision_model_prompt(beta, superadmin):
    data = {
        "main_entity": "Flow",
        "version": 7,
        "SystemOneConfig": [_config_entry()],
        "Flow": [_flow_entry(_released_prompt())],
    }

    ViewSetImportExportService(EntityType.GRAPH).import_entity(
        io.BytesIO(json.dumps(data).encode()),
        superadmin,
        settings=ImportSettings(),
        org_id=beta.id,
    )

    config = DecisionConfig.objects.get(org=beta)
    prompt = ClassificationDecisionTablePrompt.objects.get(cdt_node__graph__org=beta)
    assert (config.custom_name, config.provider) == ("jev", "typesafe")
    assert (prompt.kind, prompt.decision_config_id, prompt.questions) == (
        "decision",
        config.id,
        QUESTIONS,
    )


def test_a_version_7_partial_file_takes_the_new_decision_names():
    converted = convert_to_current_version(
        {
            "version": 7,
            "SystemOneConfig": [_config_entry()],
            "ClassificationDecisionTableNode": [
                {"id": 5, "node_name": "cdt", "prompt_configs": [_released_prompt()]}
            ],
        }
    )

    assert converted == {
        "version": 8,
        "DecisionConfig": [_config_entry()],
        "ClassificationDecisionTableNode": [
            {"id": 5, "node_name": "cdt", "prompt_configs": [_renamed_prompt()]}
        ],
    }


def test_version_7_data_already_under_the_new_names_converts_unchanged():
    data = {
        "main_entity": "Flow",
        "version": 7,
        "DecisionConfig": [_config_entry()],
        "Flow": [_flow_entry(_renamed_prompt(), _prompt(kind="llm", decision_config=None))],
    }

    converted = convert_to_current_version(copy.deepcopy(data))

    assert converted == {**data, "version": 8}


def test_a_file_newer_than_8_is_refused():
    with pytest.raises(ValidationError):
        convert_to_current_version({"main_entity": "PythonCodeTool", "version": 9})
