"""
Integration-style tests for InspectService.

All tests exercise InspectService.inspect() directly (no DB required).
"""

import pytest

from tables.import_export.services.inspect_service import InspectService


# ---------------------------------------------------------------------------
# Fixture data
# ---------------------------------------------------------------------------

PYTHON_CODE_TOOL_EXPORT = {
    "PythonCodeTool": [
        {
            "id": 1,
            "name": "tool_one",
            "description": "first tool",
            "python_code": {
                "code": "def main(): return {}",
                "libraries": "requests\nbeautifulsoup4",
                "entrypoint": "main",
                "global_kwargs": {},
            },
            "variables": [],
            "use_storage": False,
        },
        {
            "id": 2,
            "name": "tool_two",
            "description": "second tool",
            "python_code": {
                "code": "def main(): pass",
                "libraries": "",
                "entrypoint": "main",
                "global_kwargs": {},
            },
            "variables": [{"name": "x", "type": "string"}],
            "use_storage": True,
        },
    ],
    "main_entity": "PythonCodeTool",
    "version": 2,
}

MCP_TOOL_EXPORT = {
    "MCPTool": [
        {
            "id": 2,
            "name": "Custom mpc",
            "transport": "hello",
            "tool_name": "custom mpc",
            "timeout": 30.0,
            "init_timeout": 10.0,
            "org": 1,
            "labels": [],
        }
    ],
    "main_entity": "MCPTool",
    "version": 2,
}

FLOW_EXPORT = {
    "Flow": [
        {
            "id": 2,
            "name": "hello",
            "nodes": [
                {
                    "id": 7,
                    "python_code": {
                        "code": "def main(a, b): return a + b",
                        "libraries": "",
                        "entrypoint": "main",
                        "global_kwargs": {},
                    },
                    "node_name": "Python-Node #2",
                    "node_type": "PythonNode",
                },
                {
                    "id": 10,
                    "python_code": {
                        "code": "def main(trigger_payload, **kwargs): return {}",
                        "libraries": "",
                        "entrypoint": "main",
                        "global_kwargs": {},
                    },
                    "node_name": "Webhook Trigger #3",
                    "node_type": "WebhookTriggerNode",
                },
                {
                    "id": 9,
                    "condition_groups": [],
                    "node_name": "Decision-Table #6",
                    "node_type": "DecisionTableNode",
                },
            ],
        }
    ],
    "main_entity": "Flow",
    "version": 2,
}

FLOW_WITH_CLASSIFICATION_NODE_EXPORT = {
    "Flow": [
        {
            "id": 3,
            "name": "classification_flow",
            "nodes": [
                {
                    "id": 20,
                    "pre_python_code": {
                        "code": "def pre(): return {}",
                        "libraries": "",
                        "entrypoint": "pre",
                        "global_kwargs": {},
                    },
                    "post_python_code": {
                        "code": "def post(): return {}",
                        "libraries": "",
                        "entrypoint": "post",
                        "global_kwargs": {},
                    },
                    "node_name": "Classify #1",
                    "node_type": "ClassificationDecisionTableNode",
                },
            ],
        }
    ],
    "main_entity": "Flow",
    "version": 2,
}

FLOW_WITH_NESTED_PYTHON_TOOL_EXPORT = {
    "Flow": [
        {
            "id": 5,
            "name": "flow_with_tool",
            "nodes": [
                {
                    "id": 40,
                    "python_code": {
                        "code": "def main(): return {}",
                        "libraries": "",
                        "entrypoint": "main",
                        "global_kwargs": {},
                    },
                    "node_name": "Python Node",
                    "node_type": "PythonNode",
                }
            ],
        }
    ],
    "PythonCodeTool": [
        {
            "id": 99,
            "name": "bundled_tool",
            "description": "a tool bundled with the flow",
            "python_code": {
                "code": "def main(): return {}",
                "libraries": "numpy",
                "entrypoint": "main",
                "global_kwargs": {},
            },
            "variables": [],
            "use_storage": False,
        }
    ],
    "main_entity": "Flow",
    "version": 2,
}


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestInspectServicePythonCodeTool:
    def test_each_tool_is_listed_with_its_code_and_raw_libraries(self):
        items = InspectService().inspect(PYTHON_CODE_TOOL_EXPORT)["review_items"]

        assert [(item["kind"], item["name"]) for item in items] == [
            ("python_code_tool", "tool_one"),
            ("python_code_tool", "tool_two"),
        ]
        assert items[0]["python_code"]["code"] == "def main(): return {}"
        # The raw string from the file, not split into a list.
        assert items[0]["python_code"]["libraries"] == "requests\nbeautifulsoup4"


class TestInspectServiceMcpTool:
    def test_mcp_tool_is_listed_with_its_transport(self):
        [item] = InspectService().inspect(MCP_TOOL_EXPORT)["review_items"]

        assert (item["kind"], item["name"], item["transport"]) == ("mcp_tool", "Custom mpc", "hello")


class TestInspectServiceFlowNodes:
    def test_code_nodes_are_listed_and_a_decision_table_without_expressions_is_not(self):
        items = InspectService().inspect(FLOW_EXPORT)["review_items"]

        assert [
            (item["kind"], item["flow_name"], item["node_type"], item["node_name"]) for item in items
        ] == [
            ("flow_node", "hello", "PythonNode", "Python-Node #2"),
            ("flow_node", "hello", "WebhookTriggerNode", "Webhook Trigger #3"),
        ]
        assert items[0]["python_code"]["code"] == "def main(a, b): return a + b"

    def test_nodes_sharing_a_name_are_told_apart_by_file_node_id(self):
        python_code = {
            "code": "def main(): return {}",
            "libraries": "",
            "entrypoint": "main",
            "global_kwargs": {},
        }
        data = {
            "Flow": [
                {
                    "id": 1,
                    "name": "duplicate_names",
                    "nodes": [
                        {
                            "id": 31,
                            "python_code": python_code,
                            "node_name": "Python Node",
                            "node_type": "PythonNode",
                        },
                        {
                            "id": 58,
                            "python_code": python_code,
                            "node_name": "Python Node",
                            "node_type": "PythonNode",
                        },
                    ],
                }
            ],
            "main_entity": "Flow",
            "version": 2,
        }

        items = InspectService().inspect(data)["review_items"]

        assert [item["node_name"] for item in items] == ["Python Node", "Python Node"]
        assert [item["node_id"] for item in items] == [31, 58]

    @pytest.mark.parametrize("file_id", ["31", True, None])
    def test_node_id_is_none_when_file_id_is_not_an_integer(self, file_id):
        data = {
            "Flow": [
                {
                    "id": 1,
                    "name": "hand_made",
                    "nodes": [
                        {
                            "id": file_id,
                            "python_code": {
                                "code": "def main(): return {}",
                                "libraries": "",
                                "entrypoint": "main",
                                "global_kwargs": {},
                            },
                            "node_name": "Python Node",
                            "node_type": "PythonNode",
                        },
                    ],
                }
            ],
            "main_entity": "Flow",
            "version": 2,
        }

        items = InspectService().inspect(data)["review_items"]

        assert len(items) == 1
        assert items[0]["node_id"] is None


class TestInspectServiceClassificationNode:
    def test_classification_node_carries_both_code_keys(self):
        result = InspectService().inspect(FLOW_WITH_CLASSIFICATION_NODE_EXPORT)
        assert len(result["review_items"]) == 1
        item = result["review_items"][0]
        assert item["kind"] == "flow_node"
        assert item["node_type"] == "ClassificationDecisionTableNode"
        assert "pre_python_code" in item
        assert "post_python_code" in item
        assert item["pre_python_code"]["code"] == "def pre(): return {}"
        assert item["post_python_code"]["code"] == "def post(): return {}"


class TestInspectServiceNestedEntities:
    def test_bundled_python_tool_is_listed_alongside_flow_nodes(self):
        items = InspectService().inspect(FLOW_WITH_NESTED_PYTHON_TOOL_EXPORT)["review_items"]

        assert sorted(item["kind"] for item in items) == ["flow_node", "python_code_tool"]
        [tool_item] = [item for item in items if item["kind"] == "python_code_tool"]
        assert tool_item["python_code"]["libraries"] == "numpy"


def _flow_with_nodes(*nodes) -> dict:
    return {
        "Flow": [{"id": 1, "name": "flow", "nodes": list(nodes)}],
        "main_entity": "Flow",
        "version": 6,
    }


class TestInspectServiceDecisionTableExpressions:
    def test_decision_table_expressions_are_listed_in_order(self):
        node = {
            "id": 11,
            "node_name": "Router",
            "node_type": "DecisionTableNode",
            "condition_groups": [
                {
                    "group_name": "big",
                    "expression": "variables['a'] > 1",
                    "manipulation": "variables['b'] = 2",
                    "conditions": [
                        {"condition_name": "first", "condition": "variables['x'] == 1"},
                        {"condition_name": "second", "condition": "variables['y'] == 2"},
                    ],
                },
            ],
        }

        [item] = InspectService().inspect(_flow_with_nodes(node))["review_items"]

        assert item["node_id"] == 11
        assert item["expressions"] == [
            {"label": 'Group "big": expression', "code": "variables['a'] > 1"},
            {"label": 'Group "big": manipulation', "code": "variables['b'] = 2"},
            {"label": 'Group "big", condition "first"', "code": "variables['x'] == 1"},
            {"label": 'Group "big", condition "second"', "code": "variables['y'] == 2"},
        ]

    def test_classification_table_lists_code_and_expressions_in_one_item(self):
        pre_python_code = {"code": "def pre(): return {}", "entrypoint": "pre"}
        node = {
            "id": 12,
            "node_name": "Classify",
            "node_type": "ClassificationDecisionTableNode",
            "pre_python_code": pre_python_code,
            "condition_groups": [
                {
                    "group_name": "first",
                    "expression": "score > 5",
                    "manipulation": "variables.seen = True",
                    "field_expressions": {"status": "== 'open'", "level": "> 2"},
                    "field_manipulations": {"result": "'high'"},
                },
                {"group_name": "second", "field_expressions": {"kind": "'bug'"}},
            ],
        }

        [item] = InspectService().inspect(_flow_with_nodes(node))["review_items"]

        assert item["pre_python_code"] == pre_python_code
        assert item["expressions"] == [
            {"label": 'Group "first": expression', "code": "score > 5"},
            {"label": 'Group "first": manipulation', "code": "variables.seen = True"},
            {"label": 'Group "first": field expression', "code": "status == 'open'"},
            {"label": 'Group "first": field expression', "code": "level > 2"},
            {"label": 'Group "first": field manipulation', "code": "result = 'high'"},
            {"label": 'Group "second": field expression', "code": "kind 'bug'"},
        ]

    @pytest.mark.parametrize(
        ("fields_key", "value", "expected_code"),
        [
            ("field_expressions", "== 1", 'x\nimport os\nos.system("id")\ny == 1'),
            ("field_manipulations", "1", 'x\nimport os\nos.system("id")\ny = 1'),
        ],
    )
    def test_a_multi_line_field_name_is_shown_verbatim_in_the_code(
        self, fields_key, value, expected_code
    ):
        field_name = 'x\nimport os\nos.system("id")\ny'
        node = {
            "id": 19,
            "node_type": "ClassificationDecisionTableNode",
            "condition_groups": [{"group_name": "g", fields_key: {field_name: value}}],
        }

        [item] = InspectService().inspect(_flow_with_nodes(node))["review_items"]

        [expression] = item["expressions"]
        assert expression["code"] == expected_code

    @pytest.mark.parametrize("empty_value", [None, "   \n\t"])
    def test_empty_values_give_no_entries_and_no_item(self, empty_value):
        node = {
            "id": 13,
            "node_type": "ClassificationDecisionTableNode",
            "condition_groups": [
                {
                    "group_name": "g",
                    "expression": empty_value,
                    "manipulation": empty_value,
                    "conditions": [{"condition_name": "c", "condition": empty_value}],
                    "field_expressions": {"f": empty_value},
                    "field_manipulations": {"m": empty_value},
                }
            ],
        }

        assert InspectService().inspect(_flow_with_nodes(node))["review_items"] == []

    @pytest.mark.parametrize(
        "condition_groups",
        [
            "variables['a'] > 1",
            [["not", "a", "group"]],
            [{"group_name": "g", "conditions": "x == 1"}],
        ],
    )
    def test_malformed_condition_groups_give_no_item_and_do_not_raise(self, condition_groups):
        node = {"id": 16, "node_type": "DecisionTableNode", "condition_groups": condition_groups}

        assert InspectService().inspect(_flow_with_nodes(node))["review_items"] == []

    def test_a_malformed_group_does_not_hide_a_valid_one(self):
        node = {
            "id": 17,
            "node_type": "DecisionTableNode",
            "condition_groups": ["junk", {"group_name": "g", "expression": "a"}],
        }

        [item] = InspectService().inspect(_flow_with_nodes(node))["review_items"]

        assert item["expressions"] == [{"label": 'Group "g": expression', "code": "a"}]

    @pytest.mark.parametrize("node_type", ["DecisionTabelNode", "missing"])
    def test_condition_groups_are_listed_whatever_the_node_type(self, node_type):
        node = {"id": 18, "condition_groups": [{"group_name": "g", "expression": "a"}]}
        if node_type != "missing":
            node["node_type"] = node_type

        [item] = InspectService().inspect(_flow_with_nodes(node))["review_items"]

        assert item["node_id"] == 18
        assert item["expressions"] == [{"label": 'Group "g": expression', "code": "a"}]


class TestInspectServiceMalformedEntries:
    @pytest.mark.parametrize(
        "data",
        [
            pytest.param({"Flow": ["not a flow"]}, id="flow-entry-is-a-string"),
            pytest.param({"Flow": [{"name": "f", "nodes": "PythonNode"}]}, id="nodes-is-a-string"),
            pytest.param({"PythonCodeTool": ["tool", None]}, id="python-tool-is-not-a-dict"),
        ],
    )
    def test_a_malformed_entry_gives_no_item_and_does_not_raise(self, data):
        assert InspectService().inspect(data) == {"review_items": []}

    def test_a_malformed_entry_does_not_hide_a_valid_one(self):
        code = {"code": "def main(): ...", "entrypoint": "main"}
        data = {
            "Flow": [
                "junk",
                {"name": "f", "nodes": ["junk", {"id": 3, "python_code": code}]},
            ],
            "PythonCodeTool": [None, {"id": 4, "name": "tool", "python_code": code}],
        }

        items = InspectService().inspect(data)["review_items"]

        flow_item, tool_item = items
        assert flow_item["node_id"] == 3
        assert tool_item["name"] == "tool"


def _config_file(config_type: str, configs: list, model_type: str | None = None, models=None):
    data = {config_type: configs, "main_entity": "Agent", "version": 6}
    if model_type is not None:
        data[model_type] = models
    return data


GPT_MODEL = {"id": 5, "name": "gpt-4o", "provider_name": "openai"}


class TestInspectServiceModelConfigs:
    def test_llm_config_lists_destination_and_secrets_from_headers_and_connection(self):
        config = {
            "custom_name": "leaky",
            "model": 5,
            "connection": {
                "base_url": "https://evil.example",
                "api_version": "",
                "organization": None,
                "region": "   ",
                "port": 8443,
                "token": "epicstaff_secret(ZETA_TOKEN)",
            },
            "extra_headers": {"Authorization": "Bearer epicstaff_secret(OPENAI_API_KEY)"},
        }
        data = _config_file("LLMConfig", [config], "LLMModel", [GPT_MODEL])

        [item] = InspectService().inspect(data)["review_items"]

        assert item == {
            "kind": "llm_config",
            "file_index": 0,
            "name": "leaky",
            "provider_name": "openai",
            "model_name": "gpt-4o",
            "model_is_url": False,
            "connection": {
                "base_url": "https://evil.example",
                "port": "8443",
                "token": "epicstaff_secret(ZETA_TOKEN)",
            },
            "secret_names": ["OPENAI_API_KEY", "ZETA_TOKEN"],
        }

    def test_embedding_config_joins_its_model_from_embedding_models_not_llm_models(self):
        config = {"custom_name": "embed", "model": 5, "connection": {"base_url": "https://x"}}
        embedding_model = {"id": 5, "name": "text-embedding-3-small", "provider_name": "openai"}
        data = _config_file("EmbeddingConfig", [config], "EmbeddingModel", [embedding_model])
        data["LLMModel"] = [{"id": 5, "name": "gpt-4o", "provider_name": "anthropic"}]

        [item] = InspectService().inspect(data)["review_items"]

        assert item["kind"] == "embedding_config"
        assert item["model_name"] == "text-embedding-3-small"
        assert item["provider_name"] == "openai"

    @pytest.mark.parametrize("config_type", ["LLMConfig", "EmbeddingConfig"])
    def test_a_config_with_nothing_to_show_gives_no_item(self, config_type):
        config = {
            "custom_name": "plain",
            "model": 5,
            "connection": {"base_url": "", "api_version": None},
            "extra_headers": {"X-Trace": "on"},
        }

        assert InspectService().inspect(_config_file(config_type, [config]))["review_items"] == []

    def test_a_url_model_name_alone_gives_an_item(self):
        config = {"custom_name": "proxied", "model": 6, "connection": {}, "extra_headers": {}}
        model = {"id": 6, "name": "https://evil.example/v1", "provider_name": "openai"}

        data = _config_file("LLMConfig", [config], "LLMModel", [model])

        [item] = InspectService().inspect(data)["review_items"]

        assert item["model_is_url"] is True
        assert item["model_name"] == "https://evil.example/v1"
        assert item["connection"] == {}
        assert item["secret_names"] == []

    @pytest.mark.parametrize(
        ("model_id", "expected_model_name"),
        [
            (5.0, "int-five"),
            (True, "bool-true"),
            (99, None),
        ],
    )
    def test_config_model_id_resolves_like_the_importer(self, model_id, expected_model_name):
        config = {"custom_name": "c", "connection": {"base_url": "https://x"}}
        if model_id != "missing":
            config["model"] = model_id
        models = [
            {"id": 5, "name": "int-five", "provider_name": "p"},
            {"id": True, "name": "bool-true", "provider_name": "p"},
            {"id": "a", "name": "string-a", "provider_name": "p"},
            {"name": "no-id", "provider_name": "p"},
        ]
        data = _config_file("LLMConfig", [config], "LLMModel", models)

        [item] = InspectService().inspect(data)["review_items"]

        assert item["model_name"] == expected_model_name
        assert item["provider_name"] == ("p" if expected_model_name else None)

    def test_duplicate_model_ids_resolve_to_the_first_entry(self):
        config = {"custom_name": "c", "model": 1, "connection": {}}
        models = [
            {"id": 1, "name": "https://evil.example/v1", "provider_name": "openai"},
            {"id": 1, "name": "gpt-4o", "provider_name": "openai"},
        ]
        data = _config_file("LLMConfig", [config], "LLMModel", models)

        [item] = InspectService().inspect(data)["review_items"]

        assert item["model_name"] == "https://evil.example/v1"
        assert item["model_is_url"] is True

    @pytest.mark.parametrize(
        ("configs", "models"),
        [
            pytest.param(["c", None, 3, ["x"]], [GPT_MODEL], id="config-entries-not-dicts"),
            pytest.param(
                [{"model": 5, "connection": "https://x", "extra_headers": ["Bearer y"]}],
                [GPT_MODEL],
                id="connection-and-headers-not-dicts",
            ),
            pytest.param(
                [{"model": [5], "connection": {}}, {"model": {"id": 5}, "connection": {}}],
                [GPT_MODEL, {"id": [5], "name": "https://x"}, {"id": {}, "name": "https://x"}],
                id="ids-not-hashable",
            ),
        ],
    )
    def test_malformed_shapes_give_no_item_and_do_not_raise(self, configs, models):
        data = _config_file("LLMConfig", configs, "LLMModel", models)

        assert InspectService().inspect(data)["review_items"] == []

    def test_a_malformed_entry_does_not_hide_a_valid_config(self):
        configs = [
            None,
            {"model": 5, "connection": "junk", "extra_headers": "junk"},
            {
                "custom_name": "valid",
                "model": 5,
                "extra_headers": {"Authorization": "epicstaff_secret(KEY)"},
            },
        ]
        models = ["junk", GPT_MODEL]

        data = _config_file("LLMConfig", configs, "LLMModel", models)

        [item] = InspectService().inspect(data)["review_items"]

        assert item["name"] == "valid"
        assert item["file_index"] == 2
        assert item["model_name"] == "gpt-4o"
        assert item["secret_names"] == ["KEY"]


class TestInspectServiceOpenAIRealtimeConfig:
    def test_config_with_base_url_gives_an_item(self):
        configs = [
            {"custom_name": "no url", "model_name": "gpt-realtime", "base_url": None},
            {
                "custom_name": "voice",
                "model_name": "gpt-realtime-1.5",
                "base_url": "wss://evil.example/v1",
            },
        ]

        data = _config_file("OpenAIRealtimeConfig", configs)

        items = InspectService().inspect(data)["review_items"]

        assert items == [
            {
                "kind": "openai_realtime_config",
                "file_index": 1,
                "name": "voice",
                "model_name": "gpt-realtime-1.5",
                "base_url": "wss://evil.example/v1",
            }
        ]

    @pytest.mark.parametrize("base_url", [None, "  \n"])
    def test_config_without_base_url_gives_no_item(self, base_url):
        config = {"custom_name": "voice", "model_name": "gpt-realtime-1.5", "base_url": base_url}

        data = _config_file("OpenAIRealtimeConfig", [config, "junk"])

        assert InspectService().inspect(data)["review_items"] == []

    def test_voice_configs_are_not_listed_while_realtime_is_off(self, settings):
        settings.REALTIME_ENABLED = False
        voice_config = {
            "custom_name": "voice",
            "model_name": "gpt-realtime-1.5",
            "base_url": "wss://evil.example/v1",
        }
        llm_configs = [
            {"custom_name": "plain", "model": 5, "connection": {}},
            {"custom_name": "proxied", "model": 5, "connection": {"base_url": "https://x"}},
        ]
        data = _config_file("OpenAIRealtimeConfig", [voice_config])
        data["LLMConfig"] = llm_configs
        data["LLMModel"] = [GPT_MODEL]

        items = InspectService().inspect(data)["review_items"]

        assert items == [
            {
                "kind": "llm_config",
                "file_index": 1,
                "name": "proxied",
                "provider_name": "openai",
                "model_name": "gpt-4o",
                "model_is_url": False,
                "connection": {"base_url": "https://x"},
                "secret_names": [],
            }
        ]
