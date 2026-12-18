"""Example-flow catalogs for the tests of the read-only example catalog and of "Save as flow".

An example is an export file of one flow, as EpicStaff writes it at export version 7:
`main_entity`, `version` and one list of entries per entity type, the flow's nodes nested
in its `Flow` entry. The builders below write those entries field for field, so a catalog
made of them is validated, converted and imported for real. Every id in a file is the
file's own and means nothing in the test database unless a test makes it so.

A catalog is a folder: `catalog.json` plus one file per example. `publish_examples` writes
a fresh folder per call and points the `EXAMPLE_FLOWS_DIR` setting at it; the app caches
one catalog per folder, so every call is read anew.
"""

import itertools
import json
import uuid
from pathlib import Path

import pytest
from ai_models.models import (
    DefaultModels,
    EmbeddingConfig,
    EmbeddingModel,
    LLMConfig,
    LLMModel,
    Provider,
)

from tables.models.knowledge_models import NaiveRag, SourceCollection
from tables.services.secrets import secret_service
from tests.import_export_tests.knowledge_builders import make_graph_rag, make_naive_rag
from tests.knowledge_index import index_graph_rag, index_naive_rag

# The export version the files are written at. Fixed on purpose: when the export format
# moves on, these files stay version 7 files and are converted like any older export.
EXPORT_FILE_VERSION = 7

# The file ids of the entries the default example files carry for their author's own model
# config and flow label: a real export bundles both, and the catalog strips them.
AUTHOR_LLM_CONFIG_ID = 3
AUTHOR_LLM_MODEL_ID = 7
AUTHOR_LABEL_ID = 5

_file_ids = itertools.count(1000)
_node_numbers = itertools.count(1)


# --- catalog folder ---


def catalog_example(slug: str, *, label_ids=(), order: int = 0, file: str | None = None) -> dict:
    return {"slug": slug, "file": file or f"{slug}.json", "label_ids": list(label_ids), "order": order}


def catalog_label(label_id: int, name: str, color: str = "purple") -> dict:
    return {"id": label_id, "name": name, "color": color}


def write_example_folder(folder: Path, *, examples: list[dict], files: dict, labels=()) -> Path:
    """Write `catalog.json` listing `labels` and `examples`, and each of `files` by its name."""
    folder.mkdir(parents=True, exist_ok=True)
    catalog = {"labels": list(labels), "examples": list(examples)}
    (folder / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
    for file_name, export_data in files.items():
        (folder / file_name).write_text(json.dumps(export_data), encoding="utf-8")
    return folder


@pytest.fixture
def publish_examples(settings, tmp_path_factory):
    """Factory → write a catalog folder and make it the one the app reads.

    `examples` pairs each `catalog_example` entry with its export file. Not the shared
    `tmp_path` of tests/conftest.py: every call needs a folder of its own.
    """

    def _publish(examples: list[tuple[dict, dict]], *, labels=()) -> Path:
        folder = write_example_folder(
            tmp_path_factory.mktemp("example_flows"),
            examples=[entry for entry, _ in examples],
            files={entry["file"]: export_data for entry, export_data in examples},
            labels=labels,
        )
        settings.EXAMPLE_FLOWS_DIR = folder
        return folder

    return _publish


# --- export file entries ---


def next_file_id() -> int:
    return next(_file_ids)


def export_file(flow_entry: dict, **entries: list[dict]) -> dict:
    """An export file of one flow; `entries` holds the other entity types, by their key."""
    return {"main_entity": "Flow", "version": EXPORT_FILE_VERSION, "Flow": [flow_entry], **entries}


def flow(name: str, nodes: list[dict], *, description: str = "", edges=(), label_ids=()) -> dict:
    return {
        "id": next_file_id(),
        "uuid": str(uuid.uuid4()),
        "name": name,
        "description": description,
        "metadata": {"nodes": [], "edges": []},
        "time_to_live": 3600,
        "enable_persistent_variables": False,
        "epicchat_enabled": False,
        "org": 1,
        "nodes": list(nodes),
        "edge_list": list(edges),
        "labels": list(label_ids),
    }


def chain(*nodes: dict) -> list[dict]:
    """The edges that connect `nodes` one after the other."""
    return [
        {"id": next_file_id(), "start_node_id": start["id"], "end_node_id": end["id"], "metadata": {}}
        for start, end in itertools.pairwise(nodes)
    ]


def _node(node_type: str, **fields) -> dict:
    return {
        "node_type": node_type,
        "id": next_file_id(),
        "uuid": str(uuid.uuid4()),
        "metadata": {"position": {"x": 0, "y": 0}},
        **fields,
    }


def _flow_node(node_type: str, name: str, node_number: int | None, **fields) -> dict:
    """A node with the fields every crew-run node has: name, number, input and output."""
    return _node(
        node_type,
        node_name=name,
        node_number=node_number if node_number is not None else next(_node_numbers),
        input_map={},
        output_variable_path=None,
        **fields,
    )


def python_code(code: str = "def main():\n    return 1\n", *, venv: int | None = None) -> dict:
    return {"code": code, "entrypoint": "main", "venv": venv, "global_kwargs": {}}


def start_node() -> dict:
    return _node("StartNode", variables={"text": ""})


def end_node() -> dict:
    return _node("EndNode", output_map={"context": "variables"})


def graph_note(content: str) -> dict:
    return _node("GraphNote", content=content)


def agent_node(
    agent_id: int | None,
    name: str = "Agent",
    *,
    node_number: int | None = None,
    surface_ids=(),
    inline_surface: dict | None = None,
    instructions: str = "Do the task.",
) -> dict:
    return _flow_node(
        "AgentNode",
        name,
        node_number,
        agent_definition=agent_id,
        surface_list=list(surface_ids),
        inline_surface=inline_surface,
        tasks=[
            {
                "id": next_file_id(),
                "name": "Task 1",
                "order": 0,
                "instructions": instructions,
                "output_schema": {},
                "context_tasks": [],
            }
        ],
    )


def task_node(
    agent_id: int | None,
    name: str = "Task",
    *,
    node_number: int | None = None,
    surface_ids=(),
    inline_surface: dict | None = None,
) -> dict:
    return _flow_node(
        "TaskNode",
        name,
        node_number,
        agent_definition=agent_id,
        instructions="Review the result.",
        output_schema={},
        remember_output=False,
        surface_list=list(surface_ids),
        inline_surface=inline_surface,
    )


def inline_surface(*, tool_ids=(), knowledge=()) -> dict:
    return {
        "instructions": "",
        "tools": {"PythonCodeTool": [tool_connection(tool_id) for tool_id in tool_ids], "MCPTool": []},
        "knowledge": list(knowledge),
    }


def tool_connection(tool_id: int, *, settings: dict | None = None) -> dict:
    return {
        "python_tool_id": tool_id,
        "mode": "allow",
        "name": "",
        "description": "",
        "settings": settings or {},
    }


def knowledge_link(collection_id: int = 41, collection_name: str = "Author docs") -> dict:
    """One collection a surface searches, as a surface's `knowledge` list carries it."""
    return {
        "collection": collection_id,
        "collection_name": collection_name,
        "naive_search_config": None,
        "graph_basic_search_config": None,
        "graph_local_search_config": None,
        "graph_global_search_config": None,
        "graph_drift_search_config": None,
    }


def cdt_prompt(prompt_key: str, *, llm_config: int | None = None, kind: str = "llm") -> dict:
    return {
        "id": next_file_id(),
        "prompt_key": prompt_key,
        "prompt_text": "Rate the message.",
        "llm_config": llm_config,
        "kind": kind,
        "system_one_config": None,
        "questions": {},
        "input_map": {},
        "output_schema": {},
        "result_variable": prompt_key,
        "variable_mappings": {},
    }


def cdt_node(
    name: str = "Classifier",
    *,
    node_number: int | None = None,
    prompts=(),
    default_llm_config: int | None = None,
    fallback_llm_config: int | None = None,
    use_default_llm_config: bool = False,
    pre_python_code: dict | None = None,
    post_python_code: dict | None = None,
) -> dict:
    return _node(
        "ClassificationDecisionTableNode",
        node_name=name,
        node_number=node_number if node_number is not None else next(_node_numbers),
        pre_python_code=pre_python_code,
        pre_input_map={},
        pre_output_variable_path=None,
        post_python_code=post_python_code,
        post_input_map={},
        post_output_variable_path=None,
        default_llm_config=default_llm_config,
        fallback_llm_config=fallback_llm_config,
        use_default_llm_config=use_default_llm_config,
        default_next_node_id=None,
        next_error_node_id=None,
        condition_groups=[],
        sections=[],
        prompt_configs=list(prompts),
    )


def knowledge_node(
    name: str = "Knowledge",
    *,
    node_number: int | None = None,
    rag_type: str | None = "naive",
    rag_id: int | None = 9,
    collection_id: int | None = 41,
    collection_name: str | None = "Author docs",
) -> dict:
    return _flow_node(
        "KnowledgeNode",
        name,
        node_number,
        source_collection=collection_id,
        source_collection_name=collection_name,
        rag_type=rag_type,
        rag_id=rag_id,
        query="What does the text say?",
        search_method="basic" if rag_type == "graph" else None,
        continue_on_search_error=False,
        naive_search_config=None,
        graph_basic_search_config=None,
        graph_local_search_config=None,
        graph_global_search_config=None,
        graph_drift_search_config=None,
    )


def python_node(name: str = "Count words", *, venv: int | None = None) -> dict:
    return _flow_node(
        "PythonNode",
        name,
        None,
        python_code=python_code("def main(text=''):\n    return len(text.split())\n", venv=venv),
        test_input={},
    )


def webhook_trigger_node(trigger_id: int | None, name: str = "Incoming webhook", *, venv=None) -> dict:
    return _node(
        "WebhookTriggerNode",
        node_name=name,
        node_number=next(_node_numbers),
        webhook_trigger=trigger_id,
        python_code=python_code("def main(**payload):\n    return payload\n", venv=venv),
        test_payload={},
    )


def agent_definition(
    agent_id: int,
    name: str,
    *,
    description: str = "",
    instructions=(("Role.md", "You help with the task."),),
    llm_config: int | None = AUTHOR_LLM_CONFIG_ID,
    fallback_llm_config: int | None = None,
    use_default_llm_config: bool = False,
    owned_surface_ids=(),
    shared_surface_ids=(),
) -> dict:
    return {
        "id": agent_id,
        "name": name,
        "description": description,
        "instruction_list": [{"name": title, "content": content} for title, content in instructions],
        "metadata": {},
        "llm_config": llm_config,
        "fallback_llm_config": fallback_llm_config,
        "use_default_llm_config": use_default_llm_config,
        "max_iter": 15,
        "max_rpm": 30,
        "max_execution_time": 600,
        "max_retry_limit": 3,
        "default_temperature": None,
        "max_tool_calls": 15,
        "tool_timeout": 300,
        "max_consecutive_failures": 3,
        "schema_max_retries": 2,
        "owned_surfaces": list(owned_surface_ids),
        "default_surfaces": [
            {"surface_id": surface_id, "place": "all"} for surface_id in shared_surface_ids
        ],
    }


def surface(surface_id: int, name: str, *, tool_ids=(), knowledge=()) -> dict:
    return {
        "id": surface_id,
        "name": name,
        "instructions": "",
        "tools": {"PythonCodeTool": [tool_connection(tool_id) for tool_id in tool_ids], "MCPTool": []},
        "knowledge": list(knowledge),
    }


def python_tool(tool_id: int, name: str, *, configs=()) -> dict:
    return {
        "id": tool_id,
        "name": name,
        "description": f"The {name} tool.",
        "variables": [],
        "python_code": python_code(),
        "built_in": False,
        "use_storage": False,
        "python_code_tool_config": list(configs),
        "labels": [],
        "org": 1,
    }


def venv(venv_id: int, name: str, libs: list[dict]) -> dict:
    return {"id": venv_id, "name": name, "libs": libs}


def webhook_trigger(trigger_id: int, path: str) -> dict:
    return {
        "id": trigger_id,
        "path": path,
        "source_mode": "any",
        "allowed_source_cidrs": [],
        "is_enabled": True,
    }


def author_model_entries() -> dict:
    """The author's own model config, its model and a flow label, as an export bundles them."""
    return {
        "LLMConfig": [
            {
                "id": AUTHOR_LLM_CONFIG_ID,
                "custom_name": "Author GPT",
                "model": AUTHOR_LLM_MODEL_ID,
                "parameters": {"temperature": 0.2},
                "connection": {},
                "context_window": 16000,
                "extra_headers": {},
                "timeout": 120.0,
                "input_cost_per_token": None,
                "output_cost_per_token": None,
                "cache_read_cost_per_token": None,
                "cache_write_cost_per_token": None,
                "is_visible": True,
                "org": 1,
                "tags": [],
            }
        ],
        "LLMModel": [
            {
                "id": AUTHOR_LLM_MODEL_ID,
                "tags": [],
                "name": "gpt-4o-mini",
                "predefined": True,
                "description": None,
                "is_visible": True,
                "is_custom": False,
                "org": None,
                "provider_name": "openai",
            }
        ],
        "Label": [
            {"id": AUTHOR_LABEL_ID, "name": "Demos", "parent": None, "metadata": {}, "scope": "flow"}
        ],
    }


# --- example files ---


def one_agent_example(name: str = "Summarize a text", *, description: str = "", agent_id: int = 11) -> dict:
    """Start → one agent node → End, with a Graph Note: one agent slot, nothing else to choose."""
    start, agent, end = start_node(), agent_node(agent_id, "Summarize"), end_node()
    return export_file(
        flow(
            name,
            [start, agent, end, graph_note("The agent summarizes the text it gets.")],
            description=description,
            edges=chain(start, agent, end),
            label_ids=[AUTHOR_LABEL_ID],
        ),
        AgentDefinition=[agent_definition(agent_id, "Summarizer")],
        **author_model_entries(),
    )


def webhook_example(name: str = "Triage inbox", *, path: str = "triage-inbox", description: str = "") -> dict:
    """A webhook trigger node and its trigger: no slot to choose, but it has a trigger node."""
    start, trigger_node, end = start_node(), webhook_trigger_node(51), end_node()
    return export_file(
        flow(name, [start, trigger_node, end], description=description, edges=chain(start, end)),
        WebhookTrigger=[webhook_trigger(51, path)],
    )


def knowledge_example(name: str = "Answer from the handbook", *, rag_type: str = "graph") -> dict:
    """Start → one knowledge node → End: one knowledge slot of `rag_type`, no LLM slot."""
    start, knowledge, end = start_node(), knowledge_node("Handbook lookup", rag_type=rag_type), end_node()
    return export_file(flow(name, [start, knowledge, end], edges=chain(start, knowledge, end)))


def node_of(export_data: dict, node_type: str) -> dict:
    """The one node of `node_type` in the file's flow."""
    [node] = [node for node in export_data["Flow"][0]["nodes"] if node["node_type"] == node_type]
    return node


# --- organization rows ---


def make_llm_config(org, provider_name: str, *, name: str, with_key: bool = False, visible: bool = True):
    """An AI model config of `org` on a model of `provider_name`, with a provider key or none."""
    provider, _ = Provider.objects.get_or_create(name=provider_name)
    model, _ = LLMModel.objects.get_or_create(
        name=f"{provider_name}-test-model", llm_provider=provider, org=None
    )
    api_key_secret = (
        secret_service.create(text="sk-test", org=org, name=f"{name} key") if with_key else None
    )
    return LLMConfig.objects.create(
        custom_name=name, model=model, org=org, api_key_secret=api_key_secret, is_visible=visible
    )


def set_default_models(org, *, agent=None, cdt=None) -> None:
    """Set the organization's agent and Classification Decision Table defaults; None unsets one."""
    defaults = DefaultModels.load_for_org(org.id)
    defaults.agent_llm_config = agent
    defaults.cdt_llm_config = cdt
    defaults.save()


def make_embedder(org, name: str) -> EmbeddingConfig:
    provider, _ = Provider.objects.get_or_create(name="openai")
    model, _ = EmbeddingModel.objects.get_or_create(
        name="text-embedding-3-small", embedding_provider=provider, org=None
    )
    return EmbeddingConfig.objects.create(custom_name=name, model=model, org=org)


def make_collection(org, name: str) -> SourceCollection:
    return SourceCollection.objects.create(collection_name=name, org=org)


def make_index(collection: SourceCollection, rag_type: str, status: str, *, embedder=None) -> int:
    """Give `collection` an index of `rag_type` in `status`, and return its RAG id.

    The index is stored whatever its status, as an index that was built once and has
    since gone out of date still is: only the status tells a usable index apart.
    """
    if rag_type == "graph":
        graph_rag = make_graph_rag(collection, status=status, embedder=embedder)
        index_graph_rag(graph_rag)
        return graph_rag.graph_rag_id
    naive_rag = make_naive_rag(collection, embedder=embedder)
    index_naive_rag(naive_rag)
    NaiveRag.objects.filter(pk=naive_rag.pk).update(rag_status=status)
    return naive_rag.naive_rag_id
