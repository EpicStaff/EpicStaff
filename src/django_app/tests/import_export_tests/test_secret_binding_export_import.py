"""Secret bindings of Python code travel through export and import by name.

An export names the live, non-system secrets each piece of code may read
(`python_code.secret_names`), never their ids or values. An import binds each name to
the target organization's live secret of that name; a name the organization lacks gets
a placeholder secret when the importer may create secrets, and otherwise is reported
as not bound, with the reason. Binding code to secrets hands it their values, so a file
that names any secret needs USE on secrets, and is refused before anything is written
when the importer lacks it.

Every Python code site shares this: the Python node, the webhook trigger node, the
classification decision table node's pre- and post-computation, and the custom Python
tool.
"""

import copy
import io
import json
import threading
import zipfile
from collections.abc import Callable
from dataclasses import dataclass

import pytest
from django.contrib.contenttypes.models import ContentType
from django.db import IntegrityError, connection
from django.urls import reverse
from rest_framework import status
from rest_framework.exceptions import ValidationError

from rbac.access.effective import EffectivePermissions
from rbac.models import OrganizationUser, ResourceLastEdit
from rbac.models.enums import Permission, ResourceType
from tables.exceptions import CodeWithSecretsRequiresSecretsUsePermissionError
from import_export.archive import ENVELOPE_MEMBER
from tools.import_export.constants import TOOLS_MAIN_ENTITY
from import_export.enums import EntityType
from import_export.id_mapper import IDMapper
from import_export.models import TransferJob
from import_export.registry import entity_registry
from import_export.schemas import ImportSettings
from import_export.services.export_service import ExportService
from import_export.services.import_service import ImportService
from tables.import_export.services.partial_export_service import (
    GraphPartialExportService,
    NodeRef,
)
from tables.import_export.utils import create_imported_python_code
from tables.models import Graph, PythonCode, Secret
from tables.models.graph_models import (
    ClassificationDecisionTableNode,
    PythonNode,
    WebhookTriggerNode,
)
from import_export.services.import_export_service import ViewSetImportExportService, check_job_archive
from tables.services.secrets import secret_declaration_validator, secret_encryption, secret_service
from tables.services.secrets.declaration_binder import NoSecretBinding, SecretBindingOwner
from import_export.transfer_jobs.archive_store import TransferArchiveStore
from import_export.transfer_jobs.job_service import TransferJobService
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.entity_permission_fixtures import give_rule
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, InlineExecutor, data_to_json_file
from tests.import_export_tests.venv_fakes import upstream_venv
from tests.python_code_slots import PYTHON_CODE_SLOTS
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.storage_backend_fake import FakeStorageBackend
from tools.models import McpTool, PythonCodeTool
from user_audit import background, recorder

pytestmark = pytest.mark.django_db

PLACEHOLDER_VALUE = "placeholder-EDIT"
REFUSAL_CODE = CodeWithSecretsRequiresSecretsUsePermissionError.default_code
FULL = Permission.CREATE | Permission.READ | Permission.UPDATE | Permission.USE

NO_SECRETS = None
SECRETS_READ_CREATE = Permission.READ | Permission.CREATE
SECRETS_USE = Permission.READ | Permission.USE
SECRETS_USE_CREATE = Permission.READ | Permission.USE | Permission.CREATE
# Every action on a secret needs READ on it, so without READ the importer uses and creates none.
SECRETS_USE_WITHOUT_READ = Permission.USE
SECRETS_USE_CREATE_WITHOUT_READ = Permission.USE | Permission.CREATE

PLAIN_CODE = "def main(**kwargs):\n    return None\n"


def _reads(name: str) -> str:
    return f'def main(**kwargs):\n    return get_secret("{name}")\n'


def _secret(org, name: str, value: str | None = None) -> Secret:
    return secret_service.create(text=value or f"value-of-{name}", org=org, name=name)


def _export(entity_type: EntityType, entity_id: int, org) -> dict:
    return (
        ExportService(entity_registry)
        .export_entities(
            entity_type, [entity_id], org_id=org.id, policy=UNRESTRICTED_EXPORT_POLICY
        )
        .data
    )


def _graph_nodes(export_data: dict) -> list[dict]:
    return export_data[EntityType.GRAPH][0]["nodes"]


# ── the five code sites ──────────────────────────────────────────────────────


@dataclass(frozen=True)
class CodeSite:
    """One place a PythonCode lives, and how a test exports, edits and imports it.

    Attributes:
        entity_type: The owner's entity type, as `missing_secrets` names it.
        owner_name: The owner's node name or tool name in the file.
        field: The owner's PythonCode field.
        import_url: The sync import endpoint taking a file whose main entity is the owner's.
    """

    id: str
    entity_type: str
    owner_name: str
    field: str
    import_url: str
    export: Callable[[object, PythonCode], dict]
    file_code: Callable[[dict], dict]
    imported_code: Callable[[dict], PythonCode]


def _graph_site(slot) -> CodeSite:
    def export(org, python_code):
        graph = Graph.objects.create(name=f"{slot.id} source", org=org)
        slot.create(graph, python_code)
        return _export(EntityType.GRAPH, graph.id, org)

    def file_code(export_data):
        [node] = [
            node for node in _graph_nodes(export_data) if node["node_type"] == slot.entity_type
        ]
        return node[slot.code_field]

    def imported_code(response_data):
        graph_id = response_data[EntityType.GRAPH]["created"]["items"][0]["id"]
        node = slot.only_node_in(Graph.objects.get(pk=graph_id))
        return slot.python_code_of(node)

    return CodeSite(
        id=slot.id,
        entity_type=slot.entity_type.value,
        owner_name=f"{slot.id}-node",
        field=slot.code_field,
        import_url=reverse("graphs-import-entity"),
        export=export,
        file_code=file_code,
        imported_code=imported_code,
    )


TOOL_NAME = "Secret reader tool"


def _tool_export(org, python_code):
    tool = PythonCodeTool.objects.create(
        name=TOOL_NAME, description="reads a secret", python_code=python_code, org=org
    )
    return _export(EntityType.PYTHON_CODE_TOOL, tool.id, org)


def _tool_imported_code(response_data):
    tool_id = response_data[EntityType.PYTHON_CODE_TOOL]["created"]["items"][0]["id"]
    return PythonCodeTool.objects.select_related("python_code").get(pk=tool_id).python_code


TOOL_SITE = CodeSite(
    id="python-code-tool",
    entity_type=EntityType.PYTHON_CODE_TOOL.value,
    owner_name=TOOL_NAME,
    field="python_code",
    import_url="/api/python-code-tool/import/",
    export=_tool_export,
    file_code=lambda export_data: export_data[EntityType.PYTHON_CODE_TOOL][0]["python_code"],
    imported_code=_tool_imported_code,
)

CODE_SITES = [*(_graph_site(slot) for slot in PYTHON_CODE_SLOTS), TOOL_SITE]


@pytest.fixture(params=CODE_SITES, ids=[site.id for site in CODE_SITES])
def site(request):
    return request.param


def _file_naming(site: CodeSite, source_org, secret_names) -> dict:
    """An export of `site` from `source_org`, its code naming `secret_names`."""
    export_data = site.export(source_org, PythonCode.objects.create(code=PLAIN_CODE))
    site.file_code(export_data)["secret_names"] = secret_names
    return export_data


# ── callers ──────────────────────────────────────────────────────────────────


def _grants(secrets_permissions) -> dict:
    grants = {
        ResourceType.FLOWS: FULL,
        ResourceType.WEBHOOKS: FULL,
        ResourceType.TOOLS: Permission.CREATE | Permission.READ | Permission.UPDATE,
    }
    if secrets_permissions is not None:
        grants[ResourceType.SECRETS] = secrets_permissions
    return grants


@pytest.fixture
def importer(custom_role_member, org_client_as, acme):
    """Factory → a client of a new member of Acme holding `secrets_permissions` on secrets
    (None: no secrets permission at all) and everything an import needs besides."""
    created = 0

    def _make(secrets_permissions):
        nonlocal created
        created += 1
        user = custom_role_member(acme, _grants(secrets_permissions), f"secret-importer-{created}")
        client = org_client_as(user, acme)
        client.user = user
        return client

    return _make


def _import(client, url, export_data, **options):
    return client.post(
        url,
        {"file": data_to_json_file(data=export_data, filename="export.json"), **options},
        format="multipart",
    )


def _partial_export(source_node, entity_type: EntityType) -> dict:
    result = GraphPartialExportService(entity_registry).export(
        [NodeRef(entity_type=entity_type, node_id=source_node.id)],
        org_id=source_node.graph.org_id,
        policy=UNRESTRICTED_EXPORT_POLICY,
    )
    assert not result.has_errors, result.errors
    return result.data


def _partial_import(client, graph, export_data):
    return client.post(
        reverse("graphs-partial-import", args=[graph.id]),
        {"file": data_to_json_file(data=export_data, filename="nodes.json")},
        format="multipart",
    )


def _bound_names(python_code: PythonCode) -> list[str]:
    return sorted(python_code.secrets.values_list("name", flat=True))


def _row_counts() -> dict:
    return {
        "graphs": Graph.all_objects.count(),
        "python_codes": PythonCode.objects.count(),
        "tools": PythonCodeTool.all_objects.count(),
        "secrets": Secret.all_objects.count(),
    }


def _missing(site: CodeSite, secret_name: str, reason: str) -> dict:
    return {
        "entity_type": site.entity_type,
        "name": site.owner_name,
        "field": site.field,
        "secret_name": secret_name,
        "reason": reason,
    }


def _secret_entry(*, created=(), reused=()) -> dict:
    """The import result's `Secret` entry: the placeholders `created`, the live secrets `reused`."""
    return {
        "total": len(created) + len(reused),
        "created": {
            "count": len(created),
            "items": [{"id": secret.pk, "name": secret.name} for secret in created],
        },
        "reused": {
            "count": len(reused),
            "items": [{"id": secret.pk, "name": secret.name} for secret in reused],
        },
    }


def _assert_no_secret_entry(result: dict) -> None:
    assert "Secret" not in result
    assert "created_secrets" not in result


PYTHON_NODE_SITE = CODE_SITES[0]


# ── export ───────────────────────────────────────────────────────────────────


def test_export_names_the_bound_secrets_and_carries_no_id_or_value(site, beta):
    second = _secret(beta, "B_KEY", value="sk-second-plain-value")
    first = _secret(beta, "A_KEY", value="sk-first-plain-value")
    python_code = PythonCode.objects.create(code=_reads("A_KEY"))
    python_code.secrets.set([second, first])

    export_data = site.export(beta, python_code)

    exported_code = site.file_code(export_data)
    assert exported_code["secret_names"] == ["A_KEY", "B_KEY"]
    assert "secrets" not in exported_code
    assert "secret_ids" not in exported_code
    dumped = json.dumps(export_data)
    for secret in (first, second):
        assert secret.value not in dumped
    assert "sk-first-plain-value" not in dumped
    assert "sk-second-plain-value" not in dumped


def test_export_leaves_out_binned_and_system_secrets(beta):
    live = _secret(beta, "LIVE_KEY")
    binned = _secret(beta, "BINNED_KEY")
    system = secret_service.create(text="storage-key", org=beta, name="SYSTEM_KEY", system=True)
    python_code = PythonCode.objects.create(code=_reads("LIVE_KEY"))
    python_code.secrets.set([live, binned, system])
    binned.delete()

    export_data = PYTHON_NODE_SITE.export(beta, python_code)

    assert PYTHON_NODE_SITE.file_code(export_data)["secret_names"] == ["LIVE_KEY"]


def test_round_trip_into_another_org_leaves_the_flow_with_nothing_undeclared(
    importer, acme, beta
):
    """Exported from Beta bound to Beta's secret, imported into Acme, which holds its own
    secret of that name: the session-start check finds every get_secret() declared."""
    source_code = PythonCode.objects.create(code=_reads("LIVE_KEY"))
    source_code.secrets.set([_secret(beta, "LIVE_KEY")])
    export_data = PYTHON_NODE_SITE.export(beta, source_code)
    _secret(acme, "LIVE_KEY")

    response = _import(importer(SECRETS_USE), PYTHON_NODE_SITE.import_url, export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    graph_id = response.data[EntityType.GRAPH]["created"]["items"][0]["id"]
    assert secret_declaration_validator.violations(graph_id=graph_id) == []


# ── binding on import ────────────────────────────────────────────────────────


def test_import_binds_the_target_orgs_live_secret_of_that_name(site, importer, acme, beta):
    acme_secret = _secret(acme, "LIVE_KEY")
    export_data = _file_naming(site, beta, ["LIVE_KEY"])

    response = _import(importer(SECRETS_USE), site.import_url, export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    imported = site.imported_code(response.data)
    assert list(imported.secrets.values_list("pk", flat=True)) == [acme_secret.pk]
    assert response.data["Secret"] == _secret_entry(reused=[acme_secret])
    assert "created_secrets" not in response.data
    assert response.data["missing_secrets"] == []


def test_a_name_held_only_by_another_org_is_not_bound_there(importer, acme, beta):
    beta_secret = _secret(beta, "ELSEWHERE_KEY")
    export_data = _file_naming(PYTHON_NODE_SITE, beta, ["ELSEWHERE_KEY"])

    response = _import(importer(SECRETS_USE), PYTHON_NODE_SITE.import_url, export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    imported = PYTHON_NODE_SITE.imported_code(response.data)
    assert not imported.secrets.exists()
    assert not beta_secret.python_codes.exists()
    _assert_no_secret_entry(response.data)
    assert response.data["missing_secrets"] == [
        _missing(PYTHON_NODE_SITE, "ELSEWHERE_KEY", "not_found")
    ]


class RecordingSender:
    def __init__(self):
        self.events = []

    def send(self, events):
        self.events.extend(events)


@pytest.fixture
def sent_events(monkeypatch, settings):
    settings.USER_AUDIT_TRAIL_ENABLED = True
    sender = RecordingSender()
    monkeypatch.setattr(recorder, "get_user_audit_sender", lambda: sender)
    monkeypatch.setattr(background, "executor", InlineExecutor())
    return sender.events


def test_a_missing_name_gets_one_placeholder_secret_for_every_code_naming_it(
    importer, acme, beta, sent_events, django_capture_on_commit_callbacks
):
    graph = Graph.objects.create(name="Two readers", org=beta)
    for node_name in ("first reader", "second reader"):
        PythonNode.objects.create(
            graph=graph,
            node_name=node_name,
            python_code=PythonCode.objects.create(code=_reads("MISSING_KEY")),
        )
    export_data = _export(EntityType.GRAPH, graph.id, beta)
    for node in _graph_nodes(export_data):
        node["python_code"]["secret_names"] = ["MISSING_KEY"]

    client = importer(SECRETS_USE_CREATE)

    with django_capture_on_commit_callbacks(execute=True):
        response = _import(client, reverse("graphs-import-entity"), export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    [placeholder] = Secret.all_objects.filter(org=acme, name="MISSING_KEY")
    assert placeholder.value != PLACEHOLDER_VALUE
    assert secret_encryption.decrypt(encryptedtext=placeholder.value) == PLACEHOLDER_VALUE
    assert placeholder.created_by_id == client.user.id
    [last_edit] = ResourceLastEdit.objects.filter(
        content_type=ContentType.objects.get_for_model(Secret), object_id=placeholder.pk
    )
    assert last_edit.edited_by_id == client.user.id
    graph_id = response.data[EntityType.GRAPH]["created"]["items"][0]["id"]
    readers = PythonNode.objects.filter(graph_id=graph_id).select_related("python_code")
    assert sorted(reader.node_name for reader in readers) == ["first reader", "second reader"]
    for reader in readers:
        assert list(reader.python_code.secrets.values_list("pk", flat=True)) == [placeholder.pk]
    # Two codes name it, yet it is one secret: listed once.
    assert response.data["Secret"] == _secret_entry(created=[placeholder])
    assert "created_secrets" not in response.data
    assert response.data["missing_secrets"] == []
    secret_records = [
        (event.action, event.target_id)
        for event in sent_events
        if event.target_name == "MISSING_KEY"
    ]
    assert secret_records == [("created", str(placeholder.pk))]


def test_the_secret_entry_lists_each_secret_once_and_never_in_both_lists(importer, acme, beta):
    """Several codes bind the same live secret, and two codes name a missing one: each secret
    is one item, the live ones reused (sorted by name), the placeholder created."""
    zeta = _secret(acme, "ZETA_KEY")
    alpha = _secret(acme, "ALPHA_KEY")
    graph = Graph.objects.create(name="Shared secrets", org=beta)
    names_by_node = {
        "first": ["ZETA_KEY", "ALPHA_KEY"],
        "second": ["ALPHA_KEY", "MISSING_KEY"],
        "third": ["MISSING_KEY", "ZETA_KEY"],
    }
    for node_name in names_by_node:
        PythonNode.objects.create(
            graph=graph, node_name=node_name, python_code=PythonCode.objects.create(code=PLAIN_CODE)
        )
    export_data = _export(EntityType.GRAPH, graph.id, beta)
    for node in _graph_nodes(export_data):
        node["python_code"]["secret_names"] = names_by_node[node["node_name"]]

    response = _import(importer(SECRETS_USE_CREATE), reverse("graphs-import-entity"), export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    placeholder = Secret.objects.get(org=acme, name="MISSING_KEY")
    assert response.data["Secret"] == _secret_entry(created=[placeholder], reused=[alpha, zeta])
    assert response.data["missing_secrets"] == []


def test_a_missing_name_without_create_is_reported_and_left_unbound(site, importer, acme, beta):
    export_data = _file_naming(site, beta, ["MISSING_KEY"])

    response = _import(importer(SECRETS_USE), site.import_url, export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert not site.imported_code(response.data).secrets.exists()
    assert response.data["missing_secrets"] == [_missing(site, "MISSING_KEY", "not_found")]
    # Nothing was created or bound: no Secret entry at all.
    _assert_no_secret_entry(response.data)
    assert not Secret.all_objects.filter(name="MISSING_KEY").exists()


def _job_archive(tmp_path, export_data: dict) -> str:
    """The archive an import job runs on, carrying `export_data` as its envelope."""
    archive_path = tmp_path / "import.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr(ENVELOPE_MEMBER, json.dumps(export_data))
    return str(archive_path)


def _run_import_job(archive_path: str, *, user, org) -> dict:
    return ViewSetImportExportService(EntityType.GRAPH).import_archive(
        archive_path,
        org_id=org.id,
        user=user,
        settings=ImportSettings(),
        main_entity=EntityType.GRAPH,
    )


def test_an_import_job_reports_the_secrets_it_bound_and_the_names_it_left_unbound(
    custom_role_member, acme, beta, tmp_path
):
    live = _secret(acme, "LIVE_KEY")
    export_data = _file_naming(PYTHON_NODE_SITE, beta, ["LIVE_KEY", "MISSING_KEY"])
    user = custom_role_member(acme, _grants(SECRETS_USE), "secret-job-importer")

    result = _run_import_job(_job_archive(tmp_path, export_data), user=user, org=acme)

    assert result["Secret"] == _secret_entry(reused=[live])
    assert "created_secrets" not in result
    assert result["missing_secrets"] == [
        _missing(PYTHON_NODE_SITE, "MISSING_KEY", "not_found")
    ]
    assert result["skipped"] == []


def test_the_secrets_api_marks_the_created_placeholder_and_no_reused_secret(importer, acme, beta):
    _secret(acme, "LIVE_KEY")
    export_data = _file_naming(PYTHON_NODE_SITE, beta, ["LIVE_KEY", "MISSING_KEY"])
    client = importer(SECRETS_USE_CREATE)

    response = _import(client, PYTHON_NODE_SITE.import_url, export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    listed = client.get("/api/secrets/").json()["results"]
    assert {secret["name"]: secret.get("is_placeholder") for secret in listed} == {
        "LIVE_KEY": False,
        "MISSING_KEY": True,
    }
    [created] = response.data["Secret"]["created"]["items"]
    placeholder = client.get(f"/api/secrets/{created['id']}/").json()
    assert placeholder["is_placeholder"] is True
    assert placeholder["tail"] == "EDIT"


# ── a name held only by a secret in the recycle bin ──────────────────────────


def _binned_secret(org, name: str) -> dict:
    """Put a secret of that name in the recycle bin; return its stored row."""
    secret = _secret(org, name)
    secret.delete()
    return _stored_row(secret.pk)


def _stored_row(secret_id: int) -> dict:
    return Secret.all_objects.filter(pk=secret_id).values().get()


def test_a_name_held_only_by_a_binned_secret_gets_a_placeholder_like_a_missing_one(
    importer, acme, beta
):
    binned_row = _binned_secret(acme, "BINNED_KEY")
    export_data = _file_naming(PYTHON_NODE_SITE, beta, ["BINNED_KEY"])

    response = _import(importer(SECRETS_USE_CREATE), PYTHON_NODE_SITE.import_url, export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["missing_secrets"] == []
    placeholder = Secret.objects.get(org=acme, name="BINNED_KEY")
    assert placeholder.pk != binned_row["id"]
    assert secret_encryption.decrypt(encryptedtext=placeholder.value) == PLACEHOLDER_VALUE
    imported = PYTHON_NODE_SITE.imported_code(response.data)
    assert list(imported.secrets.values_list("pk", flat=True)) == [placeholder.pk]
    assert response.data["Secret"] == _secret_entry(created=[placeholder])
    assert _stored_row(binned_row["id"]) == binned_row


@pytest.mark.parametrize(
    "secrets_permissions",
    [
        pytest.param(SECRETS_USE, id="without-create"),
        pytest.param(SECRETS_USE_WITHOUT_READ, id="without-create-and-read"),
        pytest.param(SECRETS_USE_CREATE_WITHOUT_READ, id="without-read"),
    ],
)
def test_an_importer_who_may_create_no_secret_finds_none_for_a_name_only_a_binned_one_holds(
    importer, acme, beta, secrets_permissions
):
    binned_row = _binned_secret(acme, "BINNED_KEY")
    export_data = _file_naming(PYTHON_NODE_SITE, beta, ["BINNED_KEY"])

    response = _import(importer(secrets_permissions), PYTHON_NODE_SITE.import_url, export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["missing_secrets"] == [
        _missing(PYTHON_NODE_SITE, "BINNED_KEY", "not_found")
    ]
    assert not PYTHON_NODE_SITE.imported_code(response.data).secrets.exists()
    _assert_no_secret_entry(response.data)
    assert list(Secret.all_objects.filter(org=acme).values()) == [binned_row]


def test_restoring_the_binned_secret_renames_it_and_the_code_keeps_the_placeholder(
    importer, acme, beta
):
    binned_row = _binned_secret(acme, "BINNED_KEY")
    export_data = _file_naming(PYTHON_NODE_SITE, beta, ["BINNED_KEY"])
    client = importer(SECRETS_USE_CREATE)
    imported = _import(client, PYTHON_NODE_SITE.import_url, export_data)
    assert imported.status_code == status.HTTP_200_OK, imported.content
    assert imported.data["missing_secrets"] == []
    [placeholder] = imported.data["Secret"]["created"]["items"]

    response = client.post(f"/api/secrets/{binned_row['id']}/restore/")

    assert response.status_code == status.HTTP_200_OK, response.content
    names_by_id = dict(Secret.objects.filter(org=acme).values_list("pk", "name"))
    assert names_by_id == {binned_row["id"]: "BINNED_KEY-2", placeholder["id"]: "BINNED_KEY"}
    bound = PYTHON_NODE_SITE.imported_code(imported.data).secrets
    assert list(bound.values_list("pk", "name")) == [(placeholder["id"], "BINNED_KEY")]


@pytest.mark.parametrize(
    "invalid_name",
    [
        pytest.param('bad"name', id="a-character-outside-the-allowlist"),
        # Allowed characters only: a secret's name column holds at most 128 characters.
        pytest.param("A" * 129, id="longer-than-128-characters"),
        # The Secrets API trims a name, so no secret could ever carry these.
        pytest.param(" LIVE_KEY", id="leading-whitespace"),
        pytest.param("LIVE_KEY ", id="trailing-whitespace"),
        pytest.param("   ", id="only-whitespace"),
    ],
)
def test_an_invalid_name_is_reported_and_the_rest_imports(importer, acme, beta, invalid_name):
    live = _secret(acme, "LIVE_KEY")
    export_data = _file_naming(PYTHON_NODE_SITE, beta, ["LIVE_KEY", invalid_name])
    secrets_before = Secret.all_objects.count()

    response = _import(importer(SECRETS_USE_CREATE), PYTHON_NODE_SITE.import_url, export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    imported = PYTHON_NODE_SITE.imported_code(response.data)
    assert list(imported.secrets.values_list("pk", flat=True)) == [live.pk]
    assert response.data["missing_secrets"] == [
        _missing(PYTHON_NODE_SITE, invalid_name, "invalid_name")
    ]
    assert response.data["Secret"] == _secret_entry(reused=[live])
    assert Secret.all_objects.count() == secrets_before


@pytest.mark.parametrize(
    ("secrets_permissions", "placeholder_created"),
    [
        pytest.param(SECRETS_USE, False, id="use-only"),
        pytest.param(SECRETS_USE_CREATE, True, id="use-and-create"),
    ],
)
def test_a_system_secret_of_that_name_is_never_bound(
    importer, acme, beta, secrets_permissions, placeholder_created
):
    system_secret = secret_service.create(
        text="storage-key", org=acme, name="SYSTEM_KEY", system=True
    )
    export_data = _file_naming(PYTHON_NODE_SITE, beta, ["SYSTEM_KEY"])

    response = _import(importer(secrets_permissions), PYTHON_NODE_SITE.import_url, export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert not system_secret.python_codes.exists()
    imported = PYTHON_NODE_SITE.imported_code(response.data)
    if placeholder_created:
        placeholder = Secret.objects.get(org=acme, name="SYSTEM_KEY")
        assert placeholder.system is False
        assert list(imported.secrets.values_list("pk", flat=True)) == [placeholder.pk]
        assert response.data["Secret"] == _secret_entry(created=[placeholder])
        assert response.data["missing_secrets"] == []
    else:
        assert not imported.secrets.exists()
        _assert_no_secret_entry(response.data)
        assert response.data["missing_secrets"] == [
            _missing(PYTHON_NODE_SITE, "SYSTEM_KEY", "not_found")
        ]


def test_a_rotated_name_binds_the_live_secret_and_reports_nothing(importer, acme, beta):
    _secret(acme, "ROTATED_KEY", value="old-value").delete()
    live = _secret(acme, "ROTATED_KEY", value="new-value")
    export_data = _file_naming(PYTHON_NODE_SITE, beta, ["ROTATED_KEY"])

    response = _import(importer(SECRETS_USE_CREATE), PYTHON_NODE_SITE.import_url, export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    imported = PYTHON_NODE_SITE.imported_code(response.data)
    assert list(imported.secrets.values_list("pk", flat=True)) == [live.pk]
    assert response.data["Secret"] == _secret_entry(reused=[live])
    assert response.data["missing_secrets"] == []


# ── a live secret the importer may not use ───────────────────────────────────


def _role_of(client):
    return OrganizationUser.objects.get(user=client.user).role


def test_a_secret_hidden_from_the_importer_is_reported_exactly_as_an_absent_one(
    importer, acme, beta
):
    secret = _secret(acme, "GUESSED_KEY")
    export_data = _file_naming(PYTHON_NODE_SITE, beta, ["GUESSED_KEY"])
    client = importer(SECRETS_USE)
    give_rule(_role_of(client), secret, 0)

    def review_and_import():
        inspected = _inspect(client, GRAPH_INSPECT_URL, export_data)
        imported = _import(client, PYTHON_NODE_SITE.import_url, export_data)
        assert imported.status_code == status.HTTP_200_OK, imported.content
        return inspected.data["secret_outcomes"], imported.data["missing_secrets"]

    hidden = review_and_import()
    Secret.objects.filter(pk=secret.pk).update(name="ANOTHER_KEY")
    absent = review_and_import()

    assert hidden == absent == (
        {"GUESSED_KEY": "not_found"},
        [_missing(PYTHON_NODE_SITE, "GUESSED_KEY", "not_found")],
    )
    assert not secret.python_codes.exists()


def test_a_secret_the_importer_may_view_but_not_use_is_not_bound(importer, acme, beta):
    secret = _secret(acme, "VIEWED_KEY")
    export_data = _file_naming(PYTHON_NODE_SITE, beta, ["VIEWED_KEY"])
    client = importer(SECRETS_USE_CREATE)
    give_rule(_role_of(client), secret, Permission.READ)

    inspected = _inspect(client, GRAPH_INSPECT_URL, export_data)
    imported = _import(client, PYTHON_NODE_SITE.import_url, export_data)

    assert imported.status_code == status.HTTP_200_OK, imported.content
    assert imported.data["missing_secrets"] == [
        _missing(PYTHON_NODE_SITE, "VIEWED_KEY", "not_referenceable")
    ]
    assert inspected.data["secret_outcomes"] == {"VIEWED_KEY": "not_referenceable"}
    assert not secret.python_codes.exists()


# ── another request creating the same name ───────────────────────────────────


@pytest.mark.django_db(transaction=True)
def test_losing_the_placeholder_race_binds_the_secret_the_other_request_created(
    importer, acme, beta, sent_events, monkeypatch
):
    """Another request commits RACE_KEY after the import looked the name up and before it
    inserts the placeholder: the import binds that secret and goes on creating the rest."""
    original_create = secret_service.create
    competing = {}

    def create_after_another_request_did(**fields):
        if fields["name"] == "RACE_KEY" and not competing:

            def other_request():
                try:
                    competing["secret"] = original_create(
                        text="set-by-another-request", org_id=acme.id, name="RACE_KEY"
                    )
                finally:
                    connection.close()

            thread = threading.Thread(target=other_request)
            thread.start()
            thread.join(timeout=10)
        return original_create(**fields)

    monkeypatch.setattr(secret_service, "create", create_after_another_request_did)
    export_data = _file_naming(PYTHON_NODE_SITE, beta, ["RACE_KEY", "SECOND_KEY"])

    response = _import(importer(SECRETS_USE_CREATE), PYTHON_NODE_SITE.import_url, export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    [race_secret] = Secret.all_objects.filter(org=acme, name="RACE_KEY")
    assert race_secret.pk == competing["secret"].pk
    second_placeholder = Secret.objects.get(org=acme, name="SECOND_KEY")
    imported = PYTHON_NODE_SITE.imported_code(response.data)
    assert sorted(imported.secrets.values_list("pk", flat=True)) == sorted(
        [race_secret.pk, second_placeholder.pk]
    )
    # Only the placeholder this import inserted counts as created; the other request's secret
    # is not this import's to report as created.
    assert response.data["Secret"]["created"]["items"] == [
        {"id": second_placeholder.pk, "name": "SECOND_KEY"}
    ]
    assert response.data["missing_secrets"] == []
    assert [event.action for event in sent_events if event.target_name == "RACE_KEY"] == []


def test_a_failed_placeholder_insert_with_no_secret_of_that_name_is_not_swallowed(
    importer, acme, beta, monkeypatch
):
    def refused_insert(**fields):
        raise IntegrityError("duplicate key value violates unique constraint")

    monkeypatch.setattr(secret_service, "create", refused_insert)
    export_data = _file_naming(PYTHON_NODE_SITE, beta, ["RACE_KEY"])
    client = importer(SECRETS_USE_CREATE)
    before = _row_counts()

    with pytest.raises(IntegrityError):
        _import(client, PYTHON_NODE_SITE.import_url, export_data)

    assert _row_counts() == before


# ── callers that choose the binder ───────────────────────────────────────────


def test_saving_imported_code_without_a_chosen_binder_is_refused_and_saves_nothing(beta):
    file_code = PYTHON_NODE_SITE.file_code(_file_naming(PYTHON_NODE_SITE, beta, ["LIVE_KEY"]))
    codes_before = PythonCode.objects.count()

    with pytest.raises(RuntimeError):
        create_imported_python_code(
            file_code,
            IDMapper(),
            owner=SecretBindingOwner(
                entity_type=PYTHON_NODE_SITE.entity_type, name="reader", field="python_code"
            ),
        )

    assert PythonCode.objects.count() == codes_before


def test_no_secret_binding_leaves_the_codes_secrets_and_reports_nothing(acme):
    existing = _secret(acme, "EXISTING_KEY")
    _secret(acme, "NAMED_KEY")
    python_code = PythonCode.objects.create(code=_reads("EXISTING_KEY"))
    python_code.secrets.set([existing])
    binder = NoSecretBinding()

    binder.bind(
        python_code,
        ["NAMED_KEY", "MISSING_KEY"],
        owner=SecretBindingOwner(
            entity_type=PYTHON_NODE_SITE.entity_type, name="reader", field="python_code"
        ),
    )

    assert _bound_names(python_code) == ["EXISTING_KEY"]
    outcome = binder.outcome()
    _assert_no_secret_entry(outcome)
    assert outcome["missing_secrets"] == []
    assert not Secret.all_objects.filter(name="MISSING_KEY").exists()


# ── secrets:USE gate ─────────────────────────────────────────────────────────


def test_import_naming_secrets_without_use_is_refused_and_writes_nothing(
    site, importer, acme, beta
):
    _secret(acme, "LIVE_KEY")
    export_data = _file_naming(site, beta, ["LIVE_KEY", "MISSING_KEY"])
    client = importer(SECRETS_READ_CREATE)
    before = _row_counts()

    response = _import(client, site.import_url, export_data)

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert response.data["errors"][0]["code"] == REFUSAL_CODE
    assert _row_counts() == before


def test_an_import_job_naming_secrets_without_use_is_refused_at_upload(
    custom_role_member, acme, beta, tmp_path
):
    export_data = _file_naming(PYTHON_NODE_SITE, beta, ["LIVE_KEY"])
    user = custom_role_member(acme, _grants(SECRETS_READ_CREATE), "secret-job-uploader")

    with pytest.raises(CodeWithSecretsRequiresSecretsUsePermissionError):
        check_job_archive(
            _job_archive(tmp_path, export_data),
            main_entity=EntityType.GRAPH,
            user=user,
            org_id=acme.id,
        )


@pytest.mark.parametrize(
    ("entity_type", "malformed_value"),
    [
        pytest.param(EntityType.PYTHON_CODE_TOOL, "abc", id="a-string-for-a-list"),
        pytest.param(EntityType.PYTHON_CODE_TOOL, [5], id="a-number-for-an-entry"),
        pytest.param(EntityType.LLM_CONFIG, {"x": 1}, id="an-object-for-a-list"),
    ],
)
def test_a_malformed_job_archive_is_refused_at_upload_and_creates_no_job(
    custom_role_member, acme, beta, tmp_path, entity_type, malformed_value
):
    """The secrets:USE gate reads every entry before the job exists; an entity list of
    another shape is refused as malformed, not crashed on or taken for no names."""
    export_data = _file_naming(PYTHON_NODE_SITE, beta, ["LIVE_KEY"])
    export_data[entity_type] = malformed_value
    user = custom_role_member(acme, _grants(SECRETS_USE), "malformed-job-uploader")
    backend = FakeStorageBackend()

    with pytest.raises(ValidationError):
        TransferJobService().start_import(
            user=user,
            org_id=acme.id,
            entity_type=EntityType.GRAPH,
            settings=ImportSettings(),
            archive_path=_job_archive(tmp_path, export_data),
            store=TransferArchiveStore(backend=backend),
        )

    assert not TransferJob.objects.exists()
    assert backend.objects == {}


def test_an_import_job_run_naming_secrets_without_use_is_refused_and_writes_nothing(
    custom_role_member, acme, beta, tmp_path
):
    """The upload check is not the only gate: a job whose importer lost secrets:USE
    between upload and run is refused when it runs."""
    _secret(acme, "LIVE_KEY")
    export_data = _file_naming(PYTHON_NODE_SITE, beta, ["LIVE_KEY", "MISSING_KEY"])
    archive_path = _job_archive(tmp_path, export_data)
    user = custom_role_member(acme, _grants(SECRETS_READ_CREATE), "secret-job-runner")
    before = _row_counts()

    with pytest.raises(CodeWithSecretsRequiresSecretsUsePermissionError):
        _run_import_job(archive_path, user=user, org=acme)

    assert _row_counts() == before


def test_a_trusted_internal_import_binds_what_resolves_and_creates_no_secret(acme, beta):
    """An internal caller (no effective permissions) is not refused for naming secrets,
    but it creates no placeholder either: a missing name is reported as not found, and so
    is one only a binned secret holds."""
    live = _secret(acme, "LIVE_KEY")
    _secret(acme, "BINNED_KEY").delete()
    export_data = _file_naming(
        PYTHON_NODE_SITE, beta, ["LIVE_KEY", "MISSING_KEY", "BINNED_KEY"]
    )

    id_mapper, _ = ImportService(entity_registry).import_data(
        export_data, EntityType.GRAPH, org_id=acme.id, effective_permissions=None
    )

    [graph_id] = id_mapper.get_created_ids(EntityType.GRAPH)
    node = PythonNode.objects.select_related("python_code").get(graph_id=graph_id)
    assert list(node.python_code.secrets.values_list("pk", flat=True)) == [live.pk]
    outcome = id_mapper.secret_binder.outcome()
    assert outcome["Secret"] == _secret_entry(reused=[live])
    assert "created_secrets" not in outcome
    assert outcome["missing_secrets"] == [
        _missing(PYTHON_NODE_SITE, "MISSING_KEY", "not_found"),
        _missing(PYTHON_NODE_SITE, "BINNED_KEY", "not_found"),
    ]
    assert not Secret.all_objects.filter(name="MISSING_KEY").exists()
    assert Secret.all_objects.filter(org=acme, name="BINNED_KEY").count() == 1


def test_pasting_nodes_naming_secrets_without_use_is_refused_and_writes_nothing(
    importer, acme, beta
):
    source_node = PythonNode.objects.create(
        graph=Graph.objects.create(name="Paste source", org=beta),
        node_name="reader",
        python_code=PythonCode.objects.create(code=PLAIN_CODE),
    )
    export_data = _partial_export(source_node, EntityType.PYTHON_NODE)
    export_data[EntityType.PYTHON_NODE][0]["python_code"]["secret_names"] = ["MISSING_KEY"]
    target = Graph.objects.create(name="Paste target", org=acme)
    client = importer(SECRETS_READ_CREATE)
    before = _row_counts()

    response = _partial_import(client, target, export_data)

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert response.data["errors"][0]["code"] == REFUSAL_CODE
    assert _row_counts() == before


def test_pasting_nodes_whose_dependency_tool_names_secrets_without_use_is_refused(
    importer, acme, beta
):
    source_node = PythonNode.objects.create(
        graph=Graph.objects.create(name="Paste source", org=beta),
        node_name="plain",
        python_code=PythonCode.objects.create(code=PLAIN_CODE),
    )
    export_data = _partial_export(source_node, EntityType.PYTHON_NODE)
    assert not export_data[EntityType.PYTHON_NODE][0]["python_code"].get("secret_names")
    export_data[EntityType.PYTHON_CODE_TOOL] = _file_naming(TOOL_SITE, beta, ["TOOL_KEY"])[
        EntityType.PYTHON_CODE_TOOL
    ]
    target = Graph.objects.create(name="Paste target", org=acme)
    client = importer(SECRETS_READ_CREATE)
    before = _row_counts()

    response = _partial_import(client, target, export_data)

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert response.data["errors"][0]["code"] == REFUSAL_CODE
    assert _row_counts() == before


def test_a_file_with_an_empty_name_list_imports_without_any_secrets_permission(
    importer, acme, beta
):
    export_data = _file_naming(PYTHON_NODE_SITE, beta, [])

    response = _import(importer(NO_SECRETS), PYTHON_NODE_SITE.import_url, export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert not PYTHON_NODE_SITE.imported_code(response.data).secrets.exists()


# ── replace, paste, reuse ────────────────────────────────────────────────────


def test_replace_existing_leaves_exactly_the_files_bindings(importer, acme):
    old = _secret(acme, "OLD_KEY")
    new = _secret(acme, "NEW_KEY")
    graph = Graph.objects.create(name="Replaced flow", org=acme)
    python_code = PythonCode.objects.create(code=_reads("NEW_KEY"))
    python_code.secrets.set([old])
    PythonNode.objects.create(graph=graph, node_name="reader", python_code=python_code)
    export_data = _export(EntityType.GRAPH, graph.id, acme)
    [node] = _graph_nodes(export_data)
    node["python_code"]["secret_names"] = ["NEW_KEY"]

    response = _import(
        importer(SECRETS_USE),
        reverse("graphs-import-entity"),
        export_data,
        preserve_uuids=True,
        replace_existing=True,
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    reader = PythonNode.objects.select_related("python_code").get(graph_id=graph.pk)
    assert list(reader.python_code.secrets.values_list("pk", flat=True)) == [new.pk]


def test_pasted_nodes_show_their_bindings_and_a_placeholder_survives(importer, acme, beta):
    live = _secret(acme, "LIVE_KEY")
    source_node = PythonNode.objects.create(
        graph=Graph.objects.create(name="Paste source", org=beta),
        node_name="reader",
        python_code=PythonCode.objects.create(code=PLAIN_CODE),
    )
    export_data = _partial_export(source_node, EntityType.PYTHON_NODE)
    export_data[EntityType.PYTHON_NODE][0]["python_code"]["secret_names"] = [
        "LIVE_KEY",
        "MISSING_KEY",
    ]
    target = Graph.objects.create(name="Paste target", org=acme)

    response = _partial_import(importer(SECRETS_USE_CREATE), target, export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    placeholder = Secret.objects.get(org=acme, name="MISSING_KEY")
    [pasted] = response.data["content"]["python_node_list"]
    assert {(secret["id"], secret["name"]) for secret in pasted["python_code"]["secrets"]} == {
        (live.pk, "LIVE_KEY"),
        (placeholder.pk, "MISSING_KEY"),
    }
    # The paste response keeps entity types inside `summary`; `missing_secrets` sits beside it.
    assert response.data["summary"]["Secret"] == _secret_entry(created=[placeholder], reused=[live])
    _assert_no_secret_entry(response.data)
    assert response.data["missing_secrets"] == []


def test_pasting_without_create_reports_a_binned_name_as_not_found(importer, acme, beta):
    binned = _secret(acme, "BINNED_KEY")
    binned.delete()
    source_node = PythonNode.objects.create(
        graph=Graph.objects.create(name="Paste source", org=beta),
        node_name="reader",
        python_code=PythonCode.objects.create(code=PLAIN_CODE),
    )
    export_data = _partial_export(source_node, EntityType.PYTHON_NODE)
    export_data[EntityType.PYTHON_NODE][0]["python_code"]["secret_names"] = ["BINNED_KEY"]
    target = Graph.objects.create(name="Paste target", org=acme)

    response = _partial_import(importer(SECRETS_USE), target, export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    [pasted] = response.data["content"]["python_node_list"]
    assert pasted["python_code"]["secrets"] == []
    assert response.data["missing_secrets"] == [
        {
            "entity_type": EntityType.PYTHON_NODE.value,
            "name": "reader",
            "field": "python_code",
            "secret_name": "BINNED_KEY",
            "reason": "not_found",
        }
    ]
    _assert_no_secret_entry(response.data["summary"])
    _assert_no_secret_entry(response.data)
    assert list(Secret.all_objects.filter(org=acme, name="BINNED_KEY")) == [binned]


def test_a_reused_tool_keeps_its_own_bindings(importer, acme):
    existing_binding = _secret(acme, "EXISTING_KEY")
    _secret(acme, "OTHER_KEY")
    python_code = PythonCode.objects.create(code=_reads("EXISTING_KEY"))
    python_code.secrets.set([existing_binding])
    tool = PythonCodeTool.objects.create(
        name="Shared tool", description="reads a secret", python_code=python_code, org=acme
    )
    tool_entries = copy.deepcopy(_export(EntityType.PYTHON_CODE_TOOL, tool.id, acme))[
        EntityType.PYTHON_CODE_TOOL
    ]
    tool_entries[0]["python_code"]["secret_names"] = ["OTHER_KEY"]
    flow = Graph.objects.create(name="Flow with a tool", org=acme)
    PythonNode.objects.create(
        graph=flow, node_name="work", python_code=PythonCode.objects.create(code=PLAIN_CODE)
    )
    export_data = _export(EntityType.GRAPH, flow.id, acme)
    export_data[EntityType.PYTHON_CODE_TOOL] = tool_entries

    response = _import(importer(SECRETS_USE_CREATE), reverse("graphs-import-entity"), export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    reused = response.data[EntityType.PYTHON_CODE_TOOL]["reused"]["items"]
    assert [item["id"] for item in reused] == [tool.pk]
    assert _bound_names(PythonCodeTool.objects.get(pk=tool.pk).python_code) == ["EXISTING_KEY"]
    # The reused tool binds nothing in this import, so it adds nothing to the Secret entry.
    _assert_no_secret_entry(response.data)


# ── file shape and review ────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "malformed",
    [
        pytest.param("LIVE_KEY", id="a-string"),
        pytest.param({"name": "LIVE_KEY"}, id="an-object"),
        pytest.param([1], id="a-number-in-the-list"),
        pytest.param([None], id="a-null-in-the-list"),
        pytest.param([["LIVE_KEY"]], id="a-list-in-the-list"),
    ],
)
def test_a_malformed_name_list_is_refused_before_anything_is_written(
    importer, acme, beta, malformed
):
    _secret(acme, "LIVE_KEY")
    export_data = _file_naming(PYTHON_NODE_SITE, beta, malformed)
    before = _row_counts()

    response = _import(importer(SECRETS_USE_CREATE), PYTHON_NODE_SITE.import_url, export_data)

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert _row_counts() == before


GRAPH_INSPECT_URL = reverse("graphs-inspect-import")
TOOL_INSPECT_URL = "/api/python-code-tool/import/inspect/"


def _inspect(client, url, export_data):
    return client.post(
        url,
        {"file": data_to_json_file(data=export_data, filename="export.json")},
        format="multipart",
    )


def test_inspect_lists_a_flow_nodes_secret_names_per_code_field_and_a_tools_as_one_list(
    importer, beta
):
    graph = Graph.objects.create(name="Reviewed flow", org=beta)
    for node_name in ("reader", "plain"):
        PythonNode.objects.create(
            graph=graph, node_name=node_name, python_code=PythonCode.objects.create(code=PLAIN_CODE)
        )
    WebhookTriggerNode.objects.create(
        graph=graph, node_name="hook", python_code=PythonCode.objects.create(code=PLAIN_CODE)
    )
    ClassificationDecisionTableNode.objects.create(
        graph=graph,
        node_name="classifier",
        pre_python_code=PythonCode.objects.create(code=PLAIN_CODE),
        post_python_code=PythonCode.objects.create(code=PLAIN_CODE),
    )
    export_data = _export(EntityType.GRAPH, graph.id, beta)
    nodes_by_name = {node["node_name"]: node for node in _graph_nodes(export_data)}
    nodes_by_name["reader"]["python_code"]["secret_names"] = ["B_KEY", "A_KEY"]
    nodes_by_name["hook"]["python_code"]["secret_names"] = ["HOOK_KEY"]
    nodes_by_name["classifier"]["pre_python_code"]["secret_names"] = ["CDT_KEY"]
    nodes_by_name["classifier"]["post_python_code"]["secret_names"] = ["CDT_KEY", "API_KEY"]
    # A node with decision-table expressions and no code field.
    _graph_nodes(export_data).append(
        {
            "id": 9001,
            "node_name": "router",
            "node_type": "DecisionTableNode",
            "condition_groups": [{"group_name": "big", "expression": "variables['a'] > 1"}],
        }
    )
    export_data[EntityType.PYTHON_CODE_TOOL] = _file_naming(TOOL_SITE, beta, ["TOOL_KEY"])[
        EntityType.PYTHON_CODE_TOOL
    ]

    response = _inspect(importer(SECRETS_USE_CREATE), GRAPH_INSPECT_URL, export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    secret_names_by_item = {
        item.get("node_name", item.get("name")): item["secret_names"]
        for item in response.data["review_items"]
        if item["kind"] in ("flow_node", "python_code_tool")
    }
    assert secret_names_by_item == {
        "reader": {"python_code": ["A_KEY", "B_KEY"]},
        "plain": {"python_code": []},
        "hook": {"python_code": ["HOOK_KEY"]},
        "classifier": {"pre_python_code": ["CDT_KEY"], "post_python_code": ["API_KEY", "CDT_KEY"]},
        "router": {},
        TOOL_NAME: ["TOOL_KEY"],
    }


NAMES_WITH_EVERY_OUTCOME = ["BINNED_KEY", "LIVE_KEY", "MISSING_KEY", 'bad"name']


def _file_with_every_outcome(acme, beta) -> dict:
    """A flow file naming a live, a missing, a binned and an invalid name, in Acme's terms."""
    _secret(acme, "LIVE_KEY")
    _secret(acme, "BINNED_KEY").delete()
    graph = Graph.objects.create(name="Outcomes", org=beta)
    PythonNode.objects.create(
        graph=graph, node_name="reader", python_code=PythonCode.objects.create(code=PLAIN_CODE)
    )
    ClassificationDecisionTableNode.objects.create(
        graph=graph,
        node_name="classifier",
        pre_python_code=PythonCode.objects.create(code=PLAIN_CODE),
        post_python_code=PythonCode.objects.create(code=PLAIN_CODE),
    )
    export_data = _export(EntityType.GRAPH, graph.id, beta)
    nodes_by_name = {node["node_name"]: node for node in _graph_nodes(export_data)}
    nodes_by_name["reader"]["python_code"]["secret_names"] = ["LIVE_KEY", "MISSING_KEY"]
    nodes_by_name["classifier"]["pre_python_code"]["secret_names"] = ["BINNED_KEY"]
    nodes_by_name["classifier"]["post_python_code"]["secret_names"] = ['bad"name', "LIVE_KEY"]
    return export_data


@pytest.mark.parametrize(
    ("secrets_permissions", "creates_missing_secrets", "missing_outcome"),
    [
        pytest.param(SECRETS_USE_CREATE, True, "created", id="with-create"),
        pytest.param(SECRETS_USE, False, "not_found", id="without-create"),
    ],
)
def test_inspect_tells_what_the_import_would_do_with_each_name_and_writes_nothing(
    importer, acme, beta, secrets_permissions, creates_missing_secrets, missing_outcome
):
    export_data = _file_with_every_outcome(acme, beta)
    client = importer(secrets_permissions)
    before = _row_counts()

    response = _inspect(client, GRAPH_INSPECT_URL, export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["creates_missing_secrets"] is creates_missing_secrets
    assert response.data["secret_outcomes"] == {
        "LIVE_KEY": "bound",
        "MISSING_KEY": missing_outcome,
        "BINNED_KEY": missing_outcome,
        'bad"name': "invalid_name",
    }
    assert response.data["secret_names"] == NAMES_WITH_EVERY_OUTCOME
    assert _row_counts() == before
    assert not Secret.all_objects.filter(name="MISSING_KEY").exists()


@pytest.mark.parametrize(
    "secrets_permissions",
    [
        # Without READ the caller may not learn which secrets exist, nor create one.
        pytest.param(SECRETS_USE_CREATE_WITHOUT_READ, id="without-read"),
        # Without USE the import would be refused, so it would create nothing either;
        # inspect still answers, without outcomes.
        pytest.param(SECRETS_READ_CREATE, id="without-use"),
        pytest.param(NO_SECRETS, id="no-secrets-permission"),
    ],
)
def test_inspect_gives_a_caller_without_read_or_use_the_files_names_but_no_outcomes(
    importer, acme, beta, secrets_permissions
):
    export_data = _file_with_every_outcome(acme, beta)

    response = _inspect(importer(secrets_permissions), GRAPH_INSPECT_URL, export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["secret_outcomes"] is None
    # The same names whatever the caller may do, and whether or not a secret has them.
    assert response.data["secret_names"] == NAMES_WITH_EVERY_OUTCOME
    assert response.data["creates_missing_secrets"] is False
    assert response.data["review_items"]


def test_inspect_of_a_file_naming_no_secret_has_no_names_and_empty_outcomes(importer, beta):
    export_data = _file_naming(PYTHON_NODE_SITE, beta, [])

    response = _inspect(importer(SECRETS_USE_CREATE), GRAPH_INSPECT_URL, export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["secret_names"] == []
    assert response.data["secret_outcomes"] == {}
    assert response.data["creates_missing_secrets"] is True


def test_inspecting_a_tool_file_tells_the_outcome_of_the_tools_names(importer, acme, beta):
    _secret(acme, "TOOL_KEY")
    export_data = _file_naming(TOOL_SITE, beta, ["TOOL_KEY", "MISSING_KEY"])

    response = _inspect(importer(SECRETS_USE), TOOL_INSPECT_URL, export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    [tool_item] = [
        item for item in response.data["review_items"] if item["kind"] == "python_code_tool"
    ]
    assert tool_item["secret_names"] == ["MISSING_KEY", "TOOL_KEY"]
    assert response.data["secret_outcomes"] == {"TOOL_KEY": "bound", "MISSING_KEY": "not_found"}
    assert response.data["creates_missing_secrets"] is False


def test_inspect_leaves_out_the_names_of_a_tool_the_import_reuses_and_agrees_with_the_import(
    importer, acme, beta
):
    live = _secret(acme, "LIVE_KEY")
    # A tool Acme already has: the import reuses it, so the names the file gives it bind nothing.
    shared_tool = PythonCodeTool.objects.create(
        name="Shared tool",
        description="reads a secret",
        python_code=PythonCode.objects.create(code=_reads("OWN_KEY")),
        org=acme,
    )
    reused_tool_entries = copy.deepcopy(
        _export(EntityType.PYTHON_CODE_TOOL, shared_tool.id, acme)[EntityType.PYTHON_CODE_TOOL]
    )
    reused_tool_entries[0]["python_code"]["secret_names"] = ["NEW_KEY"]
    # A tool Acme lacks: the import creates it and binds its names.
    new_tool_entries = _file_naming(TOOL_SITE, beta, ["NEW_TOOL_KEY"])[EntityType.PYTHON_CODE_TOOL]
    export_data = _file_naming(PYTHON_NODE_SITE, beta, ["LIVE_KEY"])
    export_data[EntityType.PYTHON_CODE_TOOL] = [*reused_tool_entries, *new_tool_entries]
    client = importer(SECRETS_USE_CREATE)

    inspected = _inspect(client, GRAPH_INSPECT_URL, export_data)
    imported = _import(client, reverse("graphs-import-entity"), export_data)

    assert imported.status_code == status.HTTP_200_OK, imported.content
    reused_tools = imported.data[EntityType.PYTHON_CODE_TOOL]["reused"]["items"]
    assert [item["id"] for item in reused_tools] == [shared_tool.pk]
    created_placeholder = Secret.objects.get(org=acme, name="NEW_TOOL_KEY")
    assert imported.data["Secret"] == _secret_entry(created=[created_placeholder], reused=[live])
    assert imported.data["missing_secrets"] == []
    assert not Secret.all_objects.filter(name="NEW_KEY").exists()
    # The review promised exactly what the import then did: LIVE_KEY bound, NEW_TOOL_KEY created.
    assert inspected.status_code == status.HTTP_200_OK, inspected.content
    assert inspected.data["secret_outcomes"] == {"LIVE_KEY": "bound", "NEW_TOOL_KEY": "created"}


def test_inspect_of_a_tools_export_counts_a_tool_the_org_already_has_and_agrees_with_the_import(
    importer, acme
):
    """In a mixed tools export every tool is a main entity, so the import creates a copy of a
    tool Acme already has instead of reusing it, and binds the names the file gives it."""
    existing_tool = PythonCodeTool.objects.create(
        name=TOOL_NAME,
        description="reads a secret",
        python_code=PythonCode.objects.create(code=PLAIN_CODE),
        org=acme,
    )
    mcp_tool = McpTool.objects.create(
        name="Mcp tool", transport="https://example.com/mcp", tool_name="do_thing", org=acme
    )
    export_data = (
        ExportService(entity_registry)
        .export_selection(
            {
                EntityType.PYTHON_CODE_TOOL: [existing_tool.id],
                EntityType.MCP_TOOL: [mcp_tool.id],
            },
            main_entity=TOOLS_MAIN_ENTITY,
            org_id=acme.id,
            policy=UNRESTRICTED_EXPORT_POLICY,
        )
        .data
    )
    TOOL_SITE.file_code(export_data)["secret_names"] = ["TOOL_KEY"]
    client = importer(SECRETS_USE_CREATE)

    inspected = _inspect(client, "/api/tools/import/inspect/", export_data)
    imported = _import(client, "/api/tools/import/", export_data)

    assert imported.status_code == status.HTTP_200_OK, imported.content
    imported_code = TOOL_SITE.imported_code(imported.data)
    assert imported_code.pk != existing_tool.python_code_id
    assert _bound_names(imported_code) == ["TOOL_KEY"]
    assert inspected.status_code == status.HTTP_200_OK, inspected.content
    assert inspected.data["secret_outcomes"] == {"TOOL_KEY": "created"}


@pytest.mark.parametrize(
    ("file_venv_libs", "expected_outcomes"),
    [
        # Acme holds an identical environment: the import reuses it, and with it the tool
        # running there, which keeps its own bindings.
        pytest.param(None, {}, id="venv-reused"),
        # Other libraries: the import builds a new environment, which no existing tool runs
        # in, so it creates the tool too and binds its names.
        pytest.param(
            [{"name": "httpx", "specification": ">=0.29"}],
            {"TOOL_KEY": "created"},
            id="venv-created",
        ),
    ],
)
def test_inspect_counts_a_tools_names_only_when_the_import_would_not_reuse_its_venv(
    importer, acme, beta, sandbox, file_venv_libs, expected_outcomes
):
    acme_venv = upstream_venv(sandbox, acme, venv_id=4711)
    acme_tool = PythonCodeTool.objects.create(
        name="Venv tool",
        description="runs in a venv",
        python_code=PythonCode.objects.create(code=PLAIN_CODE, entrypoint="main", venv=acme_venv),
        org=acme,
    )
    tool_export = copy.deepcopy(_export(EntityType.PYTHON_CODE_TOOL, acme_tool.id, acme))
    tool_export[EntityType.PYTHON_CODE_TOOL][0]["python_code"]["secret_names"] = ["TOOL_KEY"]
    if file_venv_libs is not None:
        tool_export[EntityType.VENV][0]["libs"] = file_venv_libs
    export_data = _file_naming(PYTHON_NODE_SITE, beta, [])
    export_data[EntityType.PYTHON_CODE_TOOL] = tool_export[EntityType.PYTHON_CODE_TOOL]
    export_data[EntityType.VENV] = tool_export[EntityType.VENV]

    response = _inspect(importer(SECRETS_USE_CREATE), GRAPH_INSPECT_URL, export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["secret_outcomes"] == expected_outcomes


@pytest.mark.parametrize(
    "malformed_field",
    [
        pytest.param({"execution_timeout": "not-a-number"}, id="a-string-timeout"),
        pytest.param({"code": None}, id="null-code"),
    ],
)
def test_inspect_of_a_tool_with_malformed_code_still_answers_and_counts_its_names(
    importer, beta, malformed_field
):
    """The import refuses such a file before it binds anything; the review still answers,
    and does not take the tool for one the import would reuse."""
    tool_entries = _file_naming(TOOL_SITE, beta, ["TOOL_KEY"])[EntityType.PYTHON_CODE_TOOL]
    tool_entries[0]["python_code"].update(malformed_field)
    export_data = _file_naming(PYTHON_NODE_SITE, beta, [])
    export_data[EntityType.PYTHON_CODE_TOOL] = tool_entries

    response = _inspect(importer(SECRETS_USE), GRAPH_INSPECT_URL, export_data)

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["secret_outcomes"] == {"TOOL_KEY": "not_found"}


def test_inspect_by_a_caller_without_grants_queries_nothing(
    acme, beta, regular_user, django_assert_num_queries
):
    """Without READ and USE on secrets the review neither resolves names nor predicts which
    tools the import would reuse, so a file naming secrets costs no database query."""
    _secret(acme, "LIVE_KEY")
    PythonCodeTool.objects.create(
        name=TOOL_NAME,
        description="reads a secret",
        python_code=PythonCode.objects.create(code=PLAIN_CODE),
        org=acme,
    )
    export_data = _file_naming(PYTHON_NODE_SITE, beta, ["LIVE_KEY"])
    export_data[EntityType.PYTHON_CODE_TOOL] = _file_naming(TOOL_SITE, beta, ["TOOL_KEY"])[
        EntityType.PYTHON_CODE_TOOL
    ]
    upload = io.BytesIO(json.dumps(export_data).encode())
    no_grants = EffectivePermissions(is_superadmin=False, role=None, by_resource={})

    with django_assert_num_queries(0):
        result = ViewSetImportExportService(EntityType.GRAPH).inspect_entity(
            upload, org_id=acme.id, user=regular_user, effective_permissions=no_grants
        )

    assert result["secret_outcomes"] is None
    assert result["creates_missing_secrets"] is False
