"""An import makes sure that every secret a marker of its file names exists.

A marker (`epicstaff_secret(<name>)` in a model config's headers or connection, or in the
settings a surface gives a Python tool) is text and stays as the file has it, so nothing is
linked. The name is decided as one Python code declares: the importing organization's live
secret is used, a missing one gets a placeholder when the importer may create secrets, and
otherwise a new entity holding it is refused and a reused one's name is reported. The review
tells what becomes of each name before anything is written.

Who may import such a file is tested in `test_config_marker_import_secret_use.py`; here
only which entries of a file count for that check.
"""

import json
import zipfile

import pytest
from django.urls import reverse

from agents.models import AgentInlineSurfacePythonTool
from ai_models.models import DefaultModels, LLMConfig, Provider
from import_export.archive import ENVELOPE_MEMBER
from import_export.enums import EntityType
from import_export.services.import_export_service import check_job_archive
from rbac.models.enums import ResourceType
from tables.exceptions import CodeWithSecretsRequiresSecretsUsePermissionError
from tables.models import Graph, Secret
from tests.api_tests.graph_version_api_fixtures import save_version
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.import_export_tests.secret_marker_sites import (  # noqa: F401  -- fixtures
    AGENT_NODE_SITE,
    HEADERS,
    LLM_HEADERS_SITE,
    MARKED_NAME,
    OWNED_SURFACE_SITE,
    SECRETS_READ_CREATE,
    SECRETS_USE,
    SECRETS_USE_CREATE,
    SHARED_SURFACE_SITE,
    TOOL_SETTINGS,
    agent_node,
    copied_nodes_file,
    create_secret,
    export_flow,
    import_flow,
    inspect_flow,
    marker_importer,
    paste_nodes,
    row_counts,
    secret_entry,
    site,
)
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db


def _missing(site, reason: str) -> dict:
    return {
        "entity_type": site.entity_type,
        "name": site.owner_name,
        "field": site.field,
        "secret_name": MARKED_NAME,
        "reason": reason,
    }


@pytest.fixture
def upload_import_job(acme, tmp_path):
    """Run the check of an import job's upload to Acme by the user of `client`."""

    def _upload(client, export_data: dict) -> None:
        archive_path = tmp_path / "import.zip"
        with zipfile.ZipFile(archive_path, "w") as archive:
            archive.writestr(ENVELOPE_MEMBER, json.dumps(export_data))
        check_job_archive(
            str(archive_path),
            main_entity=EntityType.GRAPH,
            user=client.user,
            org_id=acme.id,
        )

    return _upload


# ── import ───────────────────────────────────────────────────────────────────


def test_a_marker_naming_a_missing_secret_gets_a_placeholder_and_keeps_its_text(
    site, marker_importer, acme, beta
):
    export_data = site.file(beta)

    response = import_flow(marker_importer(SECRETS_USE_CREATE), export_data)

    assert response.status_code == 200, response.content
    [placeholder] = Secret.objects.filter(name=MARKED_NAME)
    assert (placeholder.org_id, placeholder.is_placeholder) == (acme.id, True)
    assert response.data["Secret"] == secret_entry(created=[placeholder])
    assert response.data["missing_secrets"] == []
    assert site.stored(acme) == site.marked_value


def test_a_marker_naming_a_live_secret_reuses_it(marker_importer, acme, beta):
    live = create_secret(acme)
    export_data = LLM_HEADERS_SITE.file(beta)

    response = import_flow(marker_importer(SECRETS_USE_CREATE), export_data)

    assert response.status_code == 200, response.content
    assert response.data["Secret"] == secret_entry(reused=[live])
    assert response.data["missing_secrets"] == []
    assert list(Secret.objects.filter(name=MARKED_NAME)) == [live]


def test_a_secret_of_another_organization_does_not_count(marker_importer, acme, beta):
    create_secret(beta)
    export_data = LLM_HEADERS_SITE.file(beta)

    response = import_flow(marker_importer(SECRETS_USE_CREATE), export_data)

    assert response.status_code == 200, response.content
    placeholder = Secret.objects.get(org=acme, name=MARKED_NAME)
    assert placeholder.is_placeholder is True
    assert response.data["Secret"] == secret_entry(created=[placeholder])


def test_a_name_only_a_binned_secret_holds_gets_a_new_placeholder(marker_importer, acme, beta):
    binned = create_secret(acme)
    binned.delete()
    binned_row = Secret.all_objects.filter(pk=binned.pk).values().get()
    export_data = LLM_HEADERS_SITE.file(beta)

    response = import_flow(marker_importer(SECRETS_USE_CREATE), export_data)

    assert response.status_code == 200, response.content
    placeholder = Secret.objects.get(org=acme, name=MARKED_NAME)
    assert placeholder.pk != binned.pk
    assert placeholder.is_placeholder is True
    assert response.data["Secret"] == secret_entry(created=[placeholder])
    assert Secret.all_objects.filter(pk=binned.pk).values().get() == binned_row


def test_without_create_a_new_entity_naming_a_missing_secret_is_refused_and_writes_nothing(
    site, marker_importer, beta
):
    """As the entity's own write is: a hidden secret's name must be answered like a missing one."""
    export_data = site.file(beta)
    client = marker_importer(SECRETS_USE)
    before = row_counts()

    response = import_flow(client, export_data)

    assert response.status_code == 400, response.content
    assert row_counts() == before


def test_without_create_the_missing_name_of_a_reused_entity_is_reported_with_its_place(
    marker_importer, acme
):
    export_data = LLM_HEADERS_SITE.file(acme)

    response = import_flow(marker_importer(SECRETS_USE), export_data)

    assert response.status_code == 200, response.content
    assert response.data["missing_secrets"] == [_missing(LLM_HEADERS_SITE, "not_found")]
    assert "Secret" not in response.data
    assert not Secret.all_objects.filter(name=MARKED_NAME).exists()


@pytest.mark.parametrize(
    ("reused_site", "reused_type"),
    [
        pytest.param(LLM_HEADERS_SITE, EntityType.LLM_CONFIG, id="config"),
        pytest.param(SHARED_SURFACE_SITE, EntityType.SURFACE, id="shared-surface"),
        pytest.param(OWNED_SURFACE_SITE, EntityType.AGENT_DEFINITION, id="agent-owning-a-surface"),
    ],
)
def test_a_reused_entity_s_marker_gets_a_placeholder_too_and_the_review_says_so(
    marker_importer, acme, reused_site, reused_type
):
    """It holds the same marker text, so it needs the secret as much as a created one."""
    export_data = reused_site.file(acme)
    client = marker_importer(SECRETS_USE_CREATE)

    inspected = inspect_flow(client, export_data)
    imported = import_flow(client, export_data)

    assert imported.status_code == 200, imported.content
    assert imported.data[reused_type]["reused"]["count"] == 1
    assert imported.data[reused_type]["created"]["count"] == 0
    placeholder = Secret.objects.get(org=acme, name=MARKED_NAME)
    assert placeholder.is_placeholder is True
    assert imported.data["Secret"] == secret_entry(created=[placeholder])
    assert inspected.status_code == 200, inspected.content
    assert inspected.data["secret_outcomes"] == {MARKED_NAME: "created"}


# ── paste ────────────────────────────────────────────────────────────────────


def test_pasting_an_agent_node_keeps_the_placeholders_of_its_surface_and_its_model_config(
    marker_importer, acme, beta
):
    """The pasted nodes are rolled back until the flow is saved; the placeholders stay."""
    node = agent_node(
        beta,
        inline_settings={"db_uri": "epicstaff_secret(SURFACE_KEY)"},
        llm_headers={"Authorization": "Bearer epicstaff_secret(GATEWAY_KEY)"},
    )
    target = Graph.objects.create(name="Paste target", org=acme)

    response = paste_nodes(marker_importer(SECRETS_USE_CREATE), target, copied_nodes_file(node))

    assert response.status_code == 200, response.content
    assert not target.agent_node_list.exists()
    placeholders = Secret.objects.filter(org=acme, is_placeholder=True)
    assert sorted(secret.name for secret in placeholders) == ["GATEWAY_KEY", "SURFACE_KEY"]
    entry = response.data["summary"]["Secret"]
    assert (entry["created"]["count"], entry["reused"]["count"]) == (2, 0)
    assert {(item["id"], item["name"]) for item in entry["created"]["items"]} == {
        (secret.pk, secret.name) for secret in placeholders
    }
    assert response.data["missing_secrets"] == []


# ── a failed import or paste ─────────────────────────────────────────────────


def _import_flow_of(client, node, _target):
    return import_flow(client, export_flow(node.graph))


def _paste_node(client, node, target):
    return paste_nodes(client, target, copied_nodes_file(node))


@pytest.mark.parametrize(
    "bring_in",
    [
        pytest.param(_import_flow_of, id="import"),
        pytest.param(_paste_node, id="paste"),
    ],
)
def test_a_refused_import_leaves_no_placeholder_behind(marker_importer, acme, beta, bring_in):
    """The placeholder is created first, the missing CREATE is found on the config after it."""
    node = agent_node(beta, llm_headers=HEADERS)
    target = Graph.objects.create(name="Paste target", org=acme)
    client = marker_importer(SECRETS_USE_CREATE, without_create_on=ResourceType.LLM_CONFIGS)
    before = row_counts()

    response = bring_in(client, node, target)

    assert response.status_code == 403, response.content
    # Any other refusal could come before the placeholder is created and prove nothing.
    assert "Missing CREATE permission" in str(response.data)
    assert not Secret.all_objects.filter(name=MARKED_NAME).exists()
    assert row_counts() == before


# ── review ───────────────────────────────────────────────────────────────────


def test_inspect_lists_the_marker_writes_nothing_and_agrees_with_the_import(
    site, marker_importer, beta
):
    export_data = site.file(beta)
    client = marker_importer(SECRETS_USE_CREATE)
    before = row_counts()

    inspected = inspect_flow(client, export_data)

    assert inspected.status_code == 200, inspected.content
    assert inspected.data["secret_outcomes"] == {MARKED_NAME: "created"}
    assert row_counts() == before
    imported = import_flow(client, export_data)
    assert imported.status_code == 200, imported.content
    created_secrets = imported.data["Secret"]["created"]["items"]
    assert [secret["name"] for secret in created_secrets] == [MARKED_NAME]


@pytest.mark.parametrize(
    ("secret_exists", "outcome"),
    [
        pytest.param(True, "bound", id="live-secret"),
        pytest.param(False, "not_found", id="missing-without-create"),
    ],
)
def test_inspect_tells_a_marker_s_live_secret_from_a_missing_one(
    marker_importer, acme, beta, secret_exists, outcome
):
    if secret_exists:
        create_secret(acme)
    export_data = AGENT_NODE_SITE.file(beta)

    response = inspect_flow(marker_importer(SECRETS_USE), export_data)

    assert response.status_code == 200, response.content
    assert response.data["secret_outcomes"] == {MARKED_NAME: outcome}


def test_the_marker_of_a_config_on_a_provider_this_server_lacks_does_not_count(
    marker_importer, acme, beta
):
    """The import leaves such a config out, so only the rest of the file is decided."""
    node = agent_node(
        beta,
        inline_settings={"db_uri": "epicstaff_secret(SURFACE_KEY)"},
        llm_headers={"Authorization": "Bearer epicstaff_secret(GATEWAY_KEY)"},
    )
    export_data = export_flow(node.graph)
    # Renamed, not deleted: a delete would take the source organization's rows with it.
    Provider.objects.filter(name="bedrock").update(name="renamed-provider")
    client = marker_importer(SECRETS_USE_CREATE)

    inspected = inspect_flow(client, export_data)
    imported = import_flow(client, export_data)

    assert inspected.status_code == 200, inspected.content
    assert inspected.data["secret_outcomes"] == {"SURFACE_KEY": "created"}
    assert imported.status_code == 200, imported.content
    assert list(Secret.objects.filter(org=acme).values_list("name", flat=True)) == ["SURFACE_KEY"]


# ── import job upload ────────────────────────────────────────────────────────


@pytest.mark.parametrize("target_has_default", [True, False], ids=["dropped", "kept"])
def test_a_carried_default_config_needs_use_at_upload_only_when_the_import_keeps_it(
    upload_import_job, marker_importer, acme, beta, target_has_default
):
    """An organization with a default of its own does not get the one the file carries."""
    node = agent_node(beta, llm_headers=HEADERS)
    agent = node.agent_definition
    DefaultModels.objects.create(org=beta, agent_llm_config=agent.llm_config)
    if target_has_default:
        own_default = LLMConfig.objects.create(
            custom_name="Acme default", model=agent.llm_config.model, org=acme
        )
        DefaultModels.objects.create(org=acme, agent_llm_config=own_default)
    agent.llm_config = None
    agent.use_default_llm_config = True
    agent.save()
    export_data = export_flow(node.graph)
    assert [config["extra_headers"] for config in export_data[EntityType.LLM_CONFIG]] == [HEADERS]
    client = marker_importer(SECRETS_READ_CREATE)

    if target_has_default:
        upload_import_job(client, export_data)
    else:
        with pytest.raises(CodeWithSecretsRequiresSecretsUsePermissionError):
            upload_import_job(client, export_data)


# ── malformed files ──────────────────────────────────────────────────────────


MALFORMED_INLINE_SURFACES = [
    pytest.param("text", id="surface-is-text"),
    pytest.param(["text"], id="surface-is-a-list"),
    pytest.param({"tools": [1]}, id="tools-are-a-list"),
    pytest.param({"tools": {"PythonCodeTool": "text"}}, id="connections-are-text"),
    pytest.param({"tools": {"PythonCodeTool": [1, 2]}}, id="connections-are-numbers"),
    pytest.param({"tools": {"PythonCodeTool": [{"settings": "text"}]}}, id="settings-are-text"),
    pytest.param({"tools": {"PythonCodeTool": [{"settings": [1]}]}}, id="settings-are-a-list"),
]


def _file_with_inline_surface(org, inline_surface) -> dict:
    export_data = AGENT_NODE_SITE.file(org)
    [flow] = export_data[EntityType.GRAPH]
    [node] = [node for node in flow["nodes"] if node["node_type"] == EntityType.AGENT_NODE]
    node["inline_surface"] = inline_surface
    return export_data


@pytest.mark.parametrize("inline_surface", MALFORMED_INLINE_SURFACES)
def test_inspect_reads_no_name_from_a_malformed_inline_surface(
    marker_importer, beta, inline_surface
):
    export_data = _file_with_inline_surface(beta, inline_surface)

    response = inspect_flow(marker_importer(SECRETS_USE_CREATE), export_data)

    assert response.status_code == 200, response.content
    assert response.data["secret_outcomes"] == {}


@pytest.mark.parametrize("inline_surface", MALFORMED_INLINE_SURFACES)
def test_the_check_for_use_passes_a_malformed_inline_surface(
    upload_import_job, marker_importer, beta, inline_surface
):
    """It names no secret. The upload runs the check alone, without the import behind it."""
    export_data = _file_with_inline_surface(beta, inline_surface)

    upload_import_job(marker_importer(SECRETS_READ_CREATE), export_data)


# ── flow versions ────────────────────────────────────────────────────────────


def test_a_flow_version_naming_a_deleted_secret_brings_no_placeholder(
    org_client_as, admin_acme, acme
):
    """Restored or made into a new flow, the version keeps its text and creates no secret."""
    secret = create_secret(acme)
    graph = agent_node(acme, inline_settings=TOOL_SETTINGS).graph
    client = org_client_as(admin_acme, acme)
    version_id = save_version(client=client, graph=graph)
    secret.delete()
    secret_rows = list(Secret.all_objects.values_list("pk", flat=True))
    graph.refresh_from_db()

    restored = client.post(
        reverse("graph-versions-restore", args=[version_id]),
        {"save_version": graph.save_version},
        format="json",
    )
    created = client.post(reverse("graph-versions-create-graph", args=[version_id]), format="json")

    assert restored.status_code == 200, restored.content
    assert created.status_code == 201, created.content
    for graph_id in (graph.pk, created.data["graph_id"]):
        connection = AgentInlineSurfacePythonTool.objects.get(
            agent_inline_surface__agent_node__graph=graph_id
        )
        assert connection.settings == TOOL_SETTINGS
    assert list(Secret.all_objects.values_list("pk", flat=True)) == secret_rows
