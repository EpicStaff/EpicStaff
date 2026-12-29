"""The read-only example-flow API: the catalog, its labels, one example and its save options.

Examples are export files in a folder the test writes (`publish_examples`); nothing
about an example is stored in the database. The AI models, defaults and collections
`save-options` offers are the active organization's own rows.
"""

import pytest
from rbac.models.enums import Permission, ResourceType

from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.example_flow_fixtures import (
    AUTHOR_LABEL_ID,
    agent_definition,
    agent_node,
    author_model_entries,
    catalog_example,
    catalog_label,
    cdt_node,
    cdt_prompt,
    chain,
    end_node,
    export_file,
    flow,
    inline_surface,
    knowledge_example,
    knowledge_node,
    make_collection,
    make_embedder,
    make_index,
    make_llm_config,
    node_of,
    one_agent_example,
    publish_examples,  # noqa: F401
    python_code,
    python_node,
    python_tool,
    set_default_models,
    start_node,
    surface,
    task_node,
    venv,
    webhook_example,
    webhook_trigger,
    webhook_trigger_node,
)
from tests.import_export_tests.knowledge_builders import bin_row
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

LIST_URL = "/api/example-flows/"
LABELS_URL = "/api/example-flow-labels/"
SLUG = "support-triage"
KNOWLEDGE_SLUG = "answer-from-the-handbook"


def detail_url(slug: str) -> str:
    return f"/api/example-flows/{slug}/"


def save_options_url(slug: str) -> str:
    return f"/api/example-flows/{slug}/save-options/"


@pytest.mark.django_db
def test_list_and_labels_return_the_catalog_in_catalog_order(
    publish_examples, org_client_as, viewer_only, acme
):
    publish_examples(
        [
            (
                catalog_example("triage-inbox", label_ids=[3], order=2),
                webhook_example("Triage inbox", description="Routes incoming requests."),
            ),
            (
                catalog_example("summarize-a-text", label_ids=[7, 3], order=1),
                one_agent_example("Summarize a text", description="Summarizes any text."),
            ),
        ],
        labels=[catalog_label(7, "Getting started", "purple"), catalog_label(3, "Support", "blue")],
    )
    client = org_client_as(viewer_only, acme)

    examples_response = client.get(LIST_URL)
    labels_response = client.get(LABELS_URL)

    assert examples_response.status_code == 200
    assert examples_response.json() == [
        {
            "slug": "summarize-a-text",
            "name": "Summarize a text",
            "description": "Summarizes any text.",
            "label_ids": [7, 3],
            "order": 1,
            "has_trigger_nodes": False,
        },
        {
            "slug": "triage-inbox",
            "name": "Triage inbox",
            "description": "Routes incoming requests.",
            "label_ids": [3],
            "order": 2,
            "has_trigger_nodes": True,
        },
    ]
    assert labels_response.status_code == 200
    assert labels_response.json() == [
        {"id": 7, "name": "Getting started", "color": "purple", "order": 0},
        {"id": 3, "name": "Support", "color": "blue", "order": 1},
    ]


def _requirements_example() -> dict:
    """Two agents (one with a tool on its owned surface, one on a shared surface; the
    first on an agent node and a task node), a Classification Decision Table with a blank
    name and two prompts, a Graph RAG knowledge node and a webhook trigger node."""
    start, end = start_node(), end_node()
    research = agent_node(11, "Research")
    review = task_node(12, "Review")
    double_check = task_node(11, "Double-check")
    route = cdt_node("", node_number=4, prompts=[cdt_prompt("urgency"), cdt_prompt("topic")])
    lookup = knowledge_node("Policy lookup", rag_type="graph")
    inbox = webhook_trigger_node(51)
    return export_file(
        flow(
            "Support triage",
            [start, research, review, double_check, route, lookup, inbox, end],
            edges=chain(start, research, review, double_check, route, lookup, end),
        ),
        AgentDefinition=[
            agent_definition(
                11,
                "Researcher",
                description="Finds the facts.",
                instructions=[("Role.md", "Find the facts.")],
                owned_surface_ids=[31],
            ),
            agent_definition(
                12,
                "Writer",
                description="Writes the answer.",
                instructions=[("Role.md", "Write the answer."), ("Tone.md", "Be brief.")],
                shared_surface_ids=[32],
            ),
        ],
        Surface=[
            surface(31, "Researcher tools", tool_ids=[21]),
            surface(32, "Shared writing tools", tool_ids=[22]),
        ],
        PythonCodeTool=[python_tool(21, "word_count"), python_tool(22, "fetch_page")],
        WebhookTrigger=[webhook_trigger(51, "support-inbox")],
        **author_model_entries(),
    )


@pytest.mark.django_db
def test_an_example_lists_its_slots_and_its_agents(publish_examples, org_client_as, viewer_only, acme):
    example = _requirements_example()
    cdt_uuid = node_of(example, "ClassificationDecisionTableNode")["uuid"]
    knowledge_uuid = node_of(example, "KnowledgeNode")["uuid"]
    uuid_by_name = {node["node_name"]: node["uuid"] for node in example["Flow"][0]["nodes"] if node.get("node_name")}
    publish_examples([(catalog_example(SLUG), example)])

    response = org_client_as(viewer_only, acme).get(detail_url(SLUG))

    assert response.status_code == 200
    body = response.json()
    assert body["requirements"] == {
        "llm_slots": [
            {"key": "agent:11", "kind": "agent", "label": "Researcher"},
            {"key": "agent:12", "kind": "agent", "label": "Writer"},
            {
                "key": f"cdt:{cdt_uuid}",
                "kind": "cdt",
                "label": "Classification Decision Table #4",
            },
        ],
        "knowledge_slots": [
            {"key": f"knowledge:{knowledge_uuid}", "label": "Policy lookup", "rag_type": "graph"}
        ],
        "has_trigger_nodes": True,
    }
    assert body["agents"] == [
        {
            "key": "agent:11",
            "name": "Researcher",
            "description": "Finds the facts.",
            "instructions": [{"name": "Role.md", "content": "Find the facts."}],
            "tool_names": ["word_count"],
            # The canvas form nulls each node's agent, so the page names a node's agent from these.
            "node_uuids": [uuid_by_name["Research"], uuid_by_name["Double-check"]],
        },
        {
            "key": "agent:12",
            "name": "Writer",
            "description": "Writes the answer.",
            "instructions": [
                {"name": "Role.md", "content": "Write the answer."},
                {"name": "Tone.md", "content": "Be brief."},
            ],
            "tool_names": ["fetch_page"],
            "node_uuids": [uuid_by_name["Review"]],
        },
    ]


def _every_reference_example() -> dict:
    """A flow whose nodes hold every kind of reference to another entry of the file."""
    start, end = start_node(), end_node()
    research = agent_node(
        11, "Research", surface_ids=[32], inline_surface=inline_surface(tool_ids=[21])
    )
    review = task_node(12, "Review", surface_ids=[32], inline_surface=inline_surface(tool_ids=[21]))
    route = cdt_node(
        "Route",
        prompts=[cdt_prompt("urgency", llm_config=3), cdt_prompt("topic", llm_config=4)],
        default_llm_config=3,
        fallback_llm_config=4,
        pre_python_code=python_code(venv=61),
        post_python_code=python_code(venv=61),
    )
    route_on_default = cdt_node(
        "Route on default", use_default_llm_config=True, prompts=[cdt_prompt("tone")]
    )
    # What an org-scoped export adds to a node on "Use Default": its org's default config.
    route_on_default["source_default_llm_config"] = 3
    lookup = knowledge_node("Policy lookup", rag_type="naive", rag_id=9, collection_id=41)
    count = python_node("Count words", venv=61)
    inbox = webhook_trigger_node(51, "Incoming webhook", venv=61)
    return export_file(
        flow(
            "Every reference",
            [start, research, review, route, route_on_default, lookup, count, inbox, end],
            edges=chain(start, research, review, route, lookup, count, end),
            label_ids=[AUTHOR_LABEL_ID],
        ),
        AgentDefinition=[agent_definition(11, "Researcher"), agent_definition(12, "Writer")],
        Surface=[surface(32, "Shared writing tools", tool_ids=[21])],
        PythonCodeTool=[python_tool(21, "word_count")],
        Venv=[venv(61, "text-tools", [{"name": "httpx", "specification": ">=0.28"}])],
        WebhookTrigger=[webhook_trigger(51, "support-inbox")],
        **author_model_entries(),
    )


@pytest.mark.django_db
def test_the_canvas_form_holds_no_reference_to_another_entry(
    publish_examples, org_client_as, viewer_only, acme
):
    publish_examples([(catalog_example(SLUG), _every_reference_example())])

    response = org_client_as(viewer_only, acme).get(detail_url(SLUG))

    assert response.status_code == 200
    canvas = response.json()["flow"]
    nodes_by_name = {node["node_name"]: node for node in canvas["nodes"] if node.get("node_name")}
    for name in ("Research", "Review"):
        node = nodes_by_name[name]
        assert node["agent_definition"] is None
        assert not node.get("surface_list")
        assert all(connections == [] for connections in node["inline_surface"]["tools"].values())
        assert node["inline_surface"]["knowledge"] == []
    route = nodes_by_name["Route"]
    assert (route["default_llm_config"], route["fallback_llm_config"]) == (None, None)
    assert [prompt["llm_config"] for prompt in route["prompt_configs"]] == [None, None]
    assert (route["pre_python_code"]["venv"], route["post_python_code"]["venv"]) == (None, None)
    assert nodes_by_name["Route on default"].get("source_default_llm_config") is None
    lookup = nodes_by_name["Policy lookup"]
    assert (
        lookup["source_collection"],
        lookup["source_collection_name"],
        lookup["rag_id"],
        lookup["rag_type"],
    ) == (None, None, None, "naive")
    assert nodes_by_name["Count words"]["python_code"]["venv"] is None
    inbox = nodes_by_name["Incoming webhook"]
    assert (inbox["webhook_trigger"], inbox["python_code"]["venv"]) == (None, None)
    assert not canvas.get("labels")
    assert "org" not in canvas


@pytest.mark.django_db
@pytest.mark.parametrize("url", [LIST_URL, LABELS_URL, detail_url(SLUG)], ids=["list", "labels", "retrieve"])
def test_a_role_without_flows_read_cannot_browse_the_catalog(
    url, publish_examples, custom_role_client, acme
):
    publish_examples([(catalog_example(SLUG), one_agent_example())])
    client = custom_role_client(acme, {ResourceType.AGENTS: Permission.READ}, "no-flows-read")

    assert client.get(url).status_code == 403


@pytest.mark.django_db
def test_an_unknown_example_is_not_found(publish_examples, org_client_as, viewer_only, acme):
    publish_examples([(catalog_example(SLUG), one_agent_example())])

    response = org_client_as(viewer_only, acme).get(detail_url("no-such-example"))

    assert response.status_code == 404


@pytest.mark.django_db
def test_save_options_offer_only_usable_ai_models(
    publish_examples, org_client_as, member_only, acme, beta
):
    publish_examples([(catalog_example(SLUG), one_agent_example())])
    keyless_vllm = make_llm_config(acme, "vllm", name="Zeta vLLM")
    keyed_openai = make_llm_config(acme, "openai", name="Yellow GPT", with_key=True)
    make_llm_config(acme, "openai", name="Unkeyed GPT")
    keyless_ollama = make_llm_config(acme, "ollama", name="Local llama")
    keyless_hosted_vllm = make_llm_config(acme, "hosted_vllm", name="Hosted vLLM")
    make_llm_config(acme, "openai", name="Hidden GPT", with_key=True, visible=False)
    make_llm_config(beta, "openai", name="Beta GPT", with_key=True)

    response = org_client_as(member_only, acme).get(save_options_url(SLUG))

    assert response.status_code == 200
    # Created in ascending id order, so this is the ascending order.
    assert response.json()["llm_config_ids"] == [
        keyless_vllm.id,
        keyed_openai.id,
        keyless_ollama.id,
        keyless_hosted_vllm.id,
    ]


@pytest.mark.django_db
@pytest.mark.parametrize(("role", "other_role"), [("agent", "cdt"), ("cdt", "agent")])
@pytest.mark.parametrize(
    ("default", "returned"),
    [("usable", "usable"), ("without-key", None), (None, None)],
    ids=["usable-default", "default-without-key", "no-default"],
)
def test_save_options_return_a_role_default_only_when_it_is_usable(
    role, other_role, default, returned, publish_examples, org_client_as, member_only, acme
):
    publish_examples([(catalog_example(SLUG), one_agent_example())])
    configs = {
        "usable": make_llm_config(acme, "openai", name="Usable GPT", with_key=True),
        "without-key": make_llm_config(acme, "openai", name="Unkeyed GPT"),
        None: None,
    }
    set_default_models(acme, **{role: configs[default]})

    response = org_client_as(member_only, acme).get(save_options_url(SLUG))

    assert response.status_code == 200
    expected_id = configs[returned].id if returned else None
    assert response.json()["default_llm_config_ids"] == {role: expected_id, other_role: None}


@pytest.mark.django_db
def test_save_options_offer_only_completed_indexes_of_the_slot_type(
    publish_examples, org_client_as, member_only, acme, beta
):
    example = knowledge_example(rag_type="graph")
    slot_key = f"knowledge:{node_of(example, 'KnowledgeNode')['uuid']}"
    publish_examples([(catalog_example(KNOWLEDGE_SLUG), example)])
    docs_embedder = make_embedder(acme, "Docs embedder")
    small_embedder = make_embedder(acme, "Small embedder")
    zeta = make_collection(acme, "Zeta handbook")
    zeta_graph = make_index(zeta, "graph", "completed", embedder=docs_embedder)
    make_index(zeta, "naive", "completed", embedder=docs_embedder)
    make_index(zeta, "graph", "outdated", embedder=docs_embedder)
    make_index(zeta, "graph", "processing", embedder=docs_embedder)
    make_index(zeta, "naive", "partial", embedder=docs_embedder)
    make_index(zeta, "naive", "outdated", embedder=docs_embedder)
    alpha = make_collection(acme, "Alpha policies")
    alpha_first_graph = make_index(alpha, "graph", "completed", embedder=small_embedder)
    alpha_second_graph = make_index(alpha, "graph", "completed", embedder=docs_embedder)
    binned = make_collection(acme, "Old archive")
    make_index(binned, "graph", "completed", embedder=docs_embedder)
    bin_row(binned)
    make_index(make_collection(beta, "Beta handbook"), "graph", "completed")

    response = org_client_as(member_only, acme).get(save_options_url(KNOWLEDGE_SLUG))

    assert response.status_code == 200
    assert response.json()["knowledge"] == {
        slot_key: [
            {
                "collection_id": alpha.collection_id,
                "collection_name": "Alpha policies",
                "rag_id": alpha_first_graph,
                "embedder_name": "Small embedder",
            },
            {
                "collection_id": alpha.collection_id,
                "collection_name": "Alpha policies",
                "rag_id": alpha_second_graph,
                "embedder_name": "Docs embedder",
            },
            {
                "collection_id": zeta.collection_id,
                "collection_name": "Zeta handbook",
                "rag_id": zeta_graph,
                "embedder_name": "Docs embedder",
            },
        ]
    }


VIEWER = "viewer"
NO_LLM_CONFIGS_READ = {
    ResourceType.FLOWS: Permission.CREATE | Permission.READ,
    ResourceType.KNOWLEDGE_SOURCES: Permission.READ,
}
NO_KNOWLEDGE_SOURCES_READ = {
    ResourceType.FLOWS: Permission.CREATE | Permission.READ,
    ResourceType.LLM_CONFIGS: Permission.READ,
}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("caller", "slug", "status_code"),
    [
        pytest.param(VIEWER, SLUG, 403, id="viewer"),
        pytest.param(NO_LLM_CONFIGS_READ, SLUG, 403, id="without-llm-configs-read"),
        pytest.param(
            NO_KNOWLEDGE_SOURCES_READ, KNOWLEDGE_SLUG, 403, id="without-knowledge-read-knowledge-slot"
        ),
        pytest.param(
            NO_KNOWLEDGE_SOURCES_READ, SLUG, 200, id="without-knowledge-read-no-knowledge-slot"
        ),
    ],
)
def test_save_options_need_the_permissions_its_choices_read(
    caller,
    slug,
    status_code,
    publish_examples,
    org_client_as,
    custom_role_client,
    viewer_only,
    acme,
):
    publish_examples(
        [
            (catalog_example(SLUG), one_agent_example()),
            (catalog_example(KNOWLEDGE_SLUG), knowledge_example()),
        ]
    )
    if caller == VIEWER:
        client = org_client_as(viewer_only, acme)
    else:
        client = custom_role_client(acme, caller, "save-options-caller")

    assert client.get(save_options_url(slug)).status_code == status_code
