"""Old export files are converted to the current shape before import.

Each conversion is a pure dict transform — no DB access required.
"""

import copy
import time

import pytest

from src.shared.models import variable_adapter
from import_export.constants import IMPORT_VERSION, VENV_NAME_MAX_LENGTH
from import_export.enums import EntityType
from proxies.import_export.serializers.venv import VenvImportSerializer
from import_export.version_conversions.base import VersionConverter
from import_export.version_conversions.convertions.version_1_to_2 import v1_to_v2
from import_export.version_conversions.convertions.version_2_to_3 import v2_to_v3
from import_export.version_conversions.convertions.version_3_to_4 import v3_to_v4
from import_export.version_conversions.convertions.version_4_to_5 import v4_to_v5
from import_export.version_conversions.convertions.version_5_to_6 import v5_to_v6
from import_export.version_conversions.convertions.version_6_to_7 import v6_to_v7


# ──────────────────────────────────────────
# v1 -> v2: args_schema and config fields become variables
# ──────────────────────────────────────────


def test_v1_tool_args_schema_and_config_fields_become_variables():
    data = v1_to_v2(
        {
            EntityType.PYTHON_CODE_TOOL: [
                {
                    "name": "SplitMachines",
                    "args_schema": {
                        "type": "object",
                        "required": ["machines"],
                        "properties": {
                            "count": {"type": ["integer", "null"], "description": "How many"},
                            "note": {"description": "free text"},
                            "machines": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "required": ["weight"],
                                    "properties": {
                                        "weight": {"type": "number", "description": "kg"}
                                    },
                                },
                            },
                            "api_key": {"type": "string", "input_type": "user_input"},
                        },
                    },
                    "python_code_tool_config_fields": [
                        {
                            "name": "token",
                            "data_type": "integer",
                            "description": "The token",
                            "required": False,
                        }
                    ],
                }
            ]
        }
    )

    [tool] = data[EntityType.PYTHON_CODE_TOOL]
    assert "args_schema" not in tool
    assert "python_code_tool_config_fields" not in tool
    assert tool["variables"] == [
        {
            "name": "count",
            "input_type": "agent_input",
            "required": False,
            "type": "number",
            "description": "How many",
            "default_value": None,
        },
        {
            "name": "note",
            "input_type": "agent_input",
            "required": False,
            "type": "string",
            "description": "free text",
            "default_value": None,
        },
        {
            "name": "machines",
            "input_type": "agent_input",
            "required": True,
            "type": "array",
            "description": "",
            "default_value": None,
            "item": {
                "type": "object",
                "description": "",
                "default_value": None,
                "properties": {
                    "weight": {"type": "number", "description": "kg", "default_value": None}
                },
                "required_properties": ["weight"],
            },
        },
        {
            "name": "api_key",
            "input_type": "user_input",
            "required": False,
            "type": "string",
            "description": "",
            "default_value": None,
        },
        {
            "name": "token",
            "input_type": "user_input",
            "required": False,
            "type": "number",
            "description": "The token",
            "default_value": None,
        },
    ]
    for variable in tool["variables"]:
        variable_adapter.validate_python(variable)


def test_v1_tool_with_an_unknown_input_type_is_refused():
    data = {
        EntityType.PYTHON_CODE_TOOL: [
            {
                "name": "Typo",
                "args_schema": {
                    "type": "object",
                    "properties": {"api_key": {"type": "string", "input_type": "user_inpt"}},
                },
            }
        ]
    }

    with pytest.raises(ValueError):
        v1_to_v2(data)


def test_a_tool_already_in_the_v2_shape_keeps_its_variables():
    variables = [{"name": "q", "type": "string", "input_type": "agent_input"}]
    tool = {"id": 5, "name": "lookup", "variables": variables}

    data = v1_to_v2({EntityType.PYTHON_CODE_TOOL: [copy.deepcopy(tool)]})

    assert data[EntityType.PYTHON_CODE_TOOL] == [tool]


# ──────────────────────────────────────────
# v2 -> v3: removed node fields, prompt refs, stale config fields
# ──────────────────────────────────────────


def test_v2_flow_nodes_are_converted_and_retired_node_types_left_as_they_are():
    crew_node = {"id": 100, "node_type": "CrewNode", "node_name": "Crew #1", "crew": 200}
    code_agent_node = {"id": 999, "node_type": "CodeAgentNode", "some_legacy_field": "x"}
    bundle = {
        EntityType.GRAPH: [
            {
                "id": 10,
                "nodes": [
                    copy.deepcopy(crew_node),
                    copy.deepcopy(code_agent_node),
                    {
                        "id": 500,
                        "node_type": "PythonNode",
                        "stream_config": {"enabled": True},
                        "python_code": {"code": "print(1)"},
                    },
                    {
                        "id": 600,
                        "node_type": "ClassificationDecisionTableNode",
                        "prompt_configs": [
                            {"id": 50, "prompt_key": "intent_a"},
                            {"id": 51, "prompt_key": "intent_b"},
                        ],
                        "condition_groups": [
                            {"id": 700, "prompt_id": "intent_b"},
                            {"id": 701, "prompt_id": "unknown_key"},
                        ],
                    },
                ],
            }
        ]
    }

    crew, code_agent, python, table = v2_to_v3(bundle)[EntityType.GRAPH][0]["nodes"]

    assert crew == crew_node
    assert code_agent == code_agent_node
    assert python == {"id": 500, "node_type": "PythonNode", "python_code": {"code": "print(1)"}}
    assert table["condition_groups"] == [{"id": 700, "prompt": 51}, {"id": 701, "prompt": None}]


def test_v2_node_file_nodes_are_converted_like_a_flow_s():
    """A node file lists its nodes at the top level, untagged; release 1.1.2 prompt configs
    carry no id, so the group keeps the prompt key."""
    data = v2_to_v3(
        {
            EntityType.PYTHON_NODE: [{"id": 1, "stream_config": {"enabled": True}}],
            EntityType.CLASSIFICATION_DECISION_TABLE_NODE: [
                {
                    "id": 2,
                    "prompt_configs": [{"prompt_key": "triage", "prompt_text": "..."}],
                    "condition_groups": [{"group_name": "a", "prompt_id": "triage"}],
                }
            ],
        }
    )

    assert data[EntityType.PYTHON_NODE] == [{"id": 1}]
    [table] = data[EntityType.CLASSIFICATION_DECISION_TABLE_NODE]
    assert table["condition_groups"] == [{"group_name": "a", "prompt": "triage"}]


_PYTHON_CODE = {"libraries": "", "code": "print('hi')", "entrypoint": "main", "global_kwargs": {}}


@pytest.mark.parametrize(
    ("entity_type", "entry", "expected"),
    [
        pytest.param(
            EntityType.LLM_CONFIG,
            {"id": 400, "custom_name": "c", "temperature": 0.7, "tags": [1], "response_format": None},
            {"id": 400, "custom_name": "c", "temperature": 0.7, "tags": [1]},
            id="llm-config-stale-field",
        ),
        pytest.param(
            EntityType.LLM_CONFIG,
            {
                "id": 402,
                "headers": {"X-Legacy": "legacy", "X-Shared": "from-legacy"},
                "extra_headers": {"X-New": "new", "X-Shared": "from-extra"},
            },
            {
                "id": 402,
                "extra_headers": {"X-Legacy": "legacy", "X-New": "new", "X-Shared": "from-extra"},
            },
            id="llm-config-legacy-headers-merged",
        ),
        pytest.param(
            EntityType.EMBEDDING_CONFIG,
            {"id": 500, "custom_name": "e", "task_type": "retrieval_document", "dimensions": 1536},
            {"id": 500, "custom_name": "e", "task_type": "retrieval_document"},
            id="embedding-config-stale-field",
        ),
        pytest.param(
            EntityType.MCP_TOOL,
            {"id": 600, "name": "m", "tool_name": "search", "labels": [1, 2], "auth": "token"},
            {"id": 600, "name": "m", "tool_name": "search", "labels": [1, 2]},
            id="mcp-tool-stale-field",
        ),
        pytest.param(
            EntityType.PYTHON_CODE_TOOL,
            {
                "id": 700,
                "name": "t",
                "python_code": _PYTHON_CODE,
                "python_code_tool_config": [],
                "variables": [],
                "labels": [1],
                "favorite": True,
            },
            {
                "id": 700,
                "name": "t",
                "python_code": _PYTHON_CODE,
                "python_code_tool_config": [],
                "variables": [],
                "labels": [1],
            },
            id="python-code-tool-stale-field",
        ),
    ],
)
def test_v2_fields_the_current_models_lack_are_stripped_and_the_rest_kept(
    entity_type, entry, expected
):
    data = v2_to_v3({entity_type: [copy.deepcopy(entry)]})

    assert data[entity_type] == [expected]


# ──────────────────────────────────────────
# v3 -> v4: the "#N" badge moves into node_number
# ──────────────────────────────────────────


def _v3_bundle(*nodes):
    return {"version": 3, "main_entity": "Flow", EntityType.GRAPH: [{"id": 10, "nodes": list(nodes)}]}


@pytest.mark.parametrize(
    ("node_name", "metadata_number", "expected"),
    [
        ("Agent #4", 4, ("Agent", 4)),
        ("Agent #4", None, ("Agent", 4)),
        ("Step #2", 5, ("Step #2", 5)),
        ("Plain", 6, ("Plain", 6)),
        ("#7", None, ("#7", 7)),
        ("Agent #4", True, ("Agent", 4)),
        ("Agent #1000001", None, ("Agent #1000001", None)),
        ("Plain", 1_000_001, ("Plain", None)),
        ("A #1 #2", None, ("A #1", 2)),
        ("Agent #²", None, ("Agent #²", None)),
    ],
)
def test_v3_badge_moves_from_name_and_metadata_into_node_number(
    node_name, metadata_number, expected
):
    bundle = _v3_bundle(
        {
            "id": 1,
            "node_type": "AgentNode",
            "node_name": node_name,
            "metadata": {"nodeNumber": metadata_number, "position": {"x": 1, "y": 2}},
        }
    )

    node = v3_to_v4(bundle)[EntityType.GRAPH][0]["nodes"][0]

    assert (node["node_name"], node["node_number"]) == expected
    assert node["metadata"] == {"position": {"x": 1, "y": 2}}


@pytest.mark.parametrize(
    "node",
    [
        # Snapshots rewritten by the backfill migration are clean but still say version 3.
        {"id": 1, "node_type": "PythonNode", "node_name": "Step #2", "node_number": 5},
        {"id": 2, "node_type": "StartNode", "metadata": {"nodeNumber": 1}},
    ],
    ids=["already-numbered", "no-name"],
)
def test_v3_node_with_no_badge_to_move_is_left_untouched(node):
    bundle = _v3_bundle(copy.deepcopy(node))

    assert v3_to_v4(bundle)[EntityType.GRAPH][0]["nodes"][0] == node


def test_v3_badge_split_runs_in_linear_time_on_long_inner_whitespace():
    # Sized so the former quadratic regex search took about a second.
    node_name = "a" + " " * 20_000 + "#x"
    bundle = _v3_bundle({"id": 1, "node_type": "AgentNode", "node_name": node_name})

    started = time.perf_counter()
    node = v3_to_v4(bundle)[EntityType.GRAPH][0]["nodes"][0]

    assert time.perf_counter() - started < 0.1
    assert (node["node_name"], node["node_number"]) == (node_name, None)


# ──────────────────────────────────────────
# v4 -> v5: libraries move onto an environment of their own
# ──────────────────────────────────────────


def _tool(name: str, libraries: str) -> dict:
    return {"name": name, "python_code": {"code": f"# {name}", "libraries": libraries}}


@pytest.mark.parametrize(
    ("libraries", "expected_libs"),
    [
        ("httpx>=0.28", [{"name": "httpx", "specification": ">=0.28"}]),
        # A legacy file cannot be edited to fix it: an entry pip cannot read is dropped.
        ("httpx ../../etc/passwd", [{"name": "httpx", "specification": ""}]),
        # A venv library is a name and a specifier; there is nowhere to put extras.
        ("requests[socks]>=2", [{"name": "requests", "specification": ">=2"}]),
    ],
)
def test_v4_libraries_become_an_environment_the_code_names(libraries, expected_libs):
    data = v4_to_v5({EntityType.PYTHON_CODE_TOOL: [_tool("scraper", libraries)]})

    [venv] = data[EntityType.VENV]
    assert venv["libs"] == expected_libs
    python_code = data[EntityType.PYTHON_CODE_TOOL][0]["python_code"]
    assert python_code["venv"] == venv["id"]
    assert "libraries" not in python_code


def test_v4_the_same_libraries_share_one_environment():
    """In v3 they were one install; keeping them apart would build it twice."""
    data = v4_to_v5(
        {
            EntityType.PYTHON_CODE_TOOL: [
                _tool("one", "httpx beautifulsoup4"),
                _tool("two", "beautifulsoup4 httpx"),
            ]
        }
    )

    assert len(data[EntityType.VENV]) == 1
    tools = data[EntityType.PYTHON_CODE_TOOL]
    assert tools[0]["python_code"]["venv"] == tools[1]["python_code"]["venv"]


def test_v4_code_without_libraries_names_no_environment():
    data = v4_to_v5({EntityType.PYTHON_CODE_TOOL: [_tool("plain", "")]})

    assert EntityType.VENV not in data
    assert "venv" not in data[EntityType.PYTHON_CODE_TOOL][0]["python_code"]


def test_v4_every_code_slot_of_a_flow_is_converted():
    data = v4_to_v5(
        {
            EntityType.GRAPH: [
                {
                    "nodes": [
                        {
                            "node_type": "PythonNode",
                            "node_name": "n1",
                            "python_code": {"code": "a", "libraries": "httpx"},
                        },
                        {
                            "node_type": "WebhookTriggerNode",
                            "node_name": "n2",
                            "python_code": {"code": "b", "libraries": "httpx"},
                        },
                        {
                            "node_type": "ClassificationDecisionTableNode",
                            "node_name": "n3",
                            "pre_python_code": {"code": "c", "libraries": "httpx"},
                            "post_python_code": {"code": "d", "libraries": "pydantic"},
                        },
                        {"node_type": "StartNode", "node_name": "n4"},
                    ]
                }
            ]
        }
    )

    assert len(data[EntityType.VENV]) == 2
    nodes = {node["node_name"]: node for node in data[EntityType.GRAPH][0]["nodes"]}
    shared = nodes["n1"]["python_code"]["venv"]
    assert nodes["n2"]["python_code"]["venv"] == shared
    assert nodes["n3"]["pre_python_code"]["venv"] == shared
    assert nodes["n3"]["post_python_code"]["venv"] != shared


@pytest.mark.parametrize(
    ("owner", "expected"),
    [
        ("scraper", "scraper-venv"),
        # Copies made by v1.3 are named with a `#`, which the sandbox refuses in a venv name.
        ("File Compressor Tool #2", "File Compressor Tool 2-venv"),
        ("Інструмент", "imported-venv-1"),
        ("a" * 249 + " b", "a" * 249 + "-venv"),
    ],
)
def test_v4_environment_is_named_after_its_owner_in_characters_the_sandbox_takes(
    owner, expected
):
    data = v4_to_v5({EntityType.PYTHON_CODE_TOOL: [_tool(owner, "httpx")]})

    assert data[EntityType.VENV][0]["name"] == expected


def test_v4_long_owner_names_still_fit_the_sandbox_and_stay_distinct():
    data = v4_to_v5(
        {
            EntityType.PYTHON_CODE_TOOL: [
                _tool("x" * 400, "httpx"),
                _tool("x" * 400 + " copy", "pydantic"),
            ]
        }
    )

    names = [venv["name"] for venv in data[EntityType.VENV]]
    assert all(len(name) <= VENV_NAME_MAX_LENGTH for name in names)
    assert len(set(names)) == 2


@pytest.mark.parametrize(
    ("owner", "libraries"),
    [
        ("Tool #2", "requests[socks]>=2"),
        ("Інструмент", "pydantic==2.0,<3"),
        ("y" * 400, "httpx ../../etc/passwd"),
    ],
)
def test_v4_environment_passes_the_venv_import_serializer(owner, libraries):
    """The converter feeds the venv serializer, so its output has to pass it."""
    data = v4_to_v5({EntityType.PYTHON_CODE_TOOL: [_tool(owner, libraries)]})

    [venv] = data[EntityType.VENV]
    serializer = VenvImportSerializer(data=venv)
    assert serializer.is_valid(), serializer.errors


def test_v4_code_already_naming_an_environment_is_left_as_it_is():
    node_file = {
        EntityType.VENV: [{"id": 3, "name": "fetch-venv", "libs": []}],
        EntityType.PYTHON_NODE: [{"id": 1, "python_code": {"code": "...", "venv": 3}}],
    }

    assert v4_to_v5(copy.deepcopy(node_file)) == node_file


# ──────────────────────────────────────────
# v5 -> v6: endpoint columns fold into `connection`
# ──────────────────────────────────────────

GATEWAY = "https://gateway.example/openai"


def _v5_llm_model(**fields) -> dict:
    return {"id": 7, "name": "gateway-gpt", "provider_name": "azure", "is_custom": True, **fields}


def _v5_llm_config(**fields) -> dict:
    return {"id": 70, "custom_name": "gateway config", "model": 7, **fields}


@pytest.mark.parametrize(
    ("models", "config", "expected_connection"),
    [
        pytest.param(
            # Runs read the endpoint from the model row only; the config's fills what it lacks.
            [_v5_llm_model(base_url=GATEWAY, api_version="")],
            _v5_llm_config(base_url="https://own.example", api_version="2024-06-01"),
            {"base_url": GATEWAY, "api_version": "2024-06-01"},
            id="model-endpoint-wins",
        ),
        pytest.param(
            [_v5_llm_model(is_custom=False, base_url=GATEWAY)],
            _v5_llm_config(),
            {},
            id="built-in-model-endpoint-not-copied",
        ),
        pytest.param(
            [],
            _v5_llm_config(model=999, base_url=GATEWAY),
            {"base_url": GATEWAY},
            id="model-not-in-file",
        ),
    ],
)
def test_v5_llm_config_connection_takes_the_custom_model_s_endpoint(
    models, config, expected_connection
):
    data = v5_to_v6({EntityType.LLM_MODEL: models, EntityType.LLM_CONFIG: [config]})

    assert data[EntityType.LLM_CONFIG][0]["connection"] == expected_connection
    assert all("base_url" not in model for model in data[EntityType.LLM_MODEL])


class TestV6ToV7:
    """From v7 on an agent has no function calling model (`fcm_llm_config` is dropped),
    and agents and Classification Decision Table nodes may use the organization default
    model. A v6 entity never did, so it imports with `use_default_llm_config` off."""

    def test_the_function_calling_model_key_is_dropped_whatever_it_held(self):
        data = v6_to_v7(
            {
                EntityType.AGENT_DEFINITION: [
                    {"id": 1, "name": "writer", "llm_config": 70, "fcm_llm_config": 71},
                    {"id": 2, "name": "reviewer", "llm_config": 70, "fcm_llm_config": None},
                    # A hand-made file may leave the key out.
                    {"id": 3, "name": "editor", "llm_config": None},
                ]
            }
        )

        assert data[EntityType.AGENT_DEFINITION] == [
            {"id": 1, "name": "writer", "llm_config": 70, "use_default_llm_config": False},
            {"id": 2, "name": "reviewer", "llm_config": 70, "use_default_llm_config": False},
            {"id": 3, "name": "editor", "llm_config": None, "use_default_llm_config": False},
        ]

    def test_an_entity_without_a_model_does_not_start_using_the_organization_default(self):
        data = v6_to_v7(
            {
                EntityType.AGENT_DEFINITION: [{"id": 1, "llm_config": None}],
                EntityType.GRAPH: [
                    {
                        "id": 10,
                        "nodes": [
                            {
                                "id": 2,
                                "node_type": "ClassificationDecisionTableNode",
                                "default_llm_config": None,
                            },
                            {"id": 3, "node_type": "PythonNode"},
                        ],
                    }
                ],
                # A partial export lists its nodes at the top level, untagged.
                EntityType.CLASSIFICATION_DECISION_TABLE_NODE: [
                    {"id": 4, "default_llm_config": None}
                ],
            }
        )

        assert data[EntityType.AGENT_DEFINITION] == [
            {"id": 1, "llm_config": None, "use_default_llm_config": False}
        ]
        assert data[EntityType.GRAPH][0]["nodes"] == [
            {
                "id": 2,
                "node_type": "ClassificationDecisionTableNode",
                "default_llm_config": None,
                "use_default_llm_config": False,
            },
            {"id": 3, "node_type": "PythonNode"},
        ]
        assert data[EntityType.CLASSIFICATION_DECISION_TABLE_NODE] == [
            {"id": 4, "default_llm_config": None, "use_default_llm_config": False}
        ]

    def test_an_entry_already_using_the_organization_default_keeps_it(self):
        data = v6_to_v7(
            {
                EntityType.AGENT_DEFINITION: [
                    {"id": 1, "llm_config": None, "use_default_llm_config": True}
                ],
                EntityType.CLASSIFICATION_DECISION_TABLE_NODE: [
                    {"id": 2, "default_llm_config": None, "use_default_llm_config": True}
                ],
            }
        )

        assert data[EntityType.AGENT_DEFINITION][0]["use_default_llm_config"] is True
        assert (
            data[EntityType.CLASSIFICATION_DECISION_TABLE_NODE][0]["use_default_llm_config"]
            is True
        )


# ──────────────────────────────────────────
# The whole chain
# ──────────────────────────────────────────


def test_a_version_1_file_reaches_the_current_version_with_its_settings():
    """v2->v3 strips fields the current model lacks; the folded columns must survive it."""
    bundle = {
        EntityType.LLM_MODEL: [_v5_llm_model(base_url=GATEWAY)],
        EntityType.LLM_CONFIG: [
            _v5_llm_config(temperature=0.2, base_url=None, headers={"X-Legacy": "1"})
        ],
        EntityType.EMBEDDING_CONFIG: [
            {"id": 30, "custom_name": "embed", "model": 3, "task_type": "retrieval_query"}
        ],
    }

    converted = VersionConverter.convert(bundle)

    assert converted["version"] == IMPORT_VERSION
    [config] = converted[EntityType.LLM_CONFIG]
    assert config["parameters"] == {"temperature": 0.2}
    assert config["connection"] == {"base_url": GATEWAY}
    assert config["extra_headers"] == {"X-Legacy": "1"}
    assert converted[EntityType.EMBEDDING_CONFIG][0]["parameters"] == {
        "task_type": "retrieval_query"
    }


def test_an_unversioned_release_1_3_node_file_reaches_the_current_shape():
    node_file = {
        EntityType.PYTHON_NODE: [
            {
                "id": 1,
                "node_name": "Fetch #2",
                "metadata": {"nodeNumber": 2},
                "python_code": {"code": "...", "libraries": "httpx"},
            }
        ],
        EntityType.PYTHON_CODE_TOOL: [
            {
                "id": 5,
                "name": "lookup",
                "args_schema": {"type": "object", "properties": {"q": {"type": "string"}}},
                "python_code_tool_config_fields": [],
                "python_code": {"code": "...", "libraries": ""},
            }
        ],
    }

    converted = VersionConverter.convert(node_file)

    assert converted["version"] == IMPORT_VERSION
    [python_node] = converted[EntityType.PYTHON_NODE]
    assert (python_node["node_name"], python_node["node_number"]) == ("Fetch", 2)
    [venv] = converted[EntityType.VENV]
    assert python_node["python_code"]["venv"] == venv["id"]
    [tool] = converted[EntityType.PYTHON_CODE_TOOL]
    assert [variable["name"] for variable in tool["variables"]] == ["q"]
    assert "args_schema" not in tool
