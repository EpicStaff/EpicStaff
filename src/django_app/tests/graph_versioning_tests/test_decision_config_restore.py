"""Version preview and restore of a Classification Decision Table's links to model configs.

A decision model entry links an organization-owned ``DecisionConfig`` by id. The version keeps
that id; preview, restore and "create a flow from a version" must keep it while the config
still exists in the flow's organization, and clear it with a warning once the config is
permanently deleted or belongs to another organization: another organization's config is never
linked. A config in the recycle bin, decision model or LLM, stays linked and is warned about.
"""

import pytest

from ai_models.models import DecisionConfig, LLMConfig
from tables.models.graph_models import (
    ClassificationDecisionTableNode,
    ClassificationDecisionTablePrompt,
)
from tests.fixtures import *  # noqa: F401,F403
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

QUESTIONS = {"is_engineering": {"type": "noul", "instructions": "Engineering?"}}
PROMPT_KEY = "jev_check"
CLEARED_WARNING_TYPE = "decision_config_ref_cleared"
BINNED_WARNING_TYPE = "config_in_recycle_bin"


def _decision_config(org, name="jev"):
    return DecisionConfig.objects.create(
        org=org, custom_name=name, provider="typesafe", model_name="jev-1.14.0"
    )


def _cdt_with_decision_model_prompt(graph, config):
    node = ClassificationDecisionTableNode.objects.create(graph=graph, node_name="cdt")
    ClassificationDecisionTablePrompt.objects.create(
        cdt_node=node,
        prompt_key=PROMPT_KEY,
        kind="decision",
        decision_config=config,
        questions=QUESTIONS,
        result_variable=PROMPT_KEY,
    )
    return node


def _version_whose_config_is_gone(service, graph, default_org, beta, reason):
    """Save a version of a CDT whose decision model config is then permanently deleted, or always
    was another organization's (and there, live or in the recycle bin).

    Returns the version, the snapshot node id and the id the version still names.
    """
    if reason == "deleted":
        config = _decision_config(default_org)
    else:
        # The database does not check the organization of the link, so a foreign config
        # can only be set up here; the API refuses it.
        config = _decision_config(beta)
    node = _cdt_with_decision_model_prompt(graph, config)
    version = service.save_version(graph, name="with-decision-model")
    config_id = config.id
    if reason == "deleted":
        # The base manager's queryset deletes for good, as a purge does.
        DecisionConfig._base_manager.filter(pk=config.pk).delete()
    elif reason == "foreign_org_binned":
        config.delete()
    return version, node.id, config_id


def _snapshot_prompt(snapshot):
    [cdt_node] = [
        node
        for node in snapshot["nodes"]
        if node["node_type"] == "ClassificationDecisionTableNode"
    ]
    [prompt] = cdt_node["prompt_configs"]
    return prompt


def _restored_prompt(graph):
    return ClassificationDecisionTablePrompt.objects.get(
        cdt_node__graph=graph, prompt_key=PROMPT_KEY
    )


def _cleared_warnings(warnings):
    return [warning for warning in warnings if warning["type"] == CLEARED_WARNING_TYPE]


@pytest.mark.django_db
def test_restore_keeps_a_config_of_the_flows_org(service, graph, default_org):
    config = _decision_config(default_org)
    _cdt_with_decision_model_prompt(graph, config)
    version = service.save_version(graph, name="with-decision-model")

    result = service.restore_version(
        version, backup=False, expected_save_version=graph.save_version
    )

    assert _restored_prompt(graph).decision_config_id == config.id
    assert _cleared_warnings(result["warnings"]) == []


@pytest.mark.django_db
def test_new_flow_from_version_keeps_a_config_of_the_flows_org(service, graph, default_org):
    config = _decision_config(default_org)
    _cdt_with_decision_model_prompt(graph, config)
    version = service.save_version(graph, name="with-decision-model")

    result = service.create_graph_from_version(version)

    new_prompt = ClassificationDecisionTablePrompt.objects.get(
        cdt_node__graph_id=result["graph_id"], prompt_key=PROMPT_KEY
    )
    assert new_prompt.decision_config_id == config.id
    assert _cleared_warnings(result["warnings"]) == []


@pytest.mark.django_db
@pytest.mark.parametrize("reason", ["deleted", "foreign_org", "foreign_org_binned"])
def test_preview_clears_a_config_the_flows_org_cannot_see(
    service, graph, default_org, beta, reason
):
    version, node_id, config_id = _version_whose_config_is_gone(
        service, graph, default_org, beta, reason
    )

    preview = service.preview_version(version)

    prompt = _snapshot_prompt(preview["snapshot"])
    assert prompt["decision_config"] is None
    assert prompt["kind"] == "decision"
    [warning] = _cleared_warnings(preview["warnings"])
    assert warning["node_name"] == "cdt"
    assert warning["node_id"] == node_id
    assert warning["prompt_key"] == PROMPT_KEY
    assert warning["missing_id"] == config_id


@pytest.mark.django_db
@pytest.mark.parametrize("reason", ["deleted", "foreign_org", "foreign_org_binned"])
def test_restore_clears_a_config_the_flows_org_cannot_see(
    service, graph, default_org, beta, reason
):
    version, _, config_id = _version_whose_config_is_gone(
        service, graph, default_org, beta, reason
    )

    result = service.restore_version(
        version, backup=False, expected_save_version=graph.save_version
    )

    prompt = _restored_prompt(graph)
    assert prompt.decision_config_id is None
    assert prompt.kind == "decision"
    assert prompt.questions == QUESTIONS
    restored_node_id = prompt.cdt_node_id
    [warning] = _cleared_warnings(result["warnings"])
    assert warning["node_id"] == restored_node_id
    assert warning["prompt_key"] == PROMPT_KEY
    assert warning["missing_id"] == config_id


@pytest.mark.django_db
def test_new_flow_from_version_never_links_a_foreign_config(service, graph, default_org, beta):
    version, _, config_id = _version_whose_config_is_gone(
        service, graph, default_org, beta, "foreign_org"
    )

    result = service.create_graph_from_version(version)

    new_prompt = ClassificationDecisionTablePrompt.objects.get(
        cdt_node__graph_id=result["graph_id"], prompt_key=PROMPT_KEY
    )
    assert new_prompt.decision_config_id is None
    [warning] = _cleared_warnings(result["warnings"])
    assert warning["missing_id"] == config_id


# ---- configs in the recycle bin ----


@pytest.fixture
def binned_links(graph, default_org):
    """The flow's table, linked to four configs. Bin them with `_bin_all` after saving a version."""
    configs = {
        name: LLMConfig.objects.create(org=default_org, custom_name=name)
        for name in ("Main", "Backup", "Prompt LLM")
    }
    configs["Judge"] = _decision_config(default_org, name="Judge")
    node = ClassificationDecisionTableNode.objects.create(
        graph=graph,
        node_name="cdt",
        default_llm_config=configs["Main"],
        fallback_llm_config=configs["Backup"],
    )
    ClassificationDecisionTablePrompt.objects.create(
        cdt_node=node, prompt_key="classify", llm_config=configs["Prompt LLM"]
    )
    ClassificationDecisionTablePrompt.objects.create(
        cdt_node=node,
        prompt_key=PROMPT_KEY,
        kind="decision",
        decision_config=configs["Judge"],
        questions=QUESTIONS,
    )
    return configs


def _bin_all(configs):
    """Bin the configs; returns their ids in the order of `_links_of`."""
    ids = tuple(configs[name].pk for name in ("Main", "Backup", "Prompt LLM", "Judge"))
    for config in configs.values():
        config.delete()
    return ids


def _links_of(node):
    prompts = {prompt.prompt_key: prompt for prompt in node.prompt_configs.all()}
    return (
        node.default_llm_config_id,
        node.fallback_llm_config_id,
        prompts["classify"].llm_config_id,
        prompts[PROMPT_KEY].decision_config_id,
    )


def _reason(kind, name):
    return (
        f'{kind} config "{name}" is in the recycle bin. It was linked again; restore it from the '
        "Recycle Bin or choose another one."
    )


def _assert_one_warning_per_binned_link(warnings, node_id):
    binned = [warning for warning in warnings if warning["type"] == BINNED_WARNING_TYPE]
    assert {(warning["node_name"], warning["node_id"]) for warning in binned} == {("cdt", node_id)}
    assert sorted(
        (warning["field"], warning.get("prompt_key") or "", warning["reason"]) for warning in binned
    ) == [
        ("decision_config", PROMPT_KEY, _reason("Decision model", "Judge")),
        ("default_llm_config", "", _reason("LLM", "Main")),
        ("fallback_llm_config", "", _reason("LLM", "Backup")),
        ("llm_config", "classify", _reason("LLM", "Prompt LLM")),
    ]
    assert _cleared_warnings(warnings) == []


@pytest.mark.django_db
def test_restore_keeps_links_to_binned_configs_and_warns_about_each(service, graph, binned_links):
    version = service.save_version(graph, name="with-models")
    linked_ids = _bin_all(binned_links)

    result = service.restore_version(
        version, backup=False, expected_save_version=graph.save_version
    )

    node = ClassificationDecisionTableNode.objects.get(graph=graph)
    assert _links_of(node) == linked_ids
    _assert_one_warning_per_binned_link(result["warnings"], node.id)


@pytest.mark.django_db
def test_new_flow_from_version_keeps_links_to_binned_configs_and_warns_about_each(
    service, graph, binned_links
):
    version = service.save_version(graph, name="with-models")
    linked_ids = _bin_all(binned_links)

    result = service.create_graph_from_version(version)

    node = ClassificationDecisionTableNode.objects.get(graph_id=result["graph_id"])
    assert _links_of(node) == linked_ids
    _assert_one_warning_per_binned_link(result["warnings"], node.id)


@pytest.mark.django_db
def test_preview_keeps_links_to_binned_configs_and_gives_the_same_warnings(
    service, graph, binned_links
):
    node = ClassificationDecisionTableNode.objects.get(graph=graph)
    version = service.save_version(graph, name="with-models")
    linked_ids = _bin_all(binned_links)

    preview = service.preview_version(version)

    [snapshot_node] = [
        entry
        for entry in preview["snapshot"]["nodes"]
        if entry["node_type"] == "ClassificationDecisionTableNode"
    ]
    prompts = {prompt["prompt_key"]: prompt for prompt in snapshot_node["prompt_configs"]}
    assert (
        snapshot_node["default_llm_config"],
        snapshot_node["fallback_llm_config"],
        prompts["classify"]["llm_config"],
        prompts[PROMPT_KEY]["decision_config"],
    ) == linked_ids
    _assert_one_warning_per_binned_link(preview["warnings"], node.id)


@pytest.mark.django_db
def test_a_binned_llm_config_of_another_organization_is_never_linked_nor_named(
    service, graph, beta
):
    # Only set up here: the database does not check the organization of the link.
    foreign = LLMConfig.objects.create(org=beta, custom_name="Beta secret project")
    node = ClassificationDecisionTableNode.objects.create(
        graph=graph,
        node_name="cdt",
        default_llm_config=foreign,
        fallback_llm_config=LLMConfig.objects.create(org=beta, custom_name="Beta backup"),
    )
    ClassificationDecisionTablePrompt.objects.create(
        cdt_node=node, prompt_key="classify", llm_config=foreign
    )
    version = service.save_version(graph, name="with-foreign-models")
    for config in LLMConfig.objects.filter(org=beta):
        config.delete()

    preview = service.preview_version(version)
    created = service.create_graph_from_version(version)
    restored = service.restore_version(
        version, backup=False, expected_save_version=graph.save_version
    )

    for graph_id in (created["graph_id"], graph.pk):
        stored = ClassificationDecisionTableNode.objects.get(graph_id=graph_id)
        assert (
            stored.default_llm_config_id,
            stored.fallback_llm_config_id,
            stored.prompt_configs.get().llm_config_id,
        ) == (None, None, None)
    for result in (preview, created, restored):
        assert BINNED_WARNING_TYPE not in {warning["type"] for warning in result["warnings"]}
        assert "Beta" not in str(result["warnings"])
