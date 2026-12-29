"""Every entity type an export file can carry is handled, by a strategy its owning app registers.

The import/export framework names no domain: each app registers the strategies of its own
models in its `ready()`. An app that forgets one leaves that type silently unimported, so
this checks every supported type of the file format against the app that owns its model.
"""

import pytest

OWNER_BY_ENTITY_TYPE_NAME = {
    "LLM_MODEL": "ai_models",
    "LLM_CONFIG": "ai_models",
    "EMBEDDING_MODEL": "ai_models",
    "EMBEDDING_CONFIG": "ai_models",
    "LLM_MODEL_TAG": "ai_models",
    "LLM_CONFIG_TAG": "ai_models",
    "EMBEDDING_MODEL_TAG": "ai_models",
    "DECISION_CONFIG": "ai_models",
    "SURFACE": "agents",
    "AGENT_DEFINITION": "agents",
    "VENV": "proxies",
    "CUSTOM_LIBRARY": "proxies",
    "PYTHON_CODE_TOOL": "tools",
    "MCP_TOOL": "tools",
    "SOURCE_COLLECTION": "knowledge",
    "OPENAI_REALTIME_CONFIG": "realtime",
    "ELEVENLABS_REALTIME_CONFIG": "realtime",
    "GEMINI_REALTIME_CONFIG": "realtime",
    "GRAPH": "tables",
    "LABEL": "tables",
    "AUDIT_FILTER_PRESET": "tables",
    "WEBHOOK_TRIGGER": "tables",
    "GRAPH_TAG": "tables",
    "START_NODE": "tables",
    "PYTHON_NODE": "tables",
    "AUDIO_TRANSCRIPTION_NODE": "tables",
    "FILE_EXTRACTOR_NODE": "tables",
    "KEY_VALUE_NODE": "tables",
    "TELEGRAM_TRIGGER_NODE": "tables",
    "WEBHOOK_TRIGGER_NODE": "tables",
    "DECISION_TABLE_NODE": "tables",
    "CLASSIFICATION_DECISION_TABLE_NODE": "tables",
    "SUBGRAPH_NODE": "tables",
    "END_NODE": "tables",
    "NOTE_NODE": "tables",
    "SCHEDULE_TRIGGER_NODE": "tables",
    "AGENT_NODE": "tables",
    "TASK_NODE": "tables",
    "HUMAN_APPROVAL_NODE": "tables",
}

# Registered types DEPENDENCY_ORDER does not list: a session is export-only, and a knowledge
# node is only imported inside its flow. Their strategies still belong to their owner.
OWNER_OF_TYPES_OUTSIDE_THE_ORDER = {
    "SESSION": "tables",
    "KNOWLEDGE_NODE": "tables",
}


def _supported_entity_types():
    from import_export.constants import DEPENDENCY_ORDER, UNSUPPORTED_ENTITY_TYPES

    return [
        entity_type
        for entity_type in dict.fromkeys(DEPENDENCY_ORDER)
        if entity_type not in UNSUPPORTED_ENTITY_TYPES
    ]


def test_every_supported_entity_type_has_a_listed_owner():
    """A new entity type must be given an owner here, or the check below would skip it."""
    assert sorted(entity_type.name for entity_type in _supported_entity_types()) == sorted(
        OWNER_BY_ENTITY_TYPE_NAME
    )


@pytest.mark.parametrize(
    ("entity_type_name", "owner"),
    sorted({**OWNER_BY_ENTITY_TYPE_NAME, **OWNER_OF_TYPES_OUTSIDE_THE_ORDER}.items()),
)
def test_the_owning_app_registers_the_strategy_of_each_entity_type(entity_type_name, owner):
    from import_export.enums import EntityType
    from import_export.registry import entity_registry

    entity_type = EntityType[entity_type_name]

    assert entity_registry.has_strategy(entity_type)
    strategy_module = type(entity_registry.get_strategy(entity_type)).__module__
    assert strategy_module.startswith(f"{owner}."), strategy_module
