"""Decision model entries in a Classification Decision Table's Prompt Library: what a save stores and refuses.

An entry is of kind ``decision`` and links its config through ``decision_config``; the old kind
``system_one`` is refused.
"""

import pytest
from tables.models import Graph
from tables.models.graph_models import (
    ClassificationDecisionTableNode,
    ClassificationDecisionTablePrompt,
)
from ai_models.models import LLMConfig, DecisionConfig

from tests.error_envelope import details_by_attr
from tests.rbac_cross_org_fixtures import *

CDT_URL = "/api/classification-decision-table-node/"
QUESTIONS = {"is_engineering": {"type": "noul", "instructions": "Engineering?"}}
INPUT_MAP = {"company": "variables.company"}


def decision_model_prompt(config_id, **overrides):
    return {
        "prompt_key": "company_check",
        "kind": "decision",
        "decision_config": config_id,
        "questions": QUESTIONS,
        "input_map": INPUT_MAP,
        "result_variable": "company_check",
        **overrides,
    }


@pytest.fixture
def client_a(client_as, admin_acme, acme):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


@pytest.fixture
def graph(acme):
    return Graph.objects.create(name="g", metadata={"nodes": [], "edges": []}, org=acme)


@pytest.fixture
def acme_config(acme):
    return DecisionConfig.objects.create(
        org=acme, custom_name="jev", provider="typesafe", model_name="jev-1.14.0"
    )


@pytest.fixture
def acme_llm_config(acme):
    return LLMConfig.objects.create(custom_name="a-llm", org=acme)


def bulk_save(client, graph, prompts):
    """Save the graph's one CDT node, updating it when an earlier save created it."""
    graph.refresh_from_db()
    node = ClassificationDecisionTableNode.objects.filter(graph=graph).first()
    node_data = {"graph": graph.id, "node_name": "cdt", "prompt_configs": prompts}
    if node:
        node_data["id"] = node.id
    payload = {
        "save_version": graph.save_version,
        "classification_decision_table_node_list": [node_data],
    }
    return client.post(f"/api/graphs/{graph.id}/save/", payload, format="json")


NULL_CRITERIA_QUESTIONS = {
    "is_engineering": {"type": "noul", "instructions": "Engineering?", "criteria": None}
}


@pytest.mark.django_db
def test_bulk_save_stores_a_decision_model_entry_with_questions_normalised(client_a, graph, acme_config):
    prompt = decision_model_prompt(acme_config.id, questions=NULL_CRITERIA_QUESTIONS)

    resp = bulk_save(client_a, graph, [prompt])

    assert resp.status_code == 200, resp.content
    prompt = ClassificationDecisionTablePrompt.objects.get(prompt_key="company_check")
    assert prompt.kind == "decision"
    assert prompt.decision_config_id == acme_config.id
    assert prompt.questions == QUESTIONS
    assert prompt.input_map == INPUT_MAP
    assert prompt.llm_config_id is None
    read = client_a.get(f"{CDT_URL}{prompt.cdt_node_id}/")
    assert read.status_code == 200, read.content
    [read_prompt] = read.json()["prompt_configs"]
    assert (read_prompt["kind"], read_prompt["decision_config"]) == ("decision", acme_config.id)


@pytest.mark.django_db
def test_bulk_save_accepts_an_incomplete_decision_model_entry(client_a, graph):
    resp = bulk_save(client_a, graph, [decision_model_prompt(None, questions={})])

    assert resp.status_code == 200, resp.content
    prompt = ClassificationDecisionTablePrompt.objects.get(prompt_key="company_check")
    assert prompt.kind == "decision"
    assert prompt.decision_config_id is None
    assert prompt.questions == {}


@pytest.mark.django_db
def test_bulk_save_refuses_another_orgs_config(client_a, graph, beta):
    other = DecisionConfig.objects.create(org=beta, custom_name="b", provider="llm")

    resp = bulk_save(client_a, graph, [decision_model_prompt(other.id)])

    assert resp.status_code == 400, resp.content
    assert "decision_config" in str(resp.content)
    assert not ClassificationDecisionTablePrompt.objects.filter(decision_config=other).exists()


@pytest.mark.django_db
def test_single_node_save_refuses_another_orgs_config(client_a, graph, beta):
    other = DecisionConfig.objects.create(org=beta, custom_name="b", provider="llm")

    resp = client_a.post(
        CDT_URL,
        {
            "graph": graph.id,
            "node_name": "cdt1",
            "prompt_configs": [decision_model_prompt(other.id)],
        },
        format="json",
    )

    assert resp.status_code == 400, resp.content
    assert "decision_config" in str(resp.content)
    assert not ClassificationDecisionTableNode.objects.filter(node_name="cdt1").exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"questions": {"class": QUESTIONS["is_engineering"]}}, "questions"),
        ({"questions": {"_x": QUESTIONS["is_engineering"]}}, "questions"),
        ({"questions": {"q": {"type": "noul"}}}, "questions"),
        ({"llm_config": "ACME_LLM"}, "llm_config"),
        ({"input_map": {"a": 1}}, "input_map"),
        ({"kind": "llm"}, "kind"),
    ],
)
def test_bulk_save_refuses_an_invalid_entry(
    client_a, graph, acme_config, acme_llm_config, overrides, field
):
    overrides = {
        key: acme_llm_config.id if value == "ACME_LLM" else value
        for key, value in overrides.items()
    }

    resp = bulk_save(client_a, graph, [decision_model_prompt(acme_config.id, **overrides)])

    assert resp.status_code == 400, resp.content
    assert field in str(resp.content)
    assert not ClassificationDecisionTablePrompt.objects.filter(prompt_key="company_check").exists()


@pytest.mark.django_db
def test_the_old_kind_is_refused(client_a, graph):
    resp = bulk_save(client_a, graph, [{"prompt_key": "company_check", "kind": "system_one"}])

    assert resp.status_code == 400, resp.content
    assert any(
        attr and attr.endswith(".kind") for attr in details_by_attr(resp.json())
    ), resp.json()
    assert not ClassificationDecisionTablePrompt.objects.filter(cdt_node__graph=graph).exists()


@pytest.mark.django_db
def test_changing_the_kind_of_an_existing_entry_is_refused(client_a, graph):
    assert bulk_save(client_a, graph, [{"prompt_key": "p1"}]).status_code == 200

    resp = bulk_save(client_a, graph, [{"prompt_key": "p1", "kind": "decision", "questions": {}}])

    assert resp.status_code == 400, resp.content
    assert "kind" in str(resp.content)
    assert ClassificationDecisionTablePrompt.objects.get(prompt_key="p1").kind == "llm"


@pytest.mark.django_db
def test_resending_a_decision_model_entry_without_kind_and_with_an_llm_config_is_refused(
    client_a, graph, acme_config, acme_llm_config
):
    assert bulk_save(client_a, graph, [decision_model_prompt(acme_config.id)]).status_code == 200

    resp = bulk_save(
        client_a,
        graph,
        [{"prompt_key": "company_check", "llm_config": acme_llm_config.id}],
    )

    assert resp.status_code == 400, resp.content
    assert "llm_config" in str(resp.content)


@pytest.mark.django_db
def test_resaving_without_kind_keeps_the_stored_decision_model_fields(client_a, graph, acme_config):
    assert bulk_save(client_a, graph, [decision_model_prompt(acme_config.id)]).status_code == 200

    resp = bulk_save(client_a, graph, [{"prompt_key": "company_check", "prompt_text": "x"}])

    assert resp.status_code == 200, resp.content
    prompt = ClassificationDecisionTablePrompt.objects.get(prompt_key="company_check")
    assert (prompt.kind, prompt.decision_config_id, prompt.questions) == (
        "decision",
        acme_config.id,
        QUESTIONS,
    )


@pytest.mark.django_db
def test_deleting_the_config_keeps_the_entry_without_it(client_a, graph, acme_config):
    assert bulk_save(client_a, graph, [decision_model_prompt(acme_config.id)]).status_code == 200

    resp = client_a.delete(f"/api/decision-configs/{acme_config.id}/")

    assert resp.status_code == 204, resp.content
    prompt = ClassificationDecisionTablePrompt.objects.get(prompt_key="company_check")
    assert prompt.decision_config_id is None
    assert prompt.kind == "decision"


@pytest.mark.django_db
def test_a_payload_repeating_a_prompt_key_is_refused(client_a, graph, acme_llm_config):
    resp = bulk_save(
        client_a,
        graph,
        [
            {"prompt_key": "p2", "llm_config": acme_llm_config.id},
            {"prompt_key": "p1", "llm_config": acme_llm_config.id},
            {"prompt_key": "p1", "kind": "decision"},
            {"prompt_key": "p2", "kind": "decision"},
        ],
    )

    assert resp.status_code == 400, resp.content
    assert any(
        attr and attr.endswith(".prompt_key") for attr in details_by_attr(resp.json())
    ), resp.json()
    assert not ClassificationDecisionTablePrompt.objects.filter(
        prompt_key__in=["p1", "p2"]
    ).exists()
