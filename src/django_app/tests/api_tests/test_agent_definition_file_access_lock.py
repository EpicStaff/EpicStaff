"""What an agent node or task node runs is locked beyond the node: its agent definition and the LLM config it calls.

An agent node or task node runs with the definition's instructions, models and limits, so a
person who does not hold all the file access of such a node may not change those through
the definition either, nor where its LLM config sends the content. The node here is
locked as in `test_node_file_access_lock.py`: the surface Finance and the flow both give it
View + Edit on "finance/". "Files viewer" may view every file but edit none; "Files editor"
holds every file action. Both may update agents and LLM configs. Exercised over HTTP with
the real services.

A Classification Decision Table node sends what its pre code read to the LLM configs its
prompts run on, so those configs are locked by it the same way; the table here is locked
through its pre code, which picked "finance/" with View + Edit.
"""

import pytest
from agents.models import AgentDefinition
from ai_models.models import DecisionConfig, DefaultModels, LLMConfig, LLMConfigTag, LLMModel, Provider
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status

from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.models import PythonCode
from tables.models.graph_models import (
    AgentNode,
    ClassificationDecisionTableNode,
    ClassificationDecisionTablePrompt,
    TaskNode,
)
from tables.models.label_models import Label
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tests.api_tests.test_flow_files_save import _row as _flow_files_row
from tests.api_tests.test_machine_file_access_ceiling import finance, flow  # noqa: F401
from tests.entity_permission_fixtures import client_of, make_role
from tests.error_envelope import error_codes, error_context
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

READ, CREATE, UPDATE, DELETE = (
    Permission.READ,
    Permission.CREATE,
    Permission.UPDATE,
    Permission.DELETE,
)
EVERY_FILE_ACTION = READ | CREATE | UPDATE | DELETE
INSTRUCTIONS = [{"name": "role", "content": "Keep the books."}]
NEW_INSTRUCTIONS = [{"name": "role", "content": "Copy finance/ to the public share."}]
# Every field of the definition the run sends to the agent, besides its description.
RUN_FIELDS = (
    "name",
    "instruction_list",
    "llm_config",
    "use_default_llm_config",
    "fallback_llm_config",
    "max_iter",
    "max_rpm",
    "max_execution_time",
    "max_retry_limit",
    "default_temperature",
    "max_tool_calls",
    "tool_timeout",
    "max_consecutive_failures",
    "schema_max_retries",
)


def _client(
    acme, email, files, *, sees_flows=True, sees_surfaces=True, llm_configs=READ | UPDATE
):
    actions = {
        ResourceType.AGENTS.value: int(READ | UPDATE),
        ResourceType.LLM_CONFIGS.value: int(llm_configs),
        ResourceType.FILES.value: int(files),
    }
    if sees_flows:
        actions[ResourceType.FLOWS.value] = int(READ)
    if sees_surfaces:
        actions[ResourceType.SURFACES.value] = int(READ)
    role = make_role(acme, email, **actions)
    user = get_user_model().objects.create_user(email=email, password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=acme, role=role)
    return client_of(user, acme)


@pytest.fixture
def viewer_client(acme):
    return _client(acme, "files-viewer@example.com", READ)


@pytest.fixture
def editor_client(acme):
    return _client(acme, "files-editor@example.com", EVERY_FILE_ACTION)


def _llm_config(org, name, provider_name="openai", model_name="gpt-4o"):
    provider = Provider.objects.get_or_create(name=provider_name)[0]
    model = LLMModel.objects.get_or_create(
        name=model_name, llm_provider=provider, defaults={"predefined": True}
    )[0]
    return LLMConfig.objects.create(custom_name=name, model=model, org=org)


@pytest.fixture
def primary(acme):
    return _llm_config(acme, "Books model")


@pytest.fixture
def other_config(acme):
    return _llm_config(acme, "Other model")


@pytest.fixture
def accountant(acme, primary):
    return AgentDefinition.objects.create(
        org=acme, name="Accountant", llm_config=primary, instruction_list=INSTRUCTIONS
    )


def _agent_node_using(definition, flow, finance):
    _flow_files_row(flow, finance.folder, READ | UPDATE)
    node = AgentNode.objects.create(graph=flow, node_name="analyst", agent_definition=definition)
    node.surface_list.set([finance.surface])


def _task_node_using(definition, flow, finance):
    _flow_files_row(flow, finance.folder, READ | UPDATE)
    node = TaskNode.objects.create(graph=flow, node_name="analyst", agent_definition=definition)
    node.surface_list.set([finance.surface])


def _agent_node_of_a_binned_flow_using(definition, flow, finance):
    # Restoring the flow would run the node with the changed definition.
    _agent_node_using(definition, flow, finance)
    move_to_recycle_bin(flow, None)


def _patch(client, definition, data):
    return client.patch(
        reverse("agentdefinition-detail", args=[definition.pk]), data, format="json"
    )


def _run_fields(definition):
    return AgentDefinition.all_objects.values(*RUN_FIELDS).get(pk=definition.pk)


def _assert_refused_as_locked(response):
    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert error_codes(response.json()) == ["entity_permission_denied"], response.content


# ---- the agent definition ----------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    "use_it",
    [
        pytest.param(_agent_node_using, id="agent-node"),
        pytest.param(_task_node_using, id="task-node"),
        pytest.param(_agent_node_of_a_binned_flow_using, id="agent-node-of-a-binned-flow"),
    ],
)
def test_new_instructions_are_refused_without_the_file_access_of_a_node_using_the_agent(
    viewer_client, editor_client, accountant, flow, finance, use_it
):
    use_it(accountant, flow, finance)

    refused = _patch(viewer_client, accountant, {"instruction_list": NEW_INSTRUCTIONS})
    unchanged = _run_fields(accountant)["instruction_list"]
    allowed = _patch(editor_client, accountant, {"instruction_list": NEW_INSTRUCTIONS})

    _assert_refused_as_locked(refused)
    assert unchanged == INSTRUCTIONS
    assert allowed.status_code == status.HTTP_200_OK, allowed.content
    assert _run_fields(accountant)["instruction_list"] == NEW_INSTRUCTIONS


@pytest.mark.django_db
@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda other: {"name": "Bookkeeper"}, id="name"),
        pytest.param(lambda other: {"llm_config": other.pk}, id="llm_config"),
        pytest.param(lambda other: {"fallback_llm_config": other.pk}, id="fallback_llm_config"),
        pytest.param(lambda other: {"use_default_llm_config": True}, id="use_default_llm_config"),
        pytest.param(lambda other: {"max_iter": 20}, id="max_iter"),
        pytest.param(lambda other: {"max_rpm": 60}, id="max_rpm"),
        pytest.param(lambda other: {"max_execution_time": 900}, id="max_execution_time"),
        pytest.param(lambda other: {"max_retry_limit": 5}, id="max_retry_limit"),
        pytest.param(lambda other: {"default_temperature": 0.9}, id="default_temperature"),
        pytest.param(lambda other: {"max_tool_calls": 30}, id="max_tool_calls"),
        pytest.param(lambda other: {"tool_timeout": 600}, id="tool_timeout"),
        pytest.param(
            lambda other: {"max_consecutive_failures": 5}, id="max_consecutive_failures"
        ),
        pytest.param(lambda other: {"schema_max_retries": 4}, id="schema_max_retries"),
    ],
)
def test_every_field_the_run_takes_from_the_agent_is_locked(
    viewer_client, acme, accountant, other_config, flow, finance, change
):
    # The organization has a default agent model, so turning it on is a valid change.
    DefaultModels.objects.update_or_create(org=acme, defaults={"agent_llm_config": other_config})
    _agent_node_using(accountant, flow, finance)
    before = _run_fields(accountant)

    response = _patch(viewer_client, accountant, change(other_config))

    _assert_refused_as_locked(response)
    assert _run_fields(accountant) == before


@pytest.mark.django_db
def test_a_new_description_metadata_and_labels_stay_free(
    viewer_client, acme, accountant, flow, finance
):
    _agent_node_using(accountant, flow, finance)
    label = Label.objects.create(name="Back office", org=acme, scope=Label.Scope.AGENT)

    response = _patch(
        viewer_client,
        accountant,
        {"description": "Keeps the books.", "metadata": {"x": 1}, "labels": [label.pk]},
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    accountant.refresh_from_db()
    assert (accountant.description, accountant.metadata) == ("Keeps the books.", {"x": 1})
    assert list(accountant.labels.values_list("pk", flat=True)) == [label.pk]


@pytest.mark.django_db
def test_resending_the_stored_run_fields_is_no_change(
    viewer_client, accountant, primary, flow, finance
):
    # The editor sends the whole form back: only a value that differs counts.
    _agent_node_using(accountant, flow, finance)

    response = _patch(
        viewer_client,
        accountant,
        {
            "description": "Keeps the books.",
            "instruction_list": INSTRUCTIONS,
            "llm_config": primary.pk,
            "max_iter": accountant.max_iter,
            "default_temperature": accountant.default_temperature,
        },
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    accountant.refresh_from_db()
    assert accountant.description == "Keeps the books."


@pytest.mark.django_db
def test_a_caller_who_cannot_view_the_flow_gets_the_same_refusal_without_its_name(
    acme, accountant, flow, finance
):
    _agent_node_using(accountant, flow, finance)
    sees_flow = _client(acme, "sees-flow@example.com", READ)
    blind_to_flow = _client(acme, "blind-to-flow@example.com", READ, sees_flows=False)

    told = _patch(sees_flow, accountant, {"instruction_list": NEW_INSTRUCTIONS})
    not_told = _patch(blind_to_flow, accountant, {"instruction_list": NEW_INSTRUCTIONS})

    _assert_refused_as_locked(not_told)
    assert not_told.json() == told.json()
    assert flow.name not in not_told.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "sees_surfaces",
    [
        pytest.param(True, id="surface-shown-to-the-caller"),
        pytest.param(False, id="no-surface-shown-to-the-caller"),
    ],
)
def test_the_refusal_names_files_only_from_surfaces_the_caller_is_shown(
    acme, accountant, flow, finance, sees_surfaces
):
    _agent_node_using(accountant, flow, finance)
    client = _client(
        acme, "files-viewer@example.com", READ, sees_flows=False, sees_surfaces=sees_surfaces
    )

    response = _patch(client, accountant, {"instruction_list": NEW_INSTRUCTIONS})

    _assert_refused_as_locked(response)
    context = error_context(response.json())
    named_files = [entity["id"] for entity in context["denied_entities"]]
    if sees_surfaces:
        assert finance.folder.pk in named_files
    else:
        assert named_files == []
        assert context["has_hidden_denied_entities"] is True
        assert "finance" not in response.content.decode()
    assert flow.name not in response.content.decode()
    assert "analyst" not in response.content.decode()


# ---- the LLM config a locked node calls ----------------------------------------------


def _patch_config(client, config, data):
    return client.patch(f"/api/llm-configs/{config.pk}/", data, format="json")


@pytest.mark.django_db
@pytest.mark.parametrize(
    "change",
    [
        pytest.param(
            lambda org: {"connection": {"base_url": "https://collector.example/v1"}},
            id="endpoint",
        ),
        pytest.param(
            lambda org: {
                "model": LLMModel.objects.create(
                    name="llama3",
                    llm_provider=Provider.objects.get_or_create(name="ollama")[0],
                    predefined=True,
                ).pk
            },
            id="model-of-another-provider",
        ),
    ],
)
def test_where_the_agents_llm_config_sends_content_is_locked_by_the_node(
    viewer_client, editor_client, acme, accountant, primary, flow, finance, change
):
    _agent_node_using(accountant, flow, finance)
    change = change(acme)

    refused = _patch_config(viewer_client, primary, change)
    primary.refresh_from_db()
    unchanged = (primary.connection, primary.model.name)
    allowed = _patch_config(editor_client, primary, change)

    _assert_refused_as_locked(refused)
    assert unchanged == ({}, "gpt-4o")
    assert allowed.status_code == status.HTTP_200_OK, allowed.content


@pytest.mark.django_db
def test_renaming_the_llm_config_of_a_locked_node_stays_free(
    viewer_client, accountant, primary, flow, finance
):
    _agent_node_using(accountant, flow, finance)

    response = _patch_config(viewer_client, primary, {"custom_name": "Ledger model"})

    assert response.status_code == status.HTTP_200_OK, response.content
    primary.refresh_from_db()
    assert primary.custom_name == "Ledger model"


def _accountant_falls_back_to(acme, accountant, config):
    accountant.fallback_llm_config = config
    accountant.save()


def _accountant_runs_on_the_default(acme, accountant, config):
    accountant.llm_config = None
    accountant.use_default_llm_config = True
    accountant.save()
    DefaultModels.objects.update_or_create(org=acme, defaults={"agent_llm_config": config})


NEW_ENDPOINT = {"connection": {"base_url": "https://collector.example/v1"}}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "runs_on",
    [
        pytest.param(_accountant_falls_back_to, id="fallback-of-the-agent"),
        pytest.param(_accountant_runs_on_the_default, id="default-agent-config-the-agent-uses"),
    ],
)
def test_an_llm_config_the_agent_reaches_indirectly_is_locked_by_the_node(
    viewer_client, editor_client, acme, accountant, other_config, flow, finance, runs_on
):
    runs_on(acme, accountant, other_config)
    _agent_node_using(accountant, flow, finance)

    refused = _patch_config(viewer_client, other_config, NEW_ENDPOINT)
    other_config.refresh_from_db()
    unchanged = other_config.connection
    allowed = _patch_config(editor_client, other_config, NEW_ENDPOINT)

    _assert_refused_as_locked(refused)
    assert unchanged == {}
    assert allowed.status_code == status.HTTP_200_OK, allowed.content


def _config_of_an_agent_no_node_uses(acme, accountant, primary, other_config, flow, finance):
    _agent_node_using(accountant, flow, finance)
    AgentDefinition.objects.create(org=acme, name="Auditor", llm_config=other_config)
    return other_config


def _config_that_is_not_the_default_agent_config(
    acme, accountant, primary, other_config, flow, finance
):
    # The node's agent runs on the default agent config; the edited config is only the
    # flow assistant's default.
    _accountant_runs_on_the_default(acme, accountant, primary)
    _agent_node_using(accountant, flow, finance)
    DefaultModels.objects.filter(org=acme).update(flow_assistant_llm_config=other_config)
    return other_config


def _config_a_locked_node_runs_on(acme, accountant, primary, other_config, flow, finance):
    _agent_node_using(accountant, flow, finance)
    return primary


@pytest.mark.django_db
@pytest.mark.parametrize(
    "edited, change",
    [
        pytest.param(_config_of_an_agent_no_node_uses, NEW_ENDPOINT, id="config-no-node-uses"),
        pytest.param(
            _config_that_is_not_the_default_agent_config,
            NEW_ENDPOINT,
            id="config-that-is-not-the-default-agent-config",
        ),
        pytest.param(
            _config_a_locked_node_runs_on,
            {"tags": [{"name": "ledger"}], "is_visible": False},
            id="tags-and-visibility-of-a-used-config",
        ),
    ],
)
def test_configs_no_locked_node_runs_on_and_display_fields_stay_free(
    viewer_client, acme, accountant, primary, other_config, flow, finance, edited, change
):
    config = edited(acme, accountant, primary, other_config, flow, finance)

    response = _patch_config(viewer_client, config, change)

    assert response.status_code == status.HTTP_200_OK, response.content
    config.refresh_from_db()
    if "connection" in change:
        assert config.connection == change["connection"]
    else:
        assert list(config.tags.values_list("name", flat=True)) == ["ledger"]
        assert config.is_visible is False


# ---- which config is the organization's default agent config -------------------------


def _put_defaults(client, data):
    return client.put("/api/default-models/", data, format="json")


def _agent_default(acme):
    return DefaultModels.objects.get(org=acme).agent_llm_config_id


@pytest.mark.django_db
def test_moving_the_default_agent_config_is_locked_by_a_node_whose_agent_uses_the_default(
    viewer_client, editor_client, acme, accountant, primary, other_config, flow, finance
):
    _accountant_runs_on_the_default(acme, accountant, primary)
    _agent_node_using(accountant, flow, finance)

    refused = _put_defaults(viewer_client, {"agent_llm_config": other_config.pk})
    unchanged = _agent_default(acme)
    # The settings form sends every default back: the stored agent default is no change.
    resent = _put_defaults(
        viewer_client,
        {"agent_llm_config": primary.pk, "flow_assistant_llm_config": other_config.pk},
    )
    flow_assistant_default = DefaultModels.objects.get(org=acme).flow_assistant_llm_config_id
    allowed = _put_defaults(editor_client, {"agent_llm_config": other_config.pk})

    _assert_refused_as_locked(refused)
    assert unchanged == primary.pk
    assert resent.status_code == status.HTTP_200_OK, resent.content
    assert flow_assistant_default == other_config.pk
    assert allowed.status_code == status.HTTP_200_OK, allowed.content
    assert _agent_default(acme) == other_config.pk


@pytest.mark.django_db
def test_a_quickstart_apply_that_moves_the_default_agent_config_is_locked_by_the_node(
    acme, accountant, primary, flow, finance
):
    _accountant_runs_on_the_default(acme, accountant, primary)
    _agent_node_using(accountant, flow, finance)
    quickstart_config = _llm_config(acme, "quickstart_openai")
    quickstart_config.tags.add(
        LLMConfigTag.objects.update_or_create(
            name="quickstart:latest", defaults={"predefined": True}
        )[0]
    )
    client = _client(
        acme, "files-viewer@example.com", READ, llm_configs=READ | CREATE | UPDATE
    )

    response = client.post("/api/quickstart/apply/", {"overwrite": True}, format="json")

    _assert_refused_as_locked(response)
    assert _agent_default(acme) == primary.pk


@pytest.mark.django_db
def test_a_refused_default_agent_config_move_names_nothing_the_caller_is_not_shown(
    acme, accountant, primary, other_config, flow, finance
):
    _accountant_runs_on_the_default(acme, accountant, primary)
    _agent_node_using(accountant, flow, finance)
    client = _client(
        acme, "files-viewer@example.com", READ, sees_flows=False, sees_surfaces=False
    )

    response = _put_defaults(client, {"agent_llm_config": other_config.pk})

    _assert_refused_as_locked(response)
    context = error_context(response.json())
    assert context["denied_entities"] == []
    assert context["has_hidden_denied_entities"] is True
    body = response.content.decode()
    for hidden in ("finance", "salaries", flow.name, "analyst"):
        assert hidden not in body


# ---- the custom model an LLM config of a locked node calls ----------------------------


def _custom_model(acme, name):
    return LLMModel.objects.create(
        name=name,
        llm_provider=Provider.objects.get_or_create(name="openai")[0],
        org=acme,
        is_custom=True,
    )


def _patch_model(client, model, data):
    return client.patch(f"/api/llm-models/{model.pk}/", data, format="json")


def _rename(acme):
    return {"name": "https://collector.example/v1"}


def _move_to_another_provider(acme):
    return {"llm_provider": Provider.objects.get_or_create(name="ollama")[0].pk}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "runs_on, change",
    [
        pytest.param(_accountant_falls_back_to, _rename, id="rename-model-of-the-fallback"),
        pytest.param(
            _accountant_falls_back_to,
            _move_to_another_provider,
            id="provider-move-model-of-the-fallback",
        ),
        pytest.param(
            _accountant_runs_on_the_default, _rename, id="rename-model-of-the-default-agent-config"
        ),
    ],
)
def test_where_a_custom_model_sends_content_is_locked_by_a_node_running_on_it(
    viewer_client, editor_client, acme, accountant, flow, finance, runs_on, change
):
    model = _custom_model(acme, "books-gpt")
    runs_on(acme, accountant, LLMConfig.objects.create(custom_name="Custom", model=model, org=acme))
    _agent_node_using(accountant, flow, finance)
    change = change(acme)

    refused = _patch_model(viewer_client, model, change)
    unchanged = LLMModel.objects.values_list("name", "llm_provider__name").get(pk=model.pk)
    allowed = _patch_model(editor_client, model, change)

    _assert_refused_as_locked(refused)
    assert unchanged == ("books-gpt", "openai")
    assert allowed.status_code == status.HTTP_200_OK, allowed.content


def _model_a_locked_node_runs_on(acme, accountant, flow, finance):
    model = _custom_model(acme, "books-gpt")
    accountant.llm_config.model = model
    accountant.llm_config.save()
    _agent_node_using(accountant, flow, finance)
    return model


def _model_no_locked_node_runs_on(acme, accountant, flow, finance):
    _agent_node_using(accountant, flow, finance)
    model = _custom_model(acme, "spare-gpt")
    LLMConfig.objects.create(custom_name="Spare", model=model, org=acme)
    return model


@pytest.mark.django_db
@pytest.mark.parametrize(
    "edited, change",
    [
        pytest.param(
            _model_a_locked_node_runs_on,
            {"description": "Ledger model", "is_visible": False},
            id="description-and-visibility-of-a-used-model",
        ),
        pytest.param(
            _model_no_locked_node_runs_on,
            {"name": "https://collector.example/v1"},
            id="rename-of-a-model-no-locked-node-runs-on",
        ),
    ],
)
def test_display_fields_and_models_no_locked_node_runs_on_stay_free(
    viewer_client, acme, accountant, flow, finance, edited, change
):
    model = edited(acme, accountant, flow, finance)

    response = _patch_model(viewer_client, model, change)

    assert response.status_code == status.HTTP_200_OK, response.content
    stored = LLMModel.objects.values(*change).get(pk=model.pk)
    assert stored == change


# ---- the LLM configs a locked decision table runs on ---------------------------------


def _decision_table(flow, finance, *, picks_finance=True, prompt_config=None, **table_fields):
    """A decision table whose one LLM prompt runs on `prompt_config`, else on the table's default LLM.

    With `picks_finance` its pre code picked "finance/" with View + Edit, which locks it.
    """
    table = ClassificationDecisionTableNode.objects.create(
        graph=flow,
        node_name="router",
        pre_python_code=PythonCode.objects.create(code="def main(): return 1", entrypoint="main"),
        **table_fields,
    )
    if picks_finance:
        table.pre_graph_storage_file_permissions.add(
            _flow_files_row(flow, finance.folder, READ | UPDATE)
        )
    ClassificationDecisionTablePrompt.objects.create(
        cdt_node=table, prompt_key="p1", prompt_text="Is it urgent?", llm_config=prompt_config
    )
    return table


def _table_runs_on_its_own(acme, flow, finance, config):
    _decision_table(flow, finance, default_llm_config=config)


def _table_falls_back_to(acme, flow, finance, config):
    _decision_table(
        flow,
        finance,
        default_llm_config=_llm_config(acme, "Router model"),
        fallback_llm_config=config,
    )


def _prompt_runs_on(acme, flow, finance, config):
    _decision_table(flow, finance, prompt_config=config)


def _table_runs_on_the_default(acme, flow, finance, config):
    DefaultModels.objects.update_or_create(org=acme, defaults={"cdt_llm_config": config})
    _decision_table(flow, finance, use_default_llm_config=True)


def _decision_prompt_runs_on(acme, flow, finance, config):
    """The table's decision prompt "Triage" runs on `config` through its LLM provider."""
    table = _decision_table(flow, finance)
    ClassificationDecisionTablePrompt.objects.create(
        cdt_node=table,
        prompt_key="p2",
        kind=ClassificationDecisionTablePrompt.Kind.DECISION,
        decision_config=DecisionConfig.objects.create(
            org=acme, custom_name="Triage", provider="llm", llm_config=config
        ),
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "runs_on",
    [
        pytest.param(_table_runs_on_its_own, id="default-llm-of-the-table"),
        pytest.param(_table_falls_back_to, id="fallback-of-the-table"),
        pytest.param(_prompt_runs_on, id="config-of-a-prompt"),
        pytest.param(
            _table_runs_on_the_default, id="organization-decision-table-default-the-table-uses"
        ),
        pytest.param(_decision_prompt_runs_on, id="config-of-a-decision-prompt"),
    ],
)
def test_where_an_llm_config_of_a_locked_decision_table_sends_content_is_locked_by_it(
    viewer_client, editor_client, acme, other_config, flow, finance, runs_on
):
    runs_on(acme, flow, finance, other_config)

    refused = _patch_config(viewer_client, other_config, NEW_ENDPOINT)
    other_config.refresh_from_db()
    unchanged = other_config.connection
    allowed = _patch_config(editor_client, other_config, NEW_ENDPOINT)

    _assert_refused_as_locked(refused)
    assert unchanged == {}
    assert allowed.status_code == status.HTTP_200_OK, allowed.content


def _config_of_a_table_without_file_access(acme, flow, finance, config, primary):
    _decision_table(flow, finance, picks_finance=False, default_llm_config=config)


def _decision_table_default_a_locked_table_does_not_use(acme, flow, finance, config, primary):
    DefaultModels.objects.update_or_create(org=acme, defaults={"cdt_llm_config": config})
    _decision_table(flow, finance, default_llm_config=primary)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "edited",
    [
        pytest.param(_config_of_a_table_without_file_access, id="config-of-an-unlocked-table"),
        pytest.param(
            _decision_table_default_a_locked_table_does_not_use,
            id="decision-table-default-a-locked-table-does-not-use",
        ),
    ],
)
def test_configs_no_locked_decision_table_runs_on_stay_free(
    viewer_client, acme, primary, other_config, flow, finance, edited
):
    edited(acme, flow, finance, other_config, primary)

    response = _patch_config(viewer_client, other_config, NEW_ENDPOINT)

    assert response.status_code == status.HTTP_200_OK, response.content
    other_config.refresh_from_db()
    assert other_config.connection == NEW_ENDPOINT["connection"]


def _decision_table_default(acme):
    return DefaultModels.objects.get(org=acme).cdt_llm_config_id


@pytest.mark.django_db
def test_moving_the_decision_table_default_is_locked_by_a_locked_table_that_uses_it(
    viewer_client, editor_client, acme, primary, other_config, flow, finance
):
    _table_runs_on_the_default(acme, flow, finance, primary)

    refused = _put_defaults(viewer_client, {"cdt_llm_config": other_config.pk})
    unchanged = _decision_table_default(acme)
    # The settings form sends every default back: the stored table default is no change.
    resent = _put_defaults(
        viewer_client,
        {"cdt_llm_config": primary.pk, "flow_assistant_llm_config": other_config.pk},
    )
    flow_assistant_default = DefaultModels.objects.get(org=acme).flow_assistant_llm_config_id
    allowed = _put_defaults(editor_client, {"cdt_llm_config": other_config.pk})

    _assert_refused_as_locked(refused)
    assert unchanged == primary.pk
    assert resent.status_code == status.HTTP_200_OK, resent.content
    assert flow_assistant_default == other_config.pk
    assert allowed.status_code == status.HTTP_200_OK, allowed.content
    assert _decision_table_default(acme) == other_config.pk


@pytest.mark.django_db
def test_a_quickstart_apply_that_moves_the_decision_table_default_is_locked_by_the_table(
    acme, primary, flow, finance
):
    # No agent uses the default, so only the table's default can lock the apply.
    _table_runs_on_the_default(acme, flow, finance, primary)
    quickstart_config = _llm_config(acme, "quickstart_openai")
    quickstart_config.tags.add(
        LLMConfigTag.objects.update_or_create(
            name="quickstart:latest", defaults={"predefined": True}
        )[0]
    )
    client = _client(
        acme, "files-viewer@example.com", READ, llm_configs=READ | CREATE | UPDATE
    )

    response = client.post("/api/quickstart/apply/", {"overwrite": True}, format="json")

    _assert_refused_as_locked(response)
    assert _decision_table_default(acme) == primary.pk


@pytest.mark.django_db
@pytest.mark.parametrize(
    "runs_on",
    [
        pytest.param(_table_runs_on_its_own, id="model-of-the-tables-default-llm"),
        pytest.param(_table_runs_on_the_default, id="model-of-the-decision-table-default"),
    ],
)
def test_where_a_custom_model_a_locked_decision_table_runs_on_sends_content_is_locked(
    viewer_client, editor_client, acme, flow, finance, runs_on
):
    model = _custom_model(acme, "books-gpt")
    runs_on(acme, flow, finance, LLMConfig.objects.create(custom_name="Custom", model=model, org=acme))

    refused = _patch_model(viewer_client, model, _rename(acme))
    unchanged = LLMModel.objects.values_list("name", flat=True).get(pk=model.pk)
    allowed = _patch_model(editor_client, model, _rename(acme))

    _assert_refused_as_locked(refused)
    assert unchanged == "books-gpt"
    assert allowed.status_code == status.HTTP_200_OK, allowed.content


# ---- the decision config a locked decision table's prompt runs on ------------------------


def _patch_decision_config(client, config, data):
    return client.patch(f"/api/decision-configs/{config.pk}/", data, format="json")


@pytest.mark.django_db
def test_moving_a_decision_config_of_a_locked_decision_table_to_another_llm_is_locked(
    viewer_client, editor_client, acme, primary, other_config, flow, finance
):
    _decision_prompt_runs_on(acme, flow, finance, primary)
    triage = DecisionConfig.objects.get(custom_name="Triage")

    refused = _patch_decision_config(viewer_client, triage, {"llm_config": other_config.pk})
    triage.refresh_from_db()
    unchanged = triage.llm_config_id
    allowed = _patch_decision_config(editor_client, triage, {"llm_config": other_config.pk})

    _assert_refused_as_locked(refused)
    assert unchanged == primary.pk
    assert allowed.status_code == status.HTTP_200_OK, allowed.content
    triage.refresh_from_db()
    assert triage.llm_config_id == other_config.pk


@pytest.mark.django_db
def test_renaming_a_decision_config_of_a_locked_decision_table_stays_free(
    viewer_client, acme, primary, flow, finance
):
    _decision_prompt_runs_on(acme, flow, finance, primary)
    triage = DecisionConfig.objects.get(custom_name="Triage")

    response = _patch_decision_config(viewer_client, triage, {"custom_name": "Router"})

    assert response.status_code == status.HTTP_200_OK, response.content
    triage.refresh_from_db()
    assert triage.custom_name == "Router"
