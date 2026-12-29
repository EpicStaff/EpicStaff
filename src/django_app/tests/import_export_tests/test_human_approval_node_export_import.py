"""A Human approval node travels in a flow export: member approvers by email, mapped back
to the members of the importing organization, and its routes to the imported nodes.

Approvers decide how the flow runs, so bringing a node with approvers in needs Run and
MEMBERSHIPS:READ as well as the import's own permission: Run in the role's permissions for
new flows for a flow import that creates the flow, Run on the flow itself for an import that
replaces it or a paste (partial import) into it.
An import that would replace a flow whose sessions wait for approval is refused.
"""

import io
import json
import os
from types import SimpleNamespace

import pytest
from django.urls import reverse
from rest_framework import status

from rbac.models.enums import Permission, ResourceType
from import_export.enums import EntityType
from import_export.export_format_strategies import ArchiveExportFormatStrategy
from import_export.registry import entity_registry
from import_export.services.export_service import ExportService
from tables.import_export.services.partial_export_service import (
    GraphPartialExportService,
    NodeRef,
)
from tables.models import Graph, HumanApprovalNode, Session
from import_export.models import TransferJob
from import_export.transfer_jobs.archive_store import TransferArchiveStore
from import_export.transfer_jobs.runner import IMPORT_ARCHIVE_NAME, TransferJobRunner
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.entity_permission_fixtures import give_rule, make_role
from tests.error_envelope import error_text
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file
from tests.human_approval_helpers import (
    OPTIONS,
    add_human_node,
    add_member,
    api_key_client,
    choices_form,
    connect,
    flow_with_start,
    human_node_payload,
    org_client,
    python_node,
    save_flow,
    stored_human_nodes,
    waiting_session,
)
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.storage_backend_fake import FakeStorageBackend
from tests.transfer_job_helpers import export_via_job


@pytest.mark.django_db
def test_import_keeps_the_approvers_who_are_members_of_the_target_org(
    acme, beta, admin_acme, role_member, role_org_admin, django_user_model
):
    in_both_orgs = add_member(django_user_model, acme, role_member, "ana@example.com", "Ana")
    add_member(django_user_model, beta, role_member, "ana@example.com", "Ana")
    acme_only = add_member(django_user_model, acme, role_member, "bob@example.com", "Bob")
    beta_admin = add_member(django_user_model, beta, role_org_admin, "admin@beta.example", "Admin")
    source, _ = flow_with_start(acme, "Refunds")
    pay_out = python_node(source, "Pay out", 1)
    tell_customer = python_node(source, "Tell the customer", 2)
    add_human_node(
        org_client(admin_acme, acme),
        source,
        node_name="Refund approval",
        approver_user_ids=[in_both_orgs.id, acme_only.id],
        approved_next_node_id=pay_out.id,
        rejected_next_node_id=tell_customer.id,
    )
    export_data = json.loads(
        json.dumps(
            ExportService(entity_registry)
            .export_entities(EntityType.GRAPH, [source.id], policy=UNRESTRICTED_EXPORT_POLICY)
            .data
        )
    )
    beta_editor = org_client(beta_admin, beta)

    response = beta_editor.post(
        reverse("graphs-import-entity"),
        {"file": data_to_json_file(data=export_data, filename="flow.json")},
        format="multipart",
    )

    assert response.status_code == 200, response.content
    assert response.json()["warnings"] == [
        "Human approval node 'Refund approval': approver bob@example.com is not a member "
        "of this organization and was removed."
    ]
    imported = Graph.objects.exclude(pk=source.pk).get()
    imported_nodes = {
        node["node_name"]: node["id"]
        for node in beta_editor.get(f"/api/graphs/{imported.id}/").data["python_node_list"]
    }
    (node,) = stored_human_nodes(beta_editor, imported)
    assert node["approver_user_ids"] == [in_both_orgs.id]
    assert node["approved_next_node_id"] == imported_nodes["Pay out"]
    assert node["rejected_next_node_id"] == imported_nodes["Tell the customer"]


@pytest.mark.django_db
def test_import_keeps_the_choices_form_and_points_answered_at_the_imported_node(
    acme, admin_acme, member_only
):
    source, _ = flow_with_start(acme, "Refunds")
    pay_out = python_node(source, "Pay out", 1)
    add_human_node(
        org_client(admin_acme, acme),
        source,
        approver_user_ids=[member_only.id],
        **choices_form(allow_multiple=True, allow_other=True),
        answered_next_node_id=pay_out.id,
    )
    editor = org_client(admin_acme, acme)

    response = _import(editor, _export(source))

    assert response.status_code == status.HTTP_200_OK, response.content
    imported = Graph.objects.exclude(pk=source.pk).get(name__startswith="Refunds")
    imported_pay_out = next(
        node["id"]
        for node in editor.get(f"/api/graphs/{imported.id}/").data["python_node_list"]
        if node["node_name"] == "Pay out"
    )
    (node,) = stored_human_nodes(editor, imported)
    assert {
        field: node.get(field)
        for field in (
            "response_type",
            "choices",
            "allow_multiple_choices",
            "allow_other_answer",
            "answered_next_node_id",
        )
    } == {
        "response_type": "choices",
        "choices": OPTIONS,
        "allow_multiple_choices": True,
        "allow_other_answer": True,
        "answered_next_node_id": imported_pay_out,
    }
    assert imported_pay_out != pay_out.id


# --- Copying nodes in the editor (partial export) ------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("with_python_node", [False, True], ids=["alone", "with-python-node"])
def test_copying_a_human_approval_node_exports_it(acme, admin_acme, member_only, with_python_node):
    source, _ = flow_with_start(acme, "Refunds")
    pay_out = python_node(source, "Pay out", 1)
    editor = org_client(admin_acme, acme)
    node = add_human_node(editor, source, approver_user_ids=[member_only.id])
    body = {"human_approval_node_list": [node["id"]]}
    if with_python_node:
        body["python_node_list"] = [pay_out.id]

    exported = export_via_job(editor, f"/api/graphs/{source.id}/partial-export-jobs/", body)

    assert exported.job.status == TransferJob.Status.COMPLETED, exported.job.error
    envelope = exported.envelope
    assert [entry["id"] for entry in envelope[EntityType.HUMAN_APPROVAL_NODE]] == [node["id"]]
    assert [entry["id"] for entry in envelope.get(EntityType.PYTHON_NODE, [])] == (
        [pay_out.id] if with_python_node else []
    )


# --- Bringing approvers in needs FLOWS:USE and MEMBERSHIPS:READ ---------------------------

APPROVERS_DENIED_CODE = "approvers_need_run_permission"
APPROVERS_NEED_MEMBER_VIEW_CODE = "approvers_need_member_view_permission"
FLOWS_EDITOR = Permission.CREATE | Permission.READ | Permission.UPDATE


@pytest.fixture
def source_with_approvers(acme, admin_acme, member_only) -> tuple[Graph, dict]:
    """A flow of Acme whose Human approval node lists one member of Acme."""
    source, _ = flow_with_start(acme, "Refunds")
    node = add_human_node(
        org_client(admin_acme, acme), source, approver_user_ids=[member_only.id]
    )
    return source, node


@pytest.fixture
def paste_target(acme) -> Graph:
    target, _ = flow_with_start(acme, "Paste target")
    return target


def _export(graph: Graph) -> dict:
    return json.loads(
        json.dumps(
            ExportService(entity_registry)
            .export_entities(
                EntityType.GRAPH, [graph.id], org_id=graph.org_id, policy=UNRESTRICTED_EXPORT_POLICY
            )
            .data
        )
    )


def _partial_export(source: Graph, node: dict) -> dict:
    """The file a copy of `node` in the editor produces."""
    result = GraphPartialExportService(entity_registry).export(
        [NodeRef(entity_type=EntityType.HUMAN_APPROVAL_NODE, node_id=node["id"])],
        org_id=source.org_id,
        policy=UNRESTRICTED_EXPORT_POLICY,
    )
    assert not result.has_errors, result.errors
    return json.loads(json.dumps(result.data))


def _import(client, export_data: dict):
    return client.post(
        reverse("graphs-import-entity"),
        {"file": data_to_json_file(data=export_data, filename="flow.json")},
        format="multipart",
    )


def _partial_import(client, target: Graph, export_data: dict):
    return client.post(
        reverse("graphs-partial-import", args=[target.id]),
        {"file": data_to_json_file(data=export_data, filename="nodes.json")},
        format="multipart",
    )


NON_MEMBER_EMAIL = "stranger@elsewhere.example"


def _with_approver_emails(export_data: dict, emails: list[str] | None) -> dict:
    """`export_data` with every Human approval node listing `emails`; None keeps the file."""
    if emails is not None:
        node_entries = [
            *export_data.get(EntityType.HUMAN_APPROVAL_NODE, []),
            *(
                entry
                for flow in export_data.get(EntityType.GRAPH, [])
                for entry in flow.get("nodes", [])
                if entry.get("node_type") == EntityType.HUMAN_APPROVAL_NODE
            ),
        ]
        assert node_entries
        for entry in node_entries:
            entry["approver_member_emails"] = emails
    return export_data


def _import_the_flow(source, node, target, approver_emails=None):
    export_data = _with_approver_emails(_export(source), approver_emails)
    return lambda client: _import(client, export_data)


def _paste_the_node(source, node, target, approver_emails=None):
    export_data = _with_approver_emails(_partial_export(source, node), approver_emails)
    return lambda client: _partial_import(client, target, export_data)


# The refusal must not depend on whether an email is a member: if it did, the answer
# would tell a caller who may not view members which emails belong to one.
APPROVER_EMAILS_IN_THE_FILE = [
    pytest.param(None, id="member-email"),
    pytest.param([NON_MEMBER_EMAIL], id="non-member-email"),
]


def _row_counts() -> dict:
    return {
        "graphs": Graph.objects.count(),
        "human_approval_nodes": HumanApprovalNode.objects.count(),
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("grants", "denied_code"),
    [
        pytest.param(
            {ResourceType.FLOWS: FLOWS_EDITOR, ResourceType.MEMBERSHIPS: Permission.READ},
            APPROVERS_DENIED_CODE,
            id="without-flows-use",
        ),
        pytest.param(
            {ResourceType.FLOWS: FLOWS_EDITOR | Permission.USE},
            APPROVERS_NEED_MEMBER_VIEW_CODE,
            id="without-member-view",
        ),
    ],
)
@pytest.mark.parametrize(
    "prepare",
    [
        # A new flow made by an import counts every node with approvers as a change.
        pytest.param(_import_the_flow, id="flow-import"),
        pytest.param(_paste_the_node, id="paste"),
    ],
)
@pytest.mark.parametrize("approver_emails", APPROVER_EMAILS_IN_THE_FILE)
def test_bringing_in_a_node_with_approvers_without_flows_use_or_member_view_is_refused(
    acme,
    source_with_approvers,
    paste_target,
    custom_role_member,
    prepare,
    grants,
    denied_code,
    approver_emails,
):
    send = prepare(*source_with_approvers, paste_target, approver_emails)
    importer_without_access = custom_role_member(acme, grants, "approver-importer-without-access")
    before = _row_counts()

    response = send(org_client(importer_without_access, acme))

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert response.data["errors"][0]["code"] == denied_code
    assert _row_counts() == before


def _archive_of(export_data: dict) -> bytes:
    path = ArchiveExportFormatStrategy().render_to_file(SimpleNamespace(data=export_data))
    try:
        with open(path, "rb") as archive:
            return archive.read()
    finally:
        os.unlink(path)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "grants",
    [
        pytest.param(
            {ResourceType.FLOWS: FLOWS_EDITOR, ResourceType.MEMBERSHIPS: Permission.READ},
            id="without-flows-use",
        ),
        pytest.param({ResourceType.FLOWS: FLOWS_EDITOR | Permission.USE}, id="without-member-view"),
    ],
)
@pytest.mark.parametrize("approver_emails", APPROVER_EMAILS_IN_THE_FILE)
def test_an_import_job_with_approvers_without_flows_use_or_member_view_fails_and_writes_nothing(
    acme, source_with_approvers, custom_role_member, grants, approver_emails
):
    # A job reports every 403 as `permission_denied`.
    source, _node = source_with_approvers
    archive = _archive_of(_with_approver_emails(_export(source), approver_emails))
    importer_without_access = custom_role_member(acme, grants, "approver-job-without-access")
    store = TransferArchiveStore(backend=FakeStorageBackend())
    job = TransferJob.objects.create(
        org=acme,
        created_by=importer_without_access,
        kind=TransferJob.Kind.IMPORT,
        main_entity=TransferJob.MainEntity.FLOW,
        request={"settings": {}},
    )
    job.archive_key = store.upload_file(job.id, IMPORT_ARCHIVE_NAME, io.BytesIO(archive))
    job.save(update_fields=["archive_key"])
    before = _row_counts()

    TransferJobRunner(store=store).run(job.id)

    job.refresh_from_db()
    assert (job.status, (job.error or {}).get("code")) == (
        TransferJob.Status.FAILED,
        "permission_denied",
    )
    assert _row_counts() == before


@pytest.fixture
def importer_with_use(acme, custom_role_member):
    """An importer allowed to bring approvers in: FLOWS:USE and MEMBERSHIPS:READ."""
    return custom_role_member(
        acme,
        {
            ResourceType.FLOWS: FLOWS_EDITOR | Permission.USE,
            ResourceType.MEMBERSHIPS: Permission.READ,
        },
        "approver-importer-use",
    )


@pytest.mark.django_db
def test_a_flow_import_with_flows_use_keeps_the_approvers(
    acme, source_with_approvers, member_only, importer_with_use
):
    source, _node = source_with_approvers
    client = org_client(importer_with_use, acme)

    response = _import(client, _export(source))

    assert response.status_code == status.HTTP_200_OK, response.content
    imported = Graph.objects.exclude(pk=source.pk).get(name__startswith="Refunds")
    (node,) = stored_human_nodes(client, imported)
    assert node["approver_user_ids"] == [member_only.id]


@pytest.mark.django_db
def test_a_paste_with_flows_use_returns_the_node_with_its_approvers_unsaved(
    acme, source_with_approvers, paste_target, member_only, importer_with_use
):
    source, node = source_with_approvers

    response = _partial_import(
        org_client(importer_with_use, acme), paste_target, _partial_export(source, node)
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    (pasted,) = response.data["content"]["human_approval_node_list"]
    assert pasted["approver_user_ids"] == [member_only.id]
    assert not HumanApprovalNode.objects.filter(graph=paste_target).exists()


@pytest.mark.django_db
def test_pasting_approvers_needs_run_on_the_target_flow(
    acme, source_with_approvers, paste_target, django_user_model
):
    # Edit on every flow; Run only on "Payouts" through the role's own rule on it.
    source, node = source_with_approvers
    payouts, _start = flow_with_start(acme, "Payouts")
    role = make_role(
        acme,
        "Payouts runner",
        **{
            ResourceType.FLOWS.value: int(Permission.READ | Permission.UPDATE),
            ResourceType.MEMBERSHIPS.value: int(Permission.READ),
        },
    )
    give_rule(role, payouts, Permission.READ | Permission.UPDATE | Permission.USE)
    client = org_client(
        add_member(django_user_model, acme, role, "payouts.runner@acme.example", "Pat Runner"),
        acme,
    )
    export_data = _partial_export(source, node)

    pasted = _partial_import(client, payouts, export_data)
    refused = _partial_import(client, paste_target, export_data)

    assert pasted.status_code == status.HTTP_200_OK, pasted.content
    assert refused.status_code == status.HTTP_403_FORBIDDEN, refused.content
    assert refused.data["errors"][0]["code"] == APPROVERS_DENIED_CODE


# --- Import with replace_existing over a flow whose approvers differ ------------------------


def _replace_import(client, export_data: dict):
    return client.post(
        reverse("graphs-import-entity"),
        {
            "file": data_to_json_file(data=export_data, filename="flow.json"),
            "preserve_uuids": True,
            "replace_existing": True,
        },
        format="multipart",
    )


@pytest.fixture
def exported_then_approvers_changed(acme, admin_acme, source_with_approvers) -> tuple[Graph, dict]:
    """The export of a flow listing `member_only`, after the live flow switched to `admin_acme`."""
    source, node = source_with_approvers
    export_data = _export(source)
    response = save_flow(
        org_client(admin_acme, acme),
        source,
        human_approval_node_list=[
            human_node_payload(
                source,
                id=node["id"],
                node_name=node["node_name"],
                approver_user_ids=[admin_acme.id],
            )
        ],
    )
    assert response.status_code == status.HTTP_200_OK, response.content
    return source, export_data


def _live_approver_ids(client, flow: Graph) -> list[int]:
    (node,) = stored_human_nodes(client, flow)
    return sorted(node["approver_user_ids"])


@pytest.mark.django_db
def test_replacing_a_flow_with_other_approvers_without_flows_use_is_refused_and_writes_nothing(
    acme, admin_acme, exported_then_approvers_changed, custom_role_member
):
    source, export_data = exported_then_approvers_changed
    importer_without_use = custom_role_member(
        acme,
        {ResourceType.FLOWS: FLOWS_EDITOR, ResourceType.MEMBERSHIPS: Permission.READ},
        "approver-replacer-no-use",
    )
    source.refresh_from_db()
    save_version_before = source.save_version
    before = _row_counts()

    response = _replace_import(org_client(importer_without_use, acme), export_data)

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert response.data["errors"][0]["code"] == APPROVERS_DENIED_CODE
    assert _row_counts() == before
    source.refresh_from_db()
    assert source.save_version == save_version_before
    assert _live_approver_ids(org_client(admin_acme, acme), source) == [admin_acme.id]


@pytest.mark.django_db
def test_replacing_a_flow_with_other_approvers_with_flows_use_brings_them_in(
    acme, admin_acme, member_only, exported_then_approvers_changed, importer_with_use
):
    source, export_data = exported_then_approvers_changed

    response = _replace_import(org_client(importer_with_use, acme), export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _live_approver_ids(org_client(admin_acme, acme), source) == [member_only.id]


# --- Import with replace_existing over a flow whose sessions wait for approval --------------
# Refused like a save without `stop_waiting_sessions`; an import has no option to stop them.

NAME_IN_FILE = "Refund approval"
NAME_CHANGED_AFTER_EXPORT = "Renamed after the export"


def _flow_archive(graph: Graph) -> bytes:
    result = ExportService(entity_registry).export_entities(
        EntityType.GRAPH, [graph.id], org_id=graph.org_id, policy=UNRESTRICTED_EXPORT_POLICY
    )
    path = ArchiveExportFormatStrategy().render_to_file(result)
    try:
        with open(path, "rb") as archive:
            return archive.read()
    finally:
        os.unlink(path)


@pytest.fixture
def exported_then_renamed(acme, admin_acme, member_only) -> tuple[Graph, dict, dict, bytes]:
    """A flow with a Human approval node, its export (JSON and archive), and the live flow
    renamed after the export, so a replace that went through shows in the node's name."""
    source, start = flow_with_start(acme, "Refunds")
    node = add_human_node(
        org_client(admin_acme, acme),
        source,
        node_name=NAME_IN_FILE,
        approver_user_ids=[member_only.id],
    )
    connect(source, start.id, node["id"])
    export_data, archive = _export(source), _flow_archive(source)
    HumanApprovalNode.objects.filter(pk=node["id"]).update(node_name=NAME_CHANGED_AFTER_EXPORT)
    return source, node, export_data, archive


def _live_node_names(flow: Graph) -> list[str]:
    return list(HumanApprovalNode.objects.filter(graph=flow).values_list("node_name", flat=True))


def _pause_sessions(issue_api_key, flow: Graph, node: dict, count: int) -> list[Session]:
    raw_key, _ = issue_api_key(user=None, name="crew")
    return [waiting_session(api_key_client(raw_key), flow, node) for _ in range(count)]


def _statuses(sessions: list[Session]) -> list[str]:
    return [Session.objects.get(pk=session.pk).status for session in sessions]


@pytest.mark.django_db
def test_replacing_a_flow_with_waiting_sessions_is_refused_with_the_count_and_writes_nothing(
    acme, admin_acme, exported_then_renamed, issue_api_key, redis_client_mock
):
    source, node, export_data, _archive = exported_then_renamed
    sessions = _pause_sessions(issue_api_key, source, node, count=2)
    source.refresh_from_db()
    save_version_before = source.save_version
    before = _row_counts()

    response = _replace_import(org_client(admin_acme, acme), export_data)

    assert response.status_code == status.HTTP_409_CONFLICT, response.content
    (item,) = response.json()["errors"]
    assert item["code"] == "waiting_sessions_exist"
    assert item["context"]["count"] == 2
    assert _row_counts() == before
    assert _live_node_names(source) == [NAME_CHANGED_AFTER_EXPORT]
    source.refresh_from_db()
    assert source.save_version == save_version_before
    assert _statuses(sessions) == ["wait_for_user", "wait_for_user"]


@pytest.mark.django_db
def test_replacing_a_flow_without_waiting_sessions_brings_the_file_in(
    acme, admin_acme, exported_then_renamed
):
    source, _node, export_data, _archive = exported_then_renamed

    response = _replace_import(org_client(admin_acme, acme), export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _live_node_names(source) == [NAME_IN_FILE]


@pytest.mark.django_db
def test_an_import_job_replacing_a_flow_with_waiting_sessions_fails_and_writes_nothing(
    acme, admin_acme, exported_then_renamed, issue_api_key, redis_client_mock
):
    source, node, _export_data, archive = exported_then_renamed
    sessions = _pause_sessions(issue_api_key, source, node, count=1)
    store = TransferArchiveStore(backend=FakeStorageBackend())
    job = TransferJob.objects.create(
        org=acme,
        created_by=admin_acme,
        kind=TransferJob.Kind.IMPORT,
        main_entity=TransferJob.MainEntity.FLOW,
        request={"settings": {"preserve_uuids": True, "replace_existing": True}},
    )
    job.archive_key = store.upload_file(job.id, IMPORT_ARCHIVE_NAME, io.BytesIO(archive))
    job.save(update_fields=["archive_key"])
    before = _row_counts()

    TransferJobRunner(store=store).run(job.id)

    job.refresh_from_db()
    assert (job.status, (job.error or {}).get("code")) == (
        TransferJob.Status.FAILED,
        "waiting_sessions_exist",
    )
    assert _row_counts() == before
    assert _live_node_names(source) == [NAME_CHANGED_AFTER_EXPORT]
    assert _statuses(sessions) == ["wait_for_user"]


# --- A file whose approver emails or options are not strings -------------------------------


def _flow_file_with(source, node, target, fields):
    export_data = _export(source)
    (flow,) = export_data[EntityType.GRAPH]
    for entry in flow["nodes"]:
        if entry.get("node_type") == EntityType.HUMAN_APPROVAL_NODE:
            entry.update(fields)
    return lambda client: _import(client, export_data)


def _pasted_file_with(source, node, target, fields):
    export_data = _partial_export(source, node)
    for entry in export_data[EntityType.HUMAN_APPROVAL_NODE]:
        entry.update(fields)
    return lambda client: _partial_import(client, target, export_data)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({"approver_member_emails": [None]}, id="null-email"),
        pytest.param({"approver_member_emails": [123]}, id="number-email"),
        pytest.param({"response_type": "choices", "choices": "x"}, id="options-not-a-list"),
        pytest.param({"response_type": "choices", "choices": [1, 2]}, id="number-options"),
    ],
)
@pytest.mark.parametrize(
    "prepare",
    [
        pytest.param(_flow_file_with, id="flow-import"),
        pytest.param(_pasted_file_with, id="paste"),
    ],
)
def test_approver_emails_or_options_that_are_not_strings_are_refused_as_a_bad_file(
    acme, source_with_approvers, paste_target, importer_with_use, prepare, fields
):
    send = prepare(*source_with_approvers, paste_target, fields)
    before = _row_counts()

    response = send(org_client(importer_with_use, acme))

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert response.json()["errors"], response.content
    assert _row_counts() == before


# --- Timeout settings in a file are checked like a flow save --------------------------------


@pytest.fixture
def source_with_a_timeout_route(acme, admin_acme, member_only) -> tuple[Graph, int]:
    """A flow with a Human approval node and a node a Timeout route in the file can point to."""
    source, _ = flow_with_start(acme, "Refunds")
    give_up = python_node(source, "Tell the customer it expired", 1)
    add_human_node(org_client(admin_acme, acme), source, approver_user_ids=[member_only.id])
    return source, give_up.id


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("timeout_seconds", "message"),
    [
        pytest.param(None, "Set how long to wait.", id="enabled-with-null"),
        pytest.param(59, "Wait at least 1 minute.", id="59-seconds"),
        pytest.param(2_592_001, "Wait at most 30 days.", id="30-days-and-1-second"),
    ],
)
def test_an_enabled_timeout_outside_1_minute_to_30_days_refuses_the_import_and_writes_nothing(
    acme, source_with_a_timeout_route, importer_with_use, timeout_seconds, message
):
    source, give_up_id = source_with_a_timeout_route
    send = _flow_file_with(
        source,
        None,
        None,
        {
            "timeout_enabled": True,
            "timeout_seconds": timeout_seconds,
            "timeout_next_node_id": give_up_id,
        },
    )
    before = _row_counts()

    response = send(org_client(importer_with_use, acme))

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert message in error_text(response.json())
    assert _row_counts() == before


@pytest.mark.django_db
@pytest.mark.parametrize("timeout_seconds", [59, -1])
def test_a_disabled_timeout_imports_with_no_wait_and_no_timeout_route_whatever_the_file_says(
    acme, source_with_a_timeout_route, importer_with_use, timeout_seconds
):
    source, give_up_id = source_with_a_timeout_route
    send = _flow_file_with(
        source,
        None,
        None,
        {
            "timeout_enabled": False,
            "timeout_seconds": timeout_seconds,
            "timeout_next_node_id": give_up_id,
        },
    )
    client = org_client(importer_with_use, acme)

    response = send(client)

    assert response.status_code == status.HTTP_200_OK, response.content
    imported = Graph.objects.exclude(pk=source.pk).get(name__startswith="Refunds")
    (imported_node,) = stored_human_nodes(client, imported)
    assert {
        field: imported_node.get(field)
        for field in ("timeout_enabled", "timeout_seconds", "timeout_next_node_id")
    } == {"timeout_enabled": False, "timeout_seconds": None, "timeout_next_node_id": None}


# --- Choices-only settings in a file are dropped outside a Choices form ---------------------


@pytest.mark.django_db
@pytest.mark.parametrize("response_type", ["text", "boolean"])
def test_other_answer_and_multiple_choices_import_as_off_outside_a_choices_form(
    acme, source_with_approvers, importer_with_use, response_type
):
    source, node = source_with_approvers
    send = _flow_file_with(
        source,
        node,
        None,
        {
            "response_type": response_type,
            "allow_other_answer": True,
            "allow_multiple_choices": True,
        },
    )
    client = org_client(importer_with_use, acme)

    response = send(client)

    assert response.status_code == status.HTTP_200_OK, response.content
    imported = Graph.objects.exclude(pk=source.pk).get(name__startswith="Refunds")
    (imported_node,) = stored_human_nodes(client, imported)
    assert {
        field: imported_node.get(field)
        for field in ("response_type", "allow_other_answer", "allow_multiple_choices")
    } == {
        "response_type": response_type,
        "allow_other_answer": False,
        "allow_multiple_choices": False,
    }
