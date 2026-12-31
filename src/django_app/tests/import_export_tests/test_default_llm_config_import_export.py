"""An agent's or a Classification Decision Table's "Use Default Config" through export,
import and copy-paste.

An export written for an organization carries, for every entity on the default, the
model configuration that was its organization's default of the entity's role. On import:

- the target organization has a default of that role: the entity stays on the default
  and the carried configuration is not created;
- it has none: the entity owns a copy of the carried configuration, flag off;
- nothing was carried (the source had no default either): the entity stays on the default.

A file without the option (written before it existed) imports with the configuration it
names, as it always did.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from agents.models import AgentDefinition
from ai_models.models import DefaultModels, LLMConfig, LLMModel
from tables.graph_versioning.manager import GraphVersioningManager
from import_export.enums import EntityType
from tables.node_types import NodeType
from import_export.registry import entity_registry
from tables.import_export.services.partial_export_service import (
    GraphPartialExportService,
    NodeRef,
)
from tables.models import Graph, Secret
from tables.models.graph_models import ClassificationDecisionTableNode
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file
from tests.rbac_cross_org_fixtures import (  # noqa: F401
    acme,
    admin_acme,
    client_as,
    member_only,
    role_member,
    role_org_admin,
)

CARRIED_KEY = "source_default_llm_config"


def _give_defaults(org, model, name):
    """Make a config of `org` its agent and Classification Decision Table default."""
    config = LLMConfig.objects.create(custom_name=name, model=model, org=org)
    DefaultModels.objects.create(org=org, agent_llm_config=config, cdt_llm_config=config)
    return config


@pytest.fixture
def source_default(gpt_35_llm, default_org):
    """The exporting organization's default, on another model than the agent's fallback."""
    return _give_defaults(default_org, gpt_35_llm, "source org default")


@pytest.fixture
def agent_on_the_default(exportable_agent_definition, default_org):
    exportable_agent_definition.fallback_llm_config = LLMConfig.objects.create(
        custom_name="fallback config",
        model=exportable_agent_definition.llm_config.model,
        org=default_org,
    )
    exportable_agent_definition.llm_config = None
    exportable_agent_definition.use_default_llm_config = True
    exportable_agent_definition.save()
    return exportable_agent_definition


@pytest.fixture
def acme_client(client_as, admin_acme, acme):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


def _export(export_service, entity_type, entity_id, org):
    return export_service.export_entities(
        entity_type, [entity_id], org_id=org.id, policy=UNRESTRICTED_EXPORT_POLICY
    ).data


def _partial_export(node):
    """Copy one node, as copy-paste in the flow editor does."""
    result = GraphPartialExportService(entity_registry).export(
        [NodeRef(entity_type=EntityType.CLASSIFICATION_DECISION_TABLE_NODE, node_id=node.id)],
        org_id=node.graph.org_id,
        policy=UNRESTRICTED_EXPORT_POLICY,
    )
    assert not result.has_errors, result.errors
    return result.data


def _import(client, route, data, *args):
    return client.post(
        reverse(route, args=args),
        {"file": data_to_json_file(data=data, filename="export.json")},
        format="multipart",
    )


def _import_agent(client, data):
    response = _import(client, "agentdefinition-import-entity", data)
    assert response.status_code == status.HTTP_200_OK, response.content
    return response


def _config_names(org):
    return set(LLMConfig.objects.filter(org=org).values_list("custom_name", flat=True))


def _model_choice(entity, own_config_field):
    """`(use_default_llm_config, own config name, its model, its organization's name)`."""
    return _choice(entity.use_default_llm_config, getattr(entity, own_config_field))


def _pasted_model_choice(response):
    """`_model_choice` of the one table a paste returns; a paste does not save its nodes."""
    [table] = response.data["content"]["classification_decision_table_node_list"]
    own_config = LLMConfig.objects.filter(id=table["default_llm_config"]).first()
    return _choice(table["use_default_llm_config"], own_config)


def _choice(use_default_llm_config, own_config):
    if own_config is None:
        return (use_default_llm_config, None, None, None)
    return (
        use_default_llm_config,
        own_config.custom_name,
        own_config.model.name,
        own_config.org.name,
    )


# ──────────────────────────────────────────
# Agents
# ──────────────────────────────────────────


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("target_has_default", "expected", "expected_configs"),
    [
        pytest.param(
            True,
            (True, None, None, None),
            {"acme default", "fallback config"},
            id="target-has-a-default",
        ),
        pytest.param(
            False,
            (False, "source org default", "gpt-3.5-turbo", "Acme-xorg"),
            {"source org default", "fallback config"},
            id="target-has-no-default",
        ),
    ],
)
def test_an_agent_on_the_default_stays_on_it_or_owns_the_carried_config(
    agent_on_the_default,
    source_default,
    export_service,
    acme_client,
    acme,
    gpt_4o_llm,
    target_has_default,
    expected,
    expected_configs,
):
    if target_has_default:
        _give_defaults(acme, gpt_4o_llm, "acme default")
    data = _export(
        export_service, EntityType.AGENT_DEFINITION, agent_on_the_default.id, agent_on_the_default.org
    )

    _import_agent(acme_client, data)

    imported = AgentDefinition.objects.get(org=acme)
    assert _model_choice(imported, "llm_config") == expected
    assert (imported.fallback_llm_config.custom_name, imported.fallback_llm_config.org_id) == (
        "fallback config",
        acme.id,
    )
    assert _config_names(acme) == expected_configs


@pytest.mark.django_db
def test_a_binned_target_default_counts_as_none_and_the_carried_config_is_used(
    agent_on_the_default, source_default, export_service, acme_client, acme, gpt_4o_llm
):
    target_default = _give_defaults(acme, gpt_4o_llm, "acme default")
    target_default_id = target_default.pk
    target_default.delete()
    # The organization keeps the link; it just does not count as a default.
    assert DefaultModels.objects.get(org=acme).agent_llm_config_id == target_default_id
    data = _export(
        export_service, EntityType.AGENT_DEFINITION, agent_on_the_default.id, agent_on_the_default.org
    )

    _import_agent(acme_client, data)

    imported = AgentDefinition.objects.get(org=acme)
    assert _model_choice(imported, "llm_config") == (
        False,
        "source org default",
        "gpt-3.5-turbo",
        "Acme-xorg",
    )


@pytest.mark.django_db
def test_an_agent_carrying_no_config_stays_on_the_default_in_an_org_without_one(
    agent_on_the_default, export_service, acme_client, acme
):
    """The exporting organization had no default either, so the file carries none."""
    data = _export(
        export_service, EntityType.AGENT_DEFINITION, agent_on_the_default.id, agent_on_the_default.org
    )

    _import_agent(acme_client, data)

    imported = AgentDefinition.objects.select_related("fallback_llm_config").get(org=acme)
    assert (
        imported.use_default_llm_config,
        imported.llm_config_id,
        imported.fallback_llm_config.org_id,
        imported.fallback_llm_config.custom_name,
    ) == (True, None, acme.id, "fallback config")


@pytest.mark.django_db
def test_reimporting_a_flow_into_an_org_without_a_default_reuses_its_agent_and_config(
    agent_on_the_default,
    exportable_graph_with_agent_node,
    source_default,
    export_service,
    acme_client,
    acme,
):
    """The flow is created anew each time; the agent it runs and the config the agent
    took over are reused."""
    graph = exportable_graph_with_agent_node
    data = _export(export_service, EntityType.GRAPH, graph.id, graph.org)

    for _ in range(2):
        response = _import(acme_client, "graphs-import-entity", data)
        assert response.status_code == status.HTTP_200_OK, response.content

    imported = AgentDefinition.objects.select_related("llm_config").get(org=acme)
    assert (imported.use_default_llm_config, imported.llm_config.custom_name) == (
        False,
        "source org default",
    )
    assert _config_names(acme) == {"source org default", "fallback config"}


@pytest.mark.django_db
def test_a_file_without_the_option_imports_with_its_own_config(
    exportable_agent_definition, export_service, acme_client, acme, gpt_35_llm
):
    """A version 6 file predates "Use Default Config": the importing organization's
    default does not replace the configuration the file names."""
    _give_defaults(acme, gpt_35_llm, "acme default")
    data = _export(
        export_service,
        EntityType.AGENT_DEFINITION,
        exportable_agent_definition.id,
        exportable_agent_definition.org,
    )
    data["version"] = 6
    for agent in data[EntityType.AGENT_DEFINITION]:
        del agent["use_default_llm_config"]

    _import_agent(acme_client, data)

    imported = AgentDefinition.objects.get(org=acme)
    assert _model_choice(imported, "llm_config") == (False, "MyGPT-4o", "gpt-4o", "Acme-xorg")


@pytest.mark.django_db
@pytest.mark.parametrize("malformed", [{}, []], ids=["object", "list"])
def test_a_carried_config_that_is_not_an_id_is_refused(
    agent_on_the_default, source_default, export_service, acme_client, acme, malformed
):
    data = _export(
        export_service, EntityType.AGENT_DEFINITION, agent_on_the_default.id, agent_on_the_default.org
    )
    data[EntityType.AGENT_DEFINITION][0][CARRIED_KEY] = malformed

    response = _import(acme_client, "agentdefinition-import-entity", data)

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert "source_default_llm_config must not be an object or a list" in response.content.decode()
    assert not AgentDefinition.objects.filter(org=acme).exists()


@pytest.mark.django_db
def test_a_carried_id_that_is_not_a_config_of_the_file_is_never_bound(
    agent_on_the_default, source_default, export_service, acme_client, acme, gpt_35_llm
):
    """The id names a real config of the importing organization, but not one the file
    carries: nothing counts as carried, so the agent stays on the default."""
    database_only_config = LLMConfig.objects.create(
        custom_name="acme private config", model=gpt_35_llm, org=acme
    )
    data = _export(
        export_service, EntityType.AGENT_DEFINITION, agent_on_the_default.id, agent_on_the_default.org
    )
    data[EntityType.AGENT_DEFINITION][0][CARRIED_KEY] = database_only_config.id

    _import_agent(acme_client, data)

    imported = AgentDefinition.objects.get(org=acme)
    assert (imported.use_default_llm_config, imported.llm_config_id) == (True, None)


@pytest.mark.django_db
def test_the_export_carries_the_default_a_flagged_agent_runs_on(
    agent_on_the_default, source_default, export_service
):
    data = _export(
        export_service, EntityType.AGENT_DEFINITION, agent_on_the_default.id, agent_on_the_default.org
    )

    carried_id = data[EntityType.AGENT_DEFINITION][0][CARRIED_KEY]
    carried_entries = [
        entry for entry in data[EntityType.LLM_CONFIG] if entry["id"] == carried_id
    ]
    assert [entry["custom_name"] for entry in carried_entries] == ["source org default"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("fallback", "expected_configs", "expected_custom_models"),
    [
        pytest.param(
            "the carried config",
            {"acme default", "source org default"},
            {"source custom model"},
            id="fallback-is-the-carried-config",
        ),
        pytest.param(
            "another config on its model",
            {"acme default", "fallback config"},
            {"source custom model"},
            id="fallback-shares-its-model",
        ),
        pytest.param(
            "another config on another model",
            {"acme default", "fallback config"},
            set(),
            id="fallback-on-another-model",
        ),
    ],
)
def test_into_an_org_with_a_default_a_carried_config_is_left_out_only_when_unused(
    agent_on_the_default,
    export_service,
    acme_client,
    acme,
    default_org,
    openai_provider,
    gpt_4o_llm,
    fallback,
    expected_configs,
    expected_custom_models,
):
    """The carried config, and its custom model, are imported when something else in the
    file still uses them, and left out otherwise."""
    custom_model = LLMModel.objects.create(
        name="source custom model", llm_provider=openai_provider, is_custom=True, org=default_org
    )
    carried = _give_defaults(default_org, custom_model, "source org default")
    if fallback == "the carried config":
        agent_on_the_default.fallback_llm_config = carried
        agent_on_the_default.save()
    elif fallback == "another config on its model":
        agent_on_the_default.fallback_llm_config.model = custom_model
        agent_on_the_default.fallback_llm_config.save()
    _give_defaults(acme, gpt_4o_llm, "acme default")
    data = _export(
        export_service, EntityType.AGENT_DEFINITION, agent_on_the_default.id, agent_on_the_default.org
    )

    _import_agent(acme_client, data)

    imported = AgentDefinition.objects.get(org=acme)
    assert (imported.use_default_llm_config, imported.llm_config_id) == (True, None)
    assert _config_names(acme) == expected_configs
    assert (
        set(LLMModel.objects.filter(org=acme, is_custom=True).values_list("name", flat=True))
        == expected_custom_models
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("target_has_default", "expected_items"),
    [
        pytest.param(True, [("fallback config", 1)], id="target-has-a-default"),
        pytest.param(
            False,
            [("source org default", 0), ("fallback config", 1)],
            id="target-has-no-default",
        ),
    ],
)
def test_the_import_preview_leaves_out_a_carried_config_the_import_leaves_out(
    agent_on_the_default,
    source_default,
    export_service,
    acme_client,
    acme,
    gpt_4o_llm,
    target_has_default,
    expected_items,
):
    """Later configs keep their position in the file, which the review dialog matches
    its rows by."""
    gateway = {"base_url": "https://gateway.example.com/v1"}
    LLMConfig.objects.filter(
        id__in=[source_default.id, agent_on_the_default.fallback_llm_config_id]
    ).update(connection=gateway)
    if target_has_default:
        _give_defaults(acme, gpt_4o_llm, "acme default")
    data = _export(
        export_service, EntityType.AGENT_DEFINITION, agent_on_the_default.id, agent_on_the_default.org
    )
    # The carried config first, so the fallback's position depends on it being kept.
    data[EntityType.LLM_CONFIG].sort(key=lambda entry: entry["custom_name"] != "source org default")

    response = _import(acme_client, "agentdefinition-inspect-import", data)

    assert response.status_code == status.HTTP_200_OK, response.content
    config_items = [
        (item["name"], item["file_index"])
        for item in response.json()["review_items"]
        if item["kind"] == "llm_config"
    ]
    assert config_items == expected_items


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("target_has_default", "expected_names"),
    [
        pytest.param(True, ["FALLBACK_KEY"], id="target-has-a-default"),
        pytest.param(False, ["CARRIED_KEY", "FALLBACK_KEY"], id="target-has-no-default"),
    ],
)
def test_the_secret_a_carried_config_names_counts_only_when_the_import_keeps_the_config(
    agent_on_the_default,
    source_default,
    export_service,
    acme_client,
    acme,
    gpt_4o_llm,
    target_has_default,
    expected_names,
):
    """The preview tells which secrets the import will create, and the import creates those."""
    for config, name in (
        (source_default, "CARRIED_KEY"),
        (agent_on_the_default.fallback_llm_config, "FALLBACK_KEY"),
    ):
        config.extra_headers = {"Authorization": f"Bearer epicstaff_secret({name})"}
        config.save(update_fields=["extra_headers"])
    if target_has_default:
        _give_defaults(acme, gpt_4o_llm, "acme default")
    data = _export(
        export_service, EntityType.AGENT_DEFINITION, agent_on_the_default.id, agent_on_the_default.org
    )

    inspected = _import(acme_client, "agentdefinition-inspect-import", data)
    _import_agent(acme_client, data)

    assert inspected.status_code == status.HTTP_200_OK, inspected.content
    assert inspected.json()["secret_outcomes"] == dict.fromkeys(expected_names, "created")
    placeholders = Secret.objects.filter(org=acme, is_placeholder=True)
    assert sorted(placeholders.values_list("name", flat=True)) == expected_names


# ──────────────────────────────────────────
# Classification Decision Table nodes
# ──────────────────────────────────────────


@pytest.fixture
def flow_with_table_on_the_default(default_org):
    graph = Graph.objects.create(name="table-on-default", org=default_org)
    node = ClassificationDecisionTableNode.objects.create(
        graph=graph, node_name="router", use_default_llm_config=True
    )
    return graph, node


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("target_has_default", "expected", "expected_configs"),
    [
        pytest.param(
            True, (True, None, None, None), {"acme default"}, id="target-has-a-default"
        ),
        pytest.param(
            False,
            (False, "source org default", "gpt-3.5-turbo", "Acme-xorg"),
            {"source org default"},
            id="target-has-no-default",
        ),
    ],
)
def test_a_table_in_an_imported_flow_stays_on_the_default_or_owns_the_carried_config(
    flow_with_table_on_the_default,
    source_default,
    export_service,
    acme_client,
    acme,
    gpt_4o_llm,
    target_has_default,
    expected,
    expected_configs,
):
    if target_has_default:
        _give_defaults(acme, gpt_4o_llm, "acme default")
    graph, _ = flow_with_table_on_the_default
    data = _export(export_service, EntityType.GRAPH, graph.id, graph.org)

    response = _import(acme_client, "graphs-import-entity", data)

    assert response.status_code == status.HTTP_200_OK, response.content
    imported = ClassificationDecisionTableNode.objects.get(graph__org=acme)
    assert _model_choice(imported, "default_llm_config") == expected
    assert _config_names(acme) == expected_configs


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("target_has_default", "expected", "expected_configs"),
    [
        pytest.param(
            True, (True, None, None, None), {"acme default"}, id="target-has-a-default"
        ),
        pytest.param(
            False,
            (False, "source org default", "gpt-3.5-turbo", "Acme-xorg"),
            {"source org default"},
            id="target-has-no-default",
        ),
    ],
)
def test_a_pasted_table_stays_on_the_default_or_owns_the_carried_config(
    flow_with_table_on_the_default,
    source_default,
    acme_client,
    acme,
    gpt_4o_llm,
    target_has_default,
    expected,
    expected_configs,
):
    if target_has_default:
        _give_defaults(acme, gpt_4o_llm, "acme default")
    _, node = flow_with_table_on_the_default
    node_file = _partial_export(node)
    target = Graph.objects.create(name="paste target", org=acme)

    response = _import(acme_client, "graphs-partial-import", node_file, target.id)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _pasted_model_choice(response) == expected
    assert _config_names(acme) == expected_configs


@pytest.mark.django_db
def test_a_member_imports_and_pastes_entities_on_the_default_into_an_org_with_one(
    flow_with_table_on_the_default,
    source_default,
    export_service,
    client_as,
    member_only,
    acme,
    gpt_4o_llm,
):
    """A Member may only read model configurations. The carried one is left out where the
    organization's default replaces it, so the Member's import and paste need no more."""
    _give_defaults(acme, gpt_4o_llm, "acme default")
    agent = AgentDefinition.objects.create(
        org=source_default.org, name="agent on the default", use_default_llm_config=True
    )
    _, node = flow_with_table_on_the_default
    agent_file = _export(export_service, EntityType.AGENT_DEFINITION, agent.id, agent.org)
    node_file = _partial_export(node)
    target = Graph.objects.create(name="paste target", org=acme)
    client = client_as(member_only)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    agent_response = _import(client, "agentdefinition-import-entity", agent_file)
    paste_response = _import(client, "graphs-partial-import", node_file, target.id)

    assert (agent_response.status_code, paste_response.status_code) == (
        status.HTTP_200_OK,
        status.HTTP_200_OK,
    ), (agent_response.content, paste_response.content)
    imported_agent = AgentDefinition.objects.get(org=acme)
    assert (
        _model_choice(imported_agent, "llm_config"),
        _pasted_model_choice(paste_response),
    ) == ((True, None, None, None), (True, None, None, None))
    assert _config_names(acme) == {"acme default"}


@pytest.mark.django_db
def test_a_flow_version_snapshot_does_not_carry_the_default(
    flow_with_table_on_the_default, source_default
):
    graph, _ = flow_with_table_on_the_default

    snapshot = GraphVersioningManager().create_snapshot(graph)

    tables = [
        node
        for node in snapshot["nodes"]
        if node["node_type"] == NodeType.CLASSIFICATION_DECISION_TABLE_NODE
    ]
    assert [(node["use_default_llm_config"], CARRIED_KEY in node) for node in tables] == [
        (True, False)
    ]
