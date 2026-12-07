import csv

import pytest

from ai_models.models import DefaultModels, LLMConfig
from tables.import_export.export_tabular_projections.export_classification_decision_table_csv import (
    export_condition_groups_csv,
)
from tables.models import SystemOneConfig
from tables.models.graph_models import ClassificationDecisionTablePrompt, Graph, PythonNode
from tables.models.python_models import PythonCode
from tests.rbac_cross_org_fixtures import beta  # noqa: F401


@pytest.mark.django_db
def test_formula_cells_are_neutralized(default_org, cdt_condition_group_factory):
    _, cdt_node, _, _ = cdt_condition_group_factory(default_org, expression="@SUM(A1)", route_code="-1+2")

    rows = list(csv.reader(export_condition_groups_csv(cdt_node).getvalue().splitlines()))

    [rule] = [row for row in rows if row and row[0] == "1"]
    assert rule[3:5] == ["'-1+2", "'@SUM(A1)"]


@pytest.mark.django_db
def test_node_name_row_carries_the_node_number(default_org, cdt_condition_group_factory):
    _, cdt_node, _, _ = cdt_condition_group_factory(default_org)
    cdt_node.node_name = "Router"
    cdt_node.node_number = 4
    cdt_node.save()

    rows = list(csv.reader(export_condition_groups_csv(cdt_node).getvalue().splitlines()))

    assert ["Node Name", "Router #4"] in rows


@pytest.mark.django_db
def test_routing_to_a_foreign_node_does_not_export_its_name(
    default_org, beta, cdt_condition_group_factory  # noqa: F811
):
    """A reference stored before same-graph validation can point at another
    organization's node; the export must label it by id, never by that node's name."""
    foreign_graph = Graph.objects.create(name="beta graph", org=beta)
    foreign = PythonNode.objects.create(
        graph=foreign_graph,
        node_name="foreign-org-private-name",
        python_code=PythonCode.objects.create(code="def main(): return 1"),
    )
    graph, cdt_node, _, _ = cdt_condition_group_factory(default_org, next_node_id=foreign.id)
    local = PythonNode.objects.create(
        graph=graph,
        node_name="local-step",
        node_number=3,
        python_code=PythonCode.objects.create(code="def main(): return 1"),
    )
    cdt_node.default_next_node_id = local.id
    cdt_node.next_error_node_id = foreign.id
    cdt_node.save()

    output = export_condition_groups_csv(cdt_node).getvalue()
    rows = list(csv.reader(output.splitlines()))

    assert "foreign-org-private-name" not in output
    assert ["Default Next Step", "local-step #3"] in rows
    assert ["On Error Go To", f"node #{foreign.id}"] in rows
    [rule] = [row for row in rows if row and row[0] == "1"]
    assert rule[-1] == f"node #{foreign.id}"


def _system_one_rule(cdt_node, group, config):
    prompt = ClassificationDecisionTablePrompt.objects.create(
        cdt_node=cdt_node,
        prompt_key="company_check",
        kind="system_one",
        system_one_config=config,
        questions={"is_engineering": {"type": "noul", "instructions": "Engineering?"}},
    )
    group.prompt = prompt
    group.save()
    rows = list(csv.reader(export_condition_groups_csv(cdt_node).getvalue().splitlines()))
    [rule] = [row for row in rows if row and row[0] == "1"]
    return rule


@pytest.mark.django_db
def test_system_one_rule_shows_its_config_and_question_names(default_org, cdt_condition_group_factory):
    _, cdt_node, _, group = cdt_condition_group_factory(default_org)
    config = SystemOneConfig.objects.create(
        org=default_org, custom_name="jev", provider="typesafe", model_name="jev-1.14.0"
    )

    rule = _system_one_rule(cdt_node, group, config)

    assert rule[5:7] == ["is_engineering", "System One: jev"]


@pytest.mark.django_db
def test_system_one_rule_without_a_config_says_so(default_org, cdt_condition_group_factory):
    _, cdt_node, _, group = cdt_condition_group_factory(default_org)

    rule = _system_one_rule(cdt_node, group, None)

    assert rule[5:7] == ["is_engineering", "System One: (no config)"]


@pytest.mark.django_db
def test_ai_models_block_shows_settings_from_parameters_and_never_the_connection(
    default_org, cdt_condition_group_factory, llm_config
):
    llm_config.parameters = {"temperature": 0.2, "max_tokens": 900}
    llm_config.connection = {"base_url": "https://gateway.example", "deployment_id": "prod"}
    llm_config.save()
    _, cdt_node, _, _ = cdt_condition_group_factory(default_org)
    cdt_node.default_llm_config = llm_config
    cdt_node.save()

    output = export_condition_groups_csv(cdt_node).getvalue()
    rows = list(csv.reader(output.splitlines()))

    assert ["MyGPT-4o", "gpt-4o", "0.2", "900"] in rows
    assert "gateway.example" not in output


@pytest.mark.django_db
def test_ai_models_block_leaves_a_setting_the_config_does_not_hold_empty(
    default_org, cdt_condition_group_factory, llm_config
):
    llm_config.parameters = {}
    llm_config.save()
    _, cdt_node, _, _ = cdt_condition_group_factory(default_org)
    cdt_node.default_llm_config = llm_config
    cdt_node.save()

    rows = list(csv.reader(export_condition_groups_csv(cdt_node).getvalue().splitlines()))

    assert ["MyGPT-4o", "gpt-4o", "", ""] in rows


# ---------------------------------------------------------------------------
# A node on "Use Default" names the organization's current table default
# ---------------------------------------------------------------------------


def _rows(cdt_node):
    return list(csv.reader(export_condition_groups_csv(cdt_node).getvalue().splitlines()))


def _config(org, name, model):
    return LLMConfig.objects.create(
        custom_name=name, model=model, org=org, parameters={"temperature": 0.1, "max_tokens": 300}
    )


def _follow_the_default(cdt_node):
    cdt_node.default_llm_config = None
    cdt_node.use_default_llm_config = True
    cdt_node.save()


def _table_default_with_model(org, model):
    DefaultModels.objects.create(org=org, cdt_llm_config=_config(org, "Table Router", model))


def _table_default_without_model(org, model):
    DefaultModels.objects.create(org=org, cdt_llm_config=_config(org, "Table Router", None))


def _only_an_agent_default(org, model):
    DefaultModels.objects.create(org=org, agent_llm_config=_config(org, "Agent Brain", model))


@pytest.mark.django_db
@pytest.mark.parametrize(
    "set_up_defaults, expected",
    [
        (_table_default_with_model, "Use Default · gpt-4o (Table Router)"),
        (_table_default_without_model, "Use Default · Table Router"),
        (None, "Use Default (none set)"),
        (_only_an_agent_default, "Use Default (none set)"),
    ],
    ids=["default-with-model", "default-without-model", "no-defaults", "only-an-agent-default"],
)
def test_node_on_the_default_names_the_current_table_default(
    default_org, gpt_4o_llm, cdt_condition_group_factory, set_up_defaults, expected
):
    _, cdt_node, _, _ = cdt_condition_group_factory(default_org)
    _follow_the_default(cdt_node)
    if set_up_defaults:
        set_up_defaults(default_org, gpt_4o_llm)

    assert ["Default AI Model", expected] in _rows(cdt_node)


@pytest.mark.django_db
def test_ai_models_block_lists_the_table_default_the_node_follows(
    default_org, gpt_4o_llm, cdt_condition_group_factory
):
    _, cdt_node, _, _ = cdt_condition_group_factory(default_org)
    _follow_the_default(cdt_node)
    _table_default_with_model(default_org, gpt_4o_llm)

    rows = _rows(cdt_node)

    assert ["AI MODELS USED"] in rows
    assert ["Table Router", "gpt-4o", "0.1", "300"] in rows


@pytest.mark.django_db
@pytest.mark.parametrize(
    "flow_org_has_a_default, expected",
    [
        (False, "Use Default (none set)"),
        (True, "Use Default · gpt-4o (Acme Router)"),
    ],
    ids=["only-another-org-has-a-default", "both-orgs-have-a-default"],
)
def test_node_on_the_default_never_names_another_orgs_default(
    default_org,
    beta,  # noqa: F811
    gpt_4o_llm,
    gpt_35_llm,
    cdt_condition_group_factory,
    flow_org_has_a_default,
    expected,
):
    DefaultModels.objects.create(org=beta, cdt_llm_config=_config(beta, "Beta Router", gpt_35_llm))
    if flow_org_has_a_default:
        DefaultModels.objects.create(
            org=default_org, cdt_llm_config=_config(default_org, "Acme Router", gpt_4o_llm)
        )
    _, cdt_node, _, _ = cdt_condition_group_factory(default_org)
    _follow_the_default(cdt_node)

    output = export_condition_groups_csv(cdt_node).getvalue()

    assert ["Default AI Model", expected] in list(csv.reader(output.splitlines()))
    assert "Beta Router" not in output
    assert "gpt-3.5-turbo" not in output


@pytest.mark.django_db
@pytest.mark.parametrize(
    "node_on_default, prompt_has_own_config, expected_model",
    [
        (False, False, "MyGPT-4o (gpt-4o)"),
        (True, False, "Use Default · gpt-4o (Table Router)"),
        (True, True, "Prompt Model (gpt-3.5-turbo)"),
    ],
    ids=["pinned-node", "node-on-default", "prompt-with-own-config"],
)
def test_llm_rule_shows_the_model_its_prompt_runs_on(
    default_org,
    gpt_4o_llm,
    gpt_35_llm,
    llm_config,
    cdt_condition_group_factory,
    node_on_default,
    prompt_has_own_config,
    expected_model,
):
    """A prompt without an own LLM runs on the node's Default AI Model, so its rule shows
    that value; a prompt with an own LLM shows its own."""
    _, cdt_node, _, group = cdt_condition_group_factory(default_org)
    _table_default_with_model(default_org, gpt_4o_llm)
    if node_on_default:
        _follow_the_default(cdt_node)
    else:
        cdt_node.default_llm_config = llm_config
        cdt_node.save()
    group.prompt = ClassificationDecisionTablePrompt.objects.create(
        cdt_node=cdt_node,
        prompt_key="intent",
        prompt_text="What does the customer want?",
        llm_config=_config(default_org, "Prompt Model", gpt_35_llm) if prompt_has_own_config else None,
    )
    group.save()

    rows = _rows(cdt_node)

    [rule] = [row for row in rows if row and row[0] == "1"]
    assert rule[5:7] == ["What does the customer want?", expected_model]
