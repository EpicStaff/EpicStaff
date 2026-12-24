"""Loading the example-flow catalog: each validation rule rejects its own case.

`load_example_catalog` reads a folder of export files and its `catalog.json`, and refuses
the whole catalog at the first problem with `<slug>: <reason>`, or `<file name>: <reason>`
for a file the catalog does not list. It reads no database, so these tests use none.
"""

import pytest

from tables.services.example_flows.catalog import ExampleCatalogError, load_example_catalog
from tests.example_flow_fixtures import (
    agent_definition,
    agent_node,
    catalog_example,
    catalog_label,
    cdt_node,
    cdt_prompt,
    chain,
    end_node,
    export_file,
    flow,
    inline_surface,
    knowledge_link,
    knowledge_node,
    next_file_id,
    node_of,
    python_node,
    python_tool,
    start_node,
    surface,
    tool_connection,
    venv,
    write_example_folder,
)

SLUG = "support-triage"
LABEL_ID = 1


def _valid_example() -> dict:
    """An example every rule accepts, with a place for each rule's case.

    The agent owns one surface and has a shared one, both linking the same Python tool,
    whose `python_code_tool_config` is an empty list. A Python node runs in a virtual
    environment that installs one public library.
    """
    start = start_node()
    research = agent_node(11, "Research", inline_surface=inline_surface(tool_ids=[21]))
    route = cdt_node("Route", prompts=[cdt_prompt("urgency")])
    lookup = knowledge_node("Policy lookup", rag_type="naive")
    count = python_node("Count words", venv=61)
    end = end_node()
    return export_file(
        flow(
            "Support triage",
            [start, research, route, lookup, count, end],
            edges=chain(start, research, end),
        ),
        AgentDefinition=[
            agent_definition(11, "Researcher", owned_surface_ids=[31], shared_surface_ids=[32])
        ],
        Surface=[
            surface(31, "Researcher notes", tool_ids=[21]),
            surface(32, "Shared writing tools", tool_ids=[21]),
        ],
        PythonCodeTool=[python_tool(21, "word_count")],
        Venv=[venv(61, "text-tools", [{"name": "httpx", "specification": ">=0.28"}])],
    )


def _write(tmp_path_factory, *, examples, files, labels=None):
    return write_example_folder(
        tmp_path_factory.mktemp("example_flows"),
        examples=examples,
        files=files,
        labels=labels if labels is not None else [catalog_label(LABEL_ID, "Support", "blue")],
    )


def _surface_entry(export_data: dict, surface_id: int) -> dict:
    [entry] = [entry for entry in export_data["Surface"] if entry["id"] == surface_id]
    return entry


def _add_second_flow(export_data):
    export_data["Flow"].append(flow("Another flow", [start_node(), end_node()]))


def _add_off_allowlist_key(export_data):
    # What an export with "Include knowledge data" checked carries.
    export_data["SourceCollection"] = [{"id": 41, "collection_name": "Author docs"}]


def _add_off_allowlist_node(export_data):
    export_data["Flow"][0]["nodes"].append(
        {
            "node_type": "KeyValueNode",
            "id": next_file_id(),
            "uuid": "5d0a3c55-6c1e-4a3e-9a63-0b7f9b2f1a11",
            "metadata": {},
            "node_name": "Remember",
            "node_number": 90,
            "input_map": {},
            "output_variable_path": None,
            "key_value_table": None,
            "mode": "read",
            "entries": [],
        }
    )


def _add_secret_marker(export_data):
    _surface_entry(export_data, 32)["tools"]["PythonCodeTool"] = [
        tool_connection(21, settings={"api_key": "epicstaff_secret(OPENAI_KEY)"})
    ]


def _add_tool_config_values(export_data):
    export_data["PythonCodeTool"][0]["python_code_tool_config"] = [
        {"name": "production", "configuration": {"token": "abc123"}}
    ]


def _link_knowledge_on_shared_surface(export_data):
    _surface_entry(export_data, 32)["knowledge"] = [knowledge_link()]


def _link_knowledge_on_owned_surface(export_data):
    _surface_entry(export_data, 31)["knowledge"] = [knowledge_link()]


def _link_knowledge_on_inline_surface(export_data):
    node_of(export_data, "AgentNode")["inline_surface"]["knowledge"] = [knowledge_link()]


def _drop_rag_type(export_data):
    node_of(export_data, "KnowledgeNode")["rag_type"] = None


def _make_prompt_a_decision_model(export_data):
    [prompt] = node_of(export_data, "ClassificationDecisionTableNode")["prompt_configs"]
    prompt.update(kind="decision", llm_config=None, decision_config=5)


def _add_refused_placeholder(export_data):
    node_of(export_data, "AgentNode")["tasks"][0]["instructions"] = "Summarize {topic!r}"


def _repeat_node_uuid(export_data):
    agent_uuid = node_of(export_data, "AgentNode")["uuid"]
    node_of(export_data, "ClassificationDecisionTableNode")["uuid"] = agent_uuid


def _install_custom_library(export_data):
    [library] = export_data["Venv"][0]["libs"]
    library["is_custom"] = True


def test_a_valid_example_with_an_empty_tool_config_list_loads(tmp_path_factory):
    folder = _write(
        tmp_path_factory,
        examples=[catalog_example(SLUG, label_ids=[LABEL_ID])],
        files={f"{SLUG}.json": _valid_example()},
    )

    catalog = load_example_catalog(folder)

    assert [example.slug for example in catalog.examples] == [SLUG]


@pytest.mark.parametrize(
    "break_rule",
    [
        pytest.param(lambda data: data.update(main_entity="AgentDefinition"), id="main-entity-not-flow"),
        pytest.param(_add_second_flow, id="two-flow-entries"),
        pytest.param(_add_off_allowlist_key, id="top-level-key-off-allowlist"),
        pytest.param(_add_off_allowlist_node, id="node-type-off-allowlist"),
        pytest.param(_add_secret_marker, id="secret-marker"),
        pytest.param(_add_tool_config_values, id="python-tool-config-values"),
        pytest.param(_link_knowledge_on_shared_surface, id="knowledge-on-surface-entry"),
        pytest.param(_link_knowledge_on_owned_surface, id="knowledge-on-owned-surface"),
        pytest.param(_link_knowledge_on_inline_surface, id="knowledge-on-inline-node-surface"),
        pytest.param(_drop_rag_type, id="knowledge-node-without-rag-type"),
        pytest.param(_make_prompt_a_decision_model, id="decision-model-cdt-prompt"),
        pytest.param(_add_refused_placeholder, id="refused-template-placeholder"),
        pytest.param(_repeat_node_uuid, id="duplicate-node-uuid"),
        pytest.param(_install_custom_library, id="venv-installs-a-custom-library"),
    ],
)
def test_an_example_file_breaking_a_rule_rejects_the_catalog(tmp_path_factory, break_rule):
    export_data = _valid_example()
    break_rule(export_data)
    folder = _write(
        tmp_path_factory,
        examples=[catalog_example(SLUG, label_ids=[LABEL_ID])],
        files={f"{SLUG}.json": export_data},
    )

    with pytest.raises(ExampleCatalogError) as error_info:
        load_example_catalog(folder)

    assert str(error_info.value).startswith(f"{SLUG}: ")


def _duplicate_slug():
    return {
        "examples": [
            catalog_example(SLUG, file="first.json"),
            catalog_example(SLUG, file="second.json"),
        ],
        "files": {"first.json": _valid_example(), "second.json": _valid_example()},
        "prefix": f"{SLUG}: ",
    }


def _slug_breaking_the_pattern():
    return {
        "examples": [catalog_example("Support_Triage")],
        "files": {"Support_Triage.json": _valid_example()},
        "prefix": "Support_Triage: ",
    }


def _undeclared_label_id():
    return {
        "examples": [catalog_example(SLUG, label_ids=[99])],
        "files": {f"{SLUG}.json": _valid_example()},
        "prefix": f"{SLUG}: ",
    }


def _listed_file_missing():
    return {
        "examples": [catalog_example(SLUG, file="ghost.json")],
        "files": {},
        "prefix": f"{SLUG}: ",
    }


def _json_file_not_listed():
    return {
        "examples": [catalog_example(SLUG)],
        "files": {f"{SLUG}.json": _valid_example(), "stray.json": _valid_example()},
        "prefix": "stray.json: ",
    }


def _label_with_an_unknown_colour():
    return {
        "examples": [catalog_example(SLUG, label_ids=[LABEL_ID])],
        "files": {f"{SLUG}.json": _valid_example()},
        "labels": [catalog_label(LABEL_ID, "Support", "pink")],
        "prefix": "catalog.json: ",
    }


def _duplicate_label_id():
    return {
        "examples": [catalog_example(SLUG, label_ids=[LABEL_ID])],
        "files": {f"{SLUG}.json": _valid_example()},
        "labels": [
            catalog_label(LABEL_ID, "Support", "blue"),
            catalog_label(LABEL_ID, "Sales", "green"),
        ],
        "prefix": "catalog.json: ",
    }


@pytest.mark.parametrize(
    "broken_catalog",
    [
        pytest.param(_duplicate_slug, id="duplicate-slug"),
        pytest.param(_slug_breaking_the_pattern, id="slug-breaks-the-pattern"),
        pytest.param(_undeclared_label_id, id="undeclared-label-id"),
        pytest.param(_listed_file_missing, id="listed-file-missing"),
        pytest.param(_json_file_not_listed, id="json-file-not-listed"),
        pytest.param(_label_with_an_unknown_colour, id="label-with-an-unknown-colour"),
        pytest.param(_duplicate_label_id, id="duplicate-label-id"),
    ],
)
def test_a_catalog_breaking_its_own_rules_is_rejected(tmp_path_factory, broken_catalog):
    case = broken_catalog()
    folder = _write(
        tmp_path_factory,
        examples=case["examples"],
        files=case["files"],
        labels=case.get("labels"),
    )

    with pytest.raises(ExampleCatalogError) as error_info:
        load_example_catalog(folder)

    assert str(error_info.value).startswith(case["prefix"])
