"""A version 2 file with tools or model configs converts to the same current data, release after release.

The v2->v3 conversion strips fields a PythonCodeTool, MCPTool, LLMConfig or EmbeddingConfig
entry may no longer carry. It describes a past file format, so what it keeps must not follow
later changes to those models. Each entry below carries every field it keeps today and a few
it drops, and the expected output was written down once from the release that read these
files, so a field added to or removed from a model cannot change how an old file converts.
Only a later conversion does: version 9 drops the tool's `python_code_tool_config`.
"""

import copy

from import_export.constants import IMPORT_VERSION
from import_export.preparation import convert_to_current_version

VERSION_2_FILE = {
    "version": 2,
    "PythonCodeTool": [
        {
            "id": 11,
            "org": 3,
            "created_by": 5,
            "created_at": "2025-03-04T10:00:00Z",
            "updated_at": "2025-03-05T11:30:00Z",
            "active": True,
            "soft_deleted_at": None,
            "name": "Word counter",
            "description": "Counts the words of a text",
            "variables": [
                {
                    "name": "text",
                    "type": "string",
                    "description": "Text to count",
                    "default_value": None,
                    "input_type": "agent_input",
                    "required": True,
                }
            ],
            "python_code": {
                "id": 21,
                "code": "def main(text):\n    return len(text.split())",
                "entrypoint": "main",
                "libraries": "regex==2024.11.6 requests>=2.31",
                "global_kwargs": {},
            },
            "python_code_tool_config": [{"name": "default", "configuration": {"locale": "en"}}],
            "built_in": False,
            "labels": [],
            # Fields no tool model has any more.
            "favorite": True,
            "tool_fields": [{"name": "locale", "data_type": "string"}],
        }
    ],
    "MCPTool": [
        {
            "id": 31,
            "org": 3,
            "created_by": 5,
            "created_at": "2025-03-04T10:00:00Z",
            "updated_at": "2025-03-05T11:30:00Z",
            "active": True,
            "soft_deleted_at": None,
            "name": "Search MCP",
            "transport": "https://mcp.example.com/sse",
            "tool_name": "search",
            "timeout": 30.0,
            "auth_secret": None,
            "init_timeout": 10.0,
            "labels": [],
            # Fields no tool model has any more.
            "auth": "Bearer legacy-token",
            "headers": {"X-Team": "search"},
            "favorite": False,
        }
    ],
}

# Recorded from the release before the import/export framework left `tables`.
CONVERTED_FILE = {
    "version": IMPORT_VERSION,
    "PythonCodeTool": [
        {
            "id": 11,
            "org": 3,
            "created_by": 5,
            "created_at": "2025-03-04T10:00:00Z",
            "updated_at": "2025-03-05T11:30:00Z",
            "active": True,
            "soft_deleted_at": None,
            "name": "Word counter",
            "description": "Counts the words of a text",
            "variables": [
                {
                    "name": "text",
                    "type": "string",
                    "description": "Text to count",
                    "default_value": None,
                    "input_type": "agent_input",
                    "required": True,
                }
            ],
            "python_code": {
                "id": 21,
                "code": "def main(text):\n    return len(text.split())",
                "entrypoint": "main",
                "global_kwargs": {},
                "venv": 1,
            },
            "built_in": False,
            "labels": [],
        }
    ],
    "MCPTool": [
        {
            "id": 31,
            "org": 3,
            "created_by": 5,
            "created_at": "2025-03-04T10:00:00Z",
            "updated_at": "2025-03-05T11:30:00Z",
            "active": True,
            "soft_deleted_at": None,
            "name": "Search MCP",
            "transport": "https://mcp.example.com/sse",
            "tool_name": "search",
            "timeout": 30.0,
            "auth_secret": None,
            "init_timeout": 10.0,
            "labels": [],
        }
    ],
    "Venv": [
        {
            "id": 1,
            "name": "Word counter-venv",
            "libs": [
                {"name": "regex", "specification": "==2024.11.6"},
                {"name": "requests", "specification": ">=2.31"},
            ],
        }
    ],
}


def test_a_version_2_file_with_python_and_mcp_tools_converts_to_the_recorded_current_data():
    assert convert_to_current_version(copy.deepcopy(VERSION_2_FILE)) == CONVERTED_FILE


VERSION_2_CONFIGS_FILE = {
    "version": 2,
    "LLMConfig": [
        {
            "id": 41,
            "org": 3,
            "created_by": 5,
            "created_at": "2025-03-04T10:00:00Z",
            "custom_name": "Summaries",
            "model": 7,
            "context_window": 32000,
            "api_key_secret": None,
            "is_visible": True,
            "tags": [],
            "timeout": 60.0,
            "input_cost_per_token": None,
            "output_cost_per_token": None,
            # Setting and endpoint columns a later conversion folds into `parameters`
            # and `connection`.
            "temperature": 0.2,
            "max_tokens": 512,
            "top_p": None,
            "seed": 42,
            "base_url": "https://llm.example.com/v1",
            "api_version": None,
            # Legacy headers merge under extra_headers, which wins on a clash.
            "headers": {"X-Legacy": "1", "X-Team": "old"},
            "extra_headers": {"X-Team": "summaries"},
            # Fields no config model has any more.
            "api_key": "sk-legacy",
            "favorite": True,
            "is_default": False,
        }
    ],
    "EmbeddingConfig": [
        {
            "id": 51,
            "org": 3,
            "created_by": 5,
            "created_at": "2025-03-04T10:00:00Z",
            "custom_name": "Docs embedder",
            "model": 9,
            "api_key_secret": None,
            "is_visible": True,
            "tags": [],
            "extra_headers": {},
            "task_type": "retrieval_document",
            # Fields no config model has any more; an embedding config never had its own endpoint.
            "api_key": "sk-legacy",
            "base_url": "https://embed.example.com",
            "favorite": False,
        }
    ],
}

# Recorded from the release before the import/export framework left `tables`.
CONVERTED_CONFIGS_FILE = {
    "version": IMPORT_VERSION,
    "LLMConfig": [
        {
            "id": 41,
            "org": 3,
            "created_by": 5,
            "created_at": "2025-03-04T10:00:00Z",
            "custom_name": "Summaries",
            "model": 7,
            "context_window": 32000,
            "api_key_secret": None,
            "is_visible": True,
            "tags": [],
            "timeout": 60.0,
            "input_cost_per_token": None,
            "output_cost_per_token": None,
            "extra_headers": {"X-Legacy": "1", "X-Team": "summaries"},
            "parameters": {"temperature": 0.2, "max_tokens": 512, "seed": 42},
            "connection": {"base_url": "https://llm.example.com/v1"},
        }
    ],
    "EmbeddingConfig": [
        {
            "id": 51,
            "org": 3,
            "created_by": 5,
            "created_at": "2025-03-04T10:00:00Z",
            "custom_name": "Docs embedder",
            "model": 9,
            "api_key_secret": None,
            "is_visible": True,
            "tags": [],
            "extra_headers": {},
            "parameters": {"task_type": "retrieval_document"},
            "connection": {},
        }
    ],
}


def test_a_version_2_file_with_llm_and_embedding_configs_converts_to_the_recorded_current_data():
    assert convert_to_current_version(copy.deepcopy(VERSION_2_CONFIGS_FILE)) == CONVERTED_CONFIGS_FILE
