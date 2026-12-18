"""POST example-flows/{slug}/save-as-flow/: an example becomes an ordinary flow of the active org.

The copy's AI model slots take the shared choice or a per-slot override, "use-default"
meaning the organization's default of the slot's role; each knowledge node is bound to a
completed index the caller picks. Every id is resolved inside the active organization,
and nothing is written on any failure. The sandbox is the only thing replaced.
"""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from agents.models import AgentDefinition
from ai_models.models import LLMConfig, LLMModel
from django.conf import settings as django_settings
from proxies.sandbox.models import SandboxVenvBinding
from rbac.models.enums import Permission, ResourceType

from tables.models import Graph, WebhookTrigger
from tables.models.label_models import Label
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.example_flow_fixtures import (
    agent_definition,
    agent_node,
    author_model_entries,
    catalog_example,
    cdt_node,
    cdt_prompt,
    chain,
    end_node,
    export_file,
    flow,
    knowledge_example,
    knowledge_node,
    make_collection,
    make_embedder,
    make_index,
    make_llm_config,
    node_of,
    one_agent_example,
    publish_examples,  # noqa: F401
    python_node,
    set_default_models,
    start_node,
    task_node,
    venv,
    webhook_example,
    webhook_trigger,
    webhook_trigger_node,
)
from tests.error_envelope import details_by_attr
from tests.import_export_tests.knowledge_builders import bin_row
from tests.import_export_tests.venv_fakes import SANDBOX_CLIENT, FakeSandbox, upstream_venv
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

SLUG = "support-triage"
USE_DEFAULT = "use-default"


def save_url(slug: str) -> str:
    return f"/api/example-flows/{slug}/save-as-flow/"


@pytest.fixture
def member_client(org_client_as, member_only, acme):
    """An Editor (the built-in Member role) acting in Acme."""
    return org_client_as(member_only, acme)


@pytest.fixture
def sandbox():
    fake = FakeSandbox()
    with patch(SANDBOX_CLIENT, fake):
        yield fake


def _saved_flow(response) -> Graph:
    return Graph.objects.get(pk=response.json()["flow_id"])


@pytest.mark.django_db
def test_saving_on_use_default_creates_a_flow_that_follows_the_org_default(
    publish_examples, member_client, acme
):
    set_default_models(acme, agent=make_llm_config(acme, "openai", name="Org GPT", with_key=True))
    # The file bundles its author's model config, model and flow label.
    publish_examples([(catalog_example(SLUG), one_agent_example("Summarize a text"))])
    label = Label.objects.create(name="Demos", org=acme, scope=Label.Scope.FLOW)
    rows_before = (LLMConfig.objects.count(), LLMModel.objects.count(), Label.objects.count())

    response = member_client.post(
        save_url(SLUG),
        {"name": "My summarizer", "label_ids": [label.id], "llm_config": USE_DEFAULT},
        format="json",
    )

    assert response.status_code == 201
    body = response.json()
    assert body.keys() == {"flow_id", "name", "needs_environment_build"}
    assert (body["name"], body["needs_environment_build"]) == ("My summarizer", False)
    graph = _saved_flow(response)
    assert (graph.org_id, graph.name) == (acme.id, "My summarizer")
    assert list(graph.labels.all()) == [label]
    agent = graph.agent_node_list.get().agent_definition
    assert (agent.org_id, agent.use_default_llm_config) == (acme.id, True)
    assert (agent.llm_config_id, agent.fallback_llm_config_id) == (None, None)
    assert (LLMConfig.objects.count(), LLMModel.objects.count(), Label.objects.count()) == rows_before


def _two_agents_and_cdt_example(*, shared_choice_id: int, override_id: int) -> dict:
    """Two agents and a Classification Decision Table with two prompts.

    The file's fallbacks and prompt configs carry the ids of the configs the test picks,
    as an export from an instance with the same ids would: only the save clears them.
    """
    start, end = start_node(), end_node()
    research = agent_node(11, "Research")
    review = task_node(12, "Review")
    route = cdt_node(
        "Route",
        prompts=[
            cdt_prompt("urgency", llm_config=shared_choice_id),
            cdt_prompt("topic", llm_config=override_id),
        ],
        fallback_llm_config=shared_choice_id,
    )
    return export_file(
        flow("Research and route", [start, research, review, route, end], edges=chain(start, research, review, route, end)),
        AgentDefinition=[
            agent_definition(11, "Researcher", fallback_llm_config=override_id),
            agent_definition(12, "Writer", fallback_llm_config=shared_choice_id),
        ],
        **author_model_entries(),
    )


@pytest.mark.django_db
def test_saving_with_chosen_models_applies_the_shared_choice_and_the_overrides(
    publish_examples, member_client, acme
):
    shared_choice = make_llm_config(acme, "openai", name="Shared GPT", with_key=True)
    override = make_llm_config(acme, "openai", name="Override GPT", with_key=True)
    set_default_models(acme, agent=make_llm_config(acme, "openai", name="Org GPT", with_key=True))
    example = _two_agents_and_cdt_example(shared_choice_id=shared_choice.id, override_id=override.id)
    cdt_slot = f"cdt:{node_of(example, 'ClassificationDecisionTableNode')['uuid']}"
    publish_examples([(catalog_example(SLUG), example)])

    response = member_client.post(
        save_url(SLUG),
        {
            "name": "Research and route",
            "llm_config": shared_choice.id,
            "llm_overrides": {"agent:12": USE_DEFAULT, cdt_slot: override.id},
        },
        format="json",
    )

    assert response.status_code == 201
    researcher = AgentDefinition.objects.get(org=acme, name="Researcher")
    assert (
        researcher.llm_config_id,
        researcher.use_default_llm_config,
        researcher.fallback_llm_config_id,
    ) == (shared_choice.id, False, None)
    writer = AgentDefinition.objects.get(org=acme, name="Writer")
    assert (writer.llm_config_id, writer.use_default_llm_config, writer.fallback_llm_config_id) == (
        None,
        True,
        None,
    )
    route = _saved_flow(response).classification_decision_table_node_list.get()
    assert (route.default_llm_config_id, route.use_default_llm_config, route.fallback_llm_config_id) == (
        override.id,
        False,
        None,
    )
    assert [prompt.llm_config_id for prompt in route.prompt_configs.all()] == [None, None]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "shared_choice",
    [
        pytest.param(lambda acme, beta: {}, id="left-out"),
        # The dialog still sends the shared picker's model; it may have lost its key or
        # gone meanwhile, and no slot runs on it.
        pytest.param(
            lambda acme, beta: {"llm_config": make_llm_config(acme, "openai", name="Keyless GPT").id},
            id="unusable-keyless",
        ),
        pytest.param(
            lambda acme, beta: {"llm_config": make_llm_config(beta, "openai", name="Beta GPT", with_key=True).id},
            id="unusable-other-org",
        ),
    ],
)
def test_saving_with_an_override_for_every_slot_needs_no_shared_choice(
    shared_choice, publish_examples, member_client, acme, beta
):
    first = make_llm_config(acme, "openai", name="First GPT", with_key=True)
    second = make_llm_config(acme, "openai", name="Second GPT", with_key=True)
    set_default_models(acme, agent=make_llm_config(acme, "openai", name="Org GPT", with_key=True))
    example = _two_agents_and_cdt_example(shared_choice_id=first.id, override_id=second.id)
    cdt_slot = f"cdt:{node_of(example, 'ClassificationDecisionTableNode')['uuid']}"
    publish_examples([(catalog_example(SLUG), example)])

    response = member_client.post(
        save_url(SLUG),
        {
            "name": "Research and route",
            **shared_choice(acme, beta),
            "llm_overrides": {"agent:11": first.id, "agent:12": USE_DEFAULT, cdt_slot: second.id},
        },
        format="json",
    )

    assert response.status_code == 201, response.json()
    researcher = AgentDefinition.objects.get(org=acme, name="Researcher")
    assert (researcher.llm_config_id, researcher.use_default_llm_config) == (first.id, False)
    writer = AgentDefinition.objects.get(org=acme, name="Writer")
    assert (writer.llm_config_id, writer.use_default_llm_config) == (None, True)
    route = _saved_flow(response).classification_decision_table_node_list.get()
    assert (route.default_llm_config_id, route.use_default_llm_config) == (second.id, False)


@pytest.mark.django_db
def test_leaving_out_the_shared_choice_while_a_slot_has_no_override_is_refused(
    publish_examples, member_client, acme
):
    usable = make_llm_config(acme, "openai", name="Usable GPT", with_key=True)
    # Both agents are overridden; the Classification Decision Table is not.
    publish_examples(
        [(catalog_example(SLUG), _two_agents_and_cdt_example(shared_choice_id=usable.id, override_id=usable.id))]
    )
    rows_before = _written_rows()

    response = member_client.post(
        save_url(SLUG),
        {"name": "Research and route", "llm_overrides": {"agent:11": usable.id, "agent:12": usable.id}},
        format="json",
    )

    assert response.status_code == 400
    assert "llm_config" in details_by_attr(response.json())
    assert _written_rows() == rows_before


@pytest.mark.django_db
def test_saving_binds_the_knowledge_node_to_the_chosen_index(publish_examples, member_client, acme):
    example = knowledge_example(rag_type="graph")
    knowledge_slot = f"knowledge:{node_of(example, 'KnowledgeNode')['uuid']}"
    publish_examples([(catalog_example(SLUG), example)])
    embedder = make_embedder(acme, "Docs embedder")
    make_index(make_collection(acme, "Drafts"), "graph", "completed", embedder=embedder)
    handbook = make_collection(acme, "Handbook")
    handbook_index = make_index(handbook, "graph", "completed", embedder=embedder)

    response = member_client.post(
        save_url(SLUG),
        {
            "name": "Answer from the handbook",
            "knowledge": {knowledge_slot: {"collection_id": handbook.collection_id, "rag_id": handbook_index}},
        },
        format="json",
    )

    assert response.status_code == 201
    node = _saved_flow(response).knowledge_node_list.get()
    assert (node.source_collection_id, node.rag_type, node.rag_id) == (
        handbook.collection_id,
        "graph",
        handbook_index,
    )


@pytest.mark.django_db
def test_saving_never_attaches_the_flow_to_an_existing_webhook_trigger(
    publish_examples, member_client, acme
):
    existing = WebhookTrigger.objects.create(path="triage-inbox", org=acme)
    publish_examples([(catalog_example(SLUG), webhook_example(path="triage-inbox"))])

    response = member_client.post(save_url(SLUG), {"name": "Triage inbox"}, format="json")

    assert response.status_code == 201
    trigger = _saved_flow(response).webhook_trigger_node_list.get().webhook_trigger
    assert trigger.id != existing.id
    assert (trigger.org_id, trigger.path) == (acme.id, "triage-inbox-2")
    public_id = existing.public_id
    existing.refresh_from_db()
    assert (existing.org_id, existing.path, existing.public_id) == (acme.id, "triage-inbox", public_id)
    assert not existing.webhook_trigger_nodes.exists()


@pytest.mark.django_db
def test_saving_an_example_again_creates_another_flow(publish_examples, member_client, acme):
    set_default_models(acme, agent=make_llm_config(acme, "openai", name="Org GPT", with_key=True))
    publish_examples([(catalog_example(SLUG), one_agent_example("Summarize a text"))])
    body = {"name": "Summarize a text", "llm_config": USE_DEFAULT}

    first = member_client.post(save_url(SLUG), body, format="json")
    second = member_client.post(save_url(SLUG), body, format="json")

    assert (first.status_code, second.status_code) == (201, 201)
    assert second.json()["name"] == "Summarize a text #2"
    assert sorted(Graph.objects.filter(org=acme).values_list("name", flat=True)) == [
        "Summarize a text",
        "Summarize a text #2",
    ]
    assert _saved_flow(second).name == "Summarize a text #2"


def _shipped_slugs() -> list[str]:
    """The slugs of the catalog the product ships, read straight from its `catalog.json`."""
    catalog = json.loads((Path(django_settings.EXAMPLE_FLOWS_DIR) / "catalog.json").read_text(encoding="utf-8"))
    return [example["slug"] for example in catalog["examples"]]


@pytest.mark.django_db
@pytest.mark.parametrize("slug", _shipped_slugs())
def test_every_shipped_example_saves_as_a_flow(slug, member_client, acme, sandbox):
    usable = make_llm_config(acme, "openai", name="Org GPT", with_key=True)
    set_default_models(acme, agent=usable, cdt=usable)
    detail = member_client.get(f"/api/example-flows/{slug}/")
    assert detail.status_code == 200
    knowledge = {}
    for slot in detail.json()["requirements"]["knowledge_slots"]:
        collection = make_collection(acme, f"Docs for {slot['label']}")
        index = make_index(collection, slot["rag_type"], "completed", embedder=make_embedder(acme, slot["key"]))
        knowledge[slot["key"]] = {"collection_id": collection.collection_id, "rag_id": index}

    response = member_client.post(
        save_url(slug),
        {"name": f"Saved {slug}", "llm_config": USE_DEFAULT, "knowledge": knowledge},
        format="json",
    )

    assert response.status_code == 201, response.json()
    graph = _saved_flow(response)
    assert (graph.org_id, graph.name) == (acme.id, f"Saved {slug}")


# --- check order, validation and refusals ---


def _full_example() -> dict:
    """An agent slot, a Graph RAG knowledge slot and a webhook trigger node."""
    start, end = start_node(), end_node()
    research = agent_node(11, "Research")
    lookup = knowledge_node("Handbook lookup", rag_type="graph")
    inbox = webhook_trigger_node(51)
    return export_file(
        flow("Support triage", [start, research, lookup, inbox, end], edges=chain(start, research, lookup, end)),
        AgentDefinition=[agent_definition(11, "Researcher")],
        WebhookTrigger=[webhook_trigger(51, "support-inbox")],
        **author_model_entries(),
    )


@pytest.fixture
def world(publish_examples, org_client_as, custom_role_client, member_only, viewer_only, acme, beta):
    """The full example, and in Acme and Beta every row a save request can name."""
    example = _full_example()
    publish_examples([(catalog_example(SLUG), example)])
    usable = make_llm_config(acme, "openai", name="Usable GPT", with_key=True)
    unkeyed = make_llm_config(acme, "openai", name="Unkeyed GPT")
    # The agent default exists but has no key, so "use-default" has nothing usable.
    set_default_models(acme, agent=unkeyed)
    embedder = make_embedder(acme, "Docs embedder")
    handbook = make_collection(acme, "Handbook")
    drafts = make_collection(acme, "Drafts")
    naive_only = make_collection(acme, "Naive only")
    archive = make_collection(acme, "Archive")
    beta_handbook = make_collection(beta, "Beta handbook")
    world = SimpleNamespace(
        knowledge_slot=f"knowledge:{node_of(example, 'KnowledgeNode')['uuid']}",
        member=org_client_as(member_only, acme),
        viewer=org_client_as(viewer_only, acme),
        custom_client=custom_role_client,
        acme=acme,
        usable=usable,
        unkeyed=unkeyed,
        beta_config=make_llm_config(beta, "openai", name="Beta GPT", with_key=True),
        handbook=(handbook.collection_id, make_index(handbook, "graph", "completed", embedder=embedder)),
        outdated=(drafts.collection_id, make_index(drafts, "graph", "outdated", embedder=embedder)),
        other_type=(naive_only.collection_id, make_index(naive_only, "naive", "completed", embedder=embedder)),
        binned=(archive.collection_id, make_index(archive, "graph", "completed", embedder=embedder)),
        beta_index=(beta_handbook.collection_id, make_index(beta_handbook, "graph", "completed")),
        beta_label=Label.objects.create(name="Beta demos", org=beta, scope=Label.Scope.FLOW),
    )
    bin_row(archive)
    return world


def _knowledge(world, index) -> dict:
    collection_id, rag_id = index
    return {world.knowledge_slot: {"collection_id": collection_id, "rag_id": rag_id}}


def _body(world, **changes) -> dict:
    """A body every check accepts for an Editor, with `changes` applied (None drops a field)."""
    body = {
        "name": "Saved triage",
        "label_ids": [],
        "llm_config": world.usable.id,
        "llm_overrides": {},
        "knowledge": _knowledge(world, world.handbook),
    }
    body.update(changes)
    return {field: value for field, value in body.items() if value is not None}


def _written_rows() -> tuple[int, int, int]:
    return (
        Graph.all_objects.count(),
        AgentDefinition.all_objects.count(),
        WebhookTrigger.all_objects.count(),
    )


@pytest.mark.django_db
def test_the_body_the_refusal_cases_start_from_saves(world):
    response = world.member.post(save_url(SLUG), _body(world), format="json")

    assert response.status_code == 201


def _custom_role(world, grants: dict, name: str):
    return world.custom_client(world.acme, grants, name)


EVERYTHING_BUT_FLOWS_USE = {
    ResourceType.FLOWS: Permission.CREATE | Permission.READ | Permission.UPDATE,
    ResourceType.AGENTS: Permission.CREATE | Permission.READ,
    ResourceType.WEBHOOKS: Permission.CREATE | Permission.READ,
    ResourceType.LLM_CONFIGS: Permission.READ,
    ResourceType.KNOWLEDGE_SOURCES: Permission.READ,
}
EVERYTHING_BUT_AGENTS_CREATE = {
    ResourceType.FLOWS: Permission.CREATE | Permission.READ | Permission.UPDATE | Permission.USE,
    ResourceType.AGENTS: Permission.READ,
    ResourceType.WEBHOOKS: Permission.CREATE | Permission.READ,
    ResourceType.LLM_CONFIGS: Permission.READ,
    ResourceType.KNOWLEDGE_SOURCES: Permission.READ,
}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("request_for", "status_code"),
    [
        # 1. flows: create, before the slug is looked up.
        pytest.param(lambda w: (w.viewer, "no-such-example", _body(w)), 403, id="viewer-unknown-slug"),
        # 2. The slug.
        pytest.param(lambda w: (w.member, "no-such-example", _body(w)), 404, id="unknown-slug"),
        # 4. flows: use for an example with trigger nodes, before any id is resolved.
        pytest.param(
            lambda w: (
                _custom_role(w, EVERYTHING_BUT_FLOWS_USE, "without-flows-use"),
                SLUG,
                _body(
                    w,
                    llm_config=w.beta_config.id,
                    knowledge=_knowledge(w, w.beta_index),
                    label_ids=[w.beta_label.id],
                ),
            ),
            403,
            id="without-flows-use-naming-beta-ids",
        ),
        # 5. Every id inside the active organization, and usable for its slot.
        pytest.param(lambda w: (w.member, SLUG, _body(w, llm_config=w.beta_config.id)), 404, id="beta-ai-model"),
        pytest.param(lambda w: (w.member, SLUG, _body(w, llm_config=w.unkeyed.id)), 404, id="ai-model-without-key"),
        pytest.param(
            lambda w: (w.member, SLUG, _body(w, llm_config=USE_DEFAULT)), 404, id="use-default-without-usable-default"
        ),
        pytest.param(
            lambda w: (w.member, SLUG, _body(w, knowledge=_knowledge(w, w.beta_index))), 404, id="beta-collection"
        ),
        pytest.param(
            lambda w: (w.member, SLUG, _body(w, knowledge=_knowledge(w, w.outdated))), 404, id="index-not-completed"
        ),
        pytest.param(
            lambda w: (w.member, SLUG, _body(w, knowledge=_knowledge(w, w.other_type))), 404, id="index-of-other-type"
        ),
        pytest.param(
            lambda w: (w.member, SLUG, _body(w, knowledge=_knowledge(w, w.binned))), 404, id="binned-collection"
        ),
        pytest.param(lambda w: (w.member, SLUG, _body(w, label_ids=[w.beta_label.id])), 404, id="beta-label"),
        # 6. The import's own CREATE check on what the example needs.
        pytest.param(
            lambda w: (_custom_role(w, EVERYTHING_BUT_AGENTS_CREATE, "without-agents-create"), SLUG, _body(w)),
            403,
            id="without-agents-create",
        ),
    ],
)
def test_a_refused_save_answers_in_check_order_and_writes_nothing(world, request_for, status_code):
    client, slug, body = request_for(world)
    rows_before = _written_rows()

    response = client.post(save_url(slug), body, format="json")

    assert response.status_code == status_code
    assert _written_rows() == rows_before


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("changes", "field"),
    [
        pytest.param(lambda w: {"name": "   "}, "name", id="blank-name"),
        pytest.param(lambda w: {"llm_config": None}, "llm_config", id="missing-llm-config"),
        pytest.param(lambda w: {"llm_overrides": {"agent:999": w.usable.id}}, "llm_overrides", id="unknown-override-key"),
        pytest.param(lambda w: {"llm_overrides": {"agent:11": None}}, "llm_overrides", id="null-override"),
        pytest.param(lambda w: {"knowledge": {}}, "knowledge", id="missing-knowledge-slot"),
        pytest.param(
            lambda w: {
                "knowledge": {
                    **_knowledge(w, w.handbook),
                    "knowledge:00000000-0000-4000-8000-000000000000": {
                        "collection_id": w.handbook[0],
                        "rag_id": w.handbook[1],
                    },
                }
            },
            "knowledge",
            id="extra-knowledge-slot",
        ),
    ],
)
def test_a_malformed_body_is_refused_by_field_and_writes_nothing(world, changes, field):
    body = _body(world, **changes(world))
    rows_before = _written_rows()

    response = world.member.post(save_url(SLUG), body, format="json")

    assert response.status_code == 400
    assert field in {attr.split(".")[0] for attr in details_by_attr(response.json()) if attr}
    assert _written_rows() == rows_before


# --- the environment note ---


def _environment_example() -> dict:
    """Start → a Python node running in a virtual environment with a library → End."""
    start, count, end = start_node(), python_node("Count words", venv=61), end_node()
    return export_file(
        flow("Count words", [start, count, end], edges=chain(start, count, end)),
        Venv=[venv(61, "text-tools", [{"name": "httpx", "specification": ">=0.28"}])],
    )


@pytest.mark.django_db
def test_an_environment_the_save_created_needs_a_build(publish_examples, member_client, acme, sandbox):
    publish_examples([(catalog_example(SLUG), _environment_example())])

    response = member_client.post(save_url(SLUG), {"name": "Count words"}, format="json")

    assert response.status_code == 201
    assert response.json()["needs_environment_build"] is True
    binding = _saved_flow(response).python_node_list.get().python_code.venv
    assert binding.org_id == acme.id


@pytest.mark.django_db
def test_an_environment_the_save_reused_needs_no_build(publish_examples, member_client, acme, sandbox):
    identical = upstream_venv(
        sandbox,
        acme,
        name="text-tools",
        libs=[{"name": "httpx", "specification": ">=0.28"}],
        venv_id=4711,
    )
    publish_examples([(catalog_example(SLUG), _environment_example())])

    response = member_client.post(save_url(SLUG), {"name": "Count words"}, format="json")

    assert response.status_code == 201
    assert response.json()["needs_environment_build"] is False
    assert _saved_flow(response).python_node_list.get().python_code.venv_id == identical.pk
    assert SandboxVenvBinding.objects.filter(org=acme).count() == 1
