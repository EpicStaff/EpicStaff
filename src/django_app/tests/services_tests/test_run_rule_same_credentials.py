"""A run's storage credentials come from the flow's saved Flow files, picks and surfaces, and nothing else.

Spec 8.3: a flow runs identically for every user with Run on it. Only an allowed action
gives anything; in one list an item's own row decides, else the nearest folder row above
it. A code node gets the flow's Flow files at and under the rows it picks, a File
Extractor only View of them; an agent gets its surfaces, each resolved alone and merged
(deny, then allow, else nothing), where the flow's Flow files allow too. Exercised through
`run_session` with the real services and database; only the storage backend's admin API
(FakeStorageGateway) and the publish to crew are replaced. The minted policy is what
enforces the access, so it is what is asserted.
"""

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agents.models import Surface
from django.test import TestCase
from django.utils import timezone
from agents.models.surface_models import (
    InlineSurface,
    InlineSurfaceStorageItem,
    SurfacePythonTool,
    SurfaceStorageItem,
    ToolMode,
)
from rbac.models.enums import Permission
from src.shared.models.storage_scope import StorageAccessEntry, StorageAction
from storage_credentials.models import TemporaryStorageAccount
from tables.models import (
    Edge,
    FileExtractorNode,
    Graph,
    GraphStorageFilePermission,
    PythonCode,
    PythonNode,
    Session,
    StartNode,
    StorageFile,
    SubGraphNode,
    TaskNode,
)
from tables.services.machine_file_access.errors import MachineFileAccessTooLargeError
from tables.services.session_manager_service import SessionManagerService
from tables.services.trigger_spec import TriggerSpec
from tools.models import PythonCodeTool
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.machine_file_access_test_helpers import policy_allows as _can
from tests.services_tests.test_run_code_storage_credentials import (
    GATEWAY_PATH,
    ORG_CREDENTIALS_PATH,
    FakeStorageGateway,
)

GET, PUT, DELETE, LIST = "s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:ListBucket"
ALLOW, DENY, UNSET = "allow", "deny", "unset"
SURFACE_FLAGS = ("can_list", "can_view", "can_edit", "can_delete")
FLOW_LIST, FLOW_VIEW, FLOW_EDIT, FLOW_DELETE = (
    Permission.LIST,
    Permission.READ,
    Permission.UPDATE,
    Permission.DELETE,
)
EVERY_FLOW_ACTION = FLOW_LIST | FLOW_VIEW | FLOW_EDIT | FLOW_DELETE


@pytest.fixture(autouse=True)
def _storage_settings(settings):
    settings.STORAGE_BUCKET_NAME = "bucket"
    settings.STORAGE_TEMPORARY_POLICY_MAX_BYTES = 4096


@pytest.fixture
def gateway():
    fake = FakeStorageGateway()
    with (
        patch(GATEWAY_PATH, fake),
        patch(
            ORG_CREDENTIALS_PATH,
            return_value=SimpleNamespace(access_key="org-access", secret_key="org-secret"),
        ),
    ):
        yield fake


@pytest.fixture
def published(monkeypatch):
    published = []
    monkeypatch.setattr(
        SessionManagerService().redis_service,
        "publish_session_data",
        lambda **kwargs: published.append(kwargs) or 1,
    )
    return published


@pytest.fixture
def flow(acme):
    return Graph.objects.create(name="reads files", org=acme)


def _file(org, path: str) -> StorageFile:
    item_type = "folder" if path.endswith("/") else "file"
    return StorageFile.objects.create(org=org, name=path, path=path, item_type=item_type)


def _flow_row(flow, path: str, permissions) -> GraphStorageFilePermission:
    """A row of the flow's Flow files, its file found or created in the flow's organization."""
    storage_file = StorageFile.objects.filter(org=flow.org, path=path).first() or _file(
        flow.org, path
    )
    return GraphStorageFilePermission.objects.create(
        graph=flow, storage_file=storage_file, permissions=int(permissions)
    )


def _python_node(flow, name: str, picks=()) -> PythonNode:
    python_code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
    node = PythonNode.objects.create(graph=flow, node_name=name, python_code=python_code)
    node.graph_storage_file_permissions.add(*picks)
    return node


def _chain(flow, *nodes) -> None:
    start = StartNode.objects.create(graph=flow, variables={})
    for start_id, end_id in zip([start.pk, *[n.pk for n in nodes]], [n.pk for n in nodes], strict=False):
        Edge.objects.create(graph=flow, start_node_id=start_id, end_node_id=end_id)


def _run(flow, user=None) -> Session:
    # The session is published to crew once its transaction commits; the test's never does.
    # The same mechanism as pytest-django's `django_capture_on_commit_callbacks` fixture.
    with TestCase.captureOnCommitCallbacks(execute=True):
        session_id = SessionManagerService().run_session(
            graph_id=flow.pk, variables={}, user=user, trigger=TriggerSpec.manual()
        )
    return Session.objects.get(pk=session_id)


def _only_policy(gateway) -> dict:
    (created,) = gateway.created
    return created["policy"]


def _actions(policy: dict, effect: str, path: str, org) -> set[str]:
    resource = f"arn:aws:s3:::bucket/org_{org.pk}/{path}"
    return {
        action
        for statement in policy["Statement"]
        if statement["Effect"] == effect and resource in statement.get("Resource", [])
        for action in statement["Action"]
    }


def _object_resources(policy: dict) -> set[str]:
    return {
        resource
        for statement in policy["Statement"]
        if statement["Effect"] == "Allow" and "Condition" not in statement
        for resource in statement["Resource"]
        if resource != "arn:aws:s3:::bucket"
    }


def _storage_task_node(flow, surface_rows: dict[str, dict[str, str]], org, *, inline_rows=None) -> TaskNode:
    """A task node whose listed surface holds `surface_rows` and allows a python tool."""
    surface = Surface.objects.create(org=org, name=f"surface of {flow.name}", instructions="")
    for path, flags in surface_rows.items():
        storage_file = StorageFile.objects.filter(org=org, path=path).first() or _file(org, path)
        SurfaceStorageItem.objects.create(surface=surface, storage_file=storage_file, **flags)
    tool = PythonCodeTool.objects.create(
        name="file tool",
        description="",
        org=org,
        python_code=PythonCode.objects.create(code="def main(): pass"),
    )
    SurfacePythonTool.objects.create(surface=surface, python_tool=tool, mode=ToolMode.ALLOW)
    task_node = TaskNode.objects.create(graph=flow, node_name="task")
    task_node.surface_list.set([surface])
    if inline_rows:
        inline_surface = InlineSurface.objects.create(task_node=task_node)
        for path, flags in inline_rows.items():
            storage_file = StorageFile.objects.get(org=org, path=path)
            InlineSurfaceStorageItem.objects.create(
                inline_surface=inline_surface, storage_file=storage_file, **flags
            )
    return task_node


# ---- code nodes: exactly their picked rows -------------------------------------------


@pytest.mark.django_db
def test_same_flow_run_by_two_users_gets_the_same_credentials(
    acme, flow, gateway, published, admin_acme, member_only
):
    _chain(flow, _python_node(flow, "code", [_flow_row(flow, "reports/", FLOW_VIEW | FLOW_EDIT)]))

    sessions = [_run(flow, user=admin_acme), _run(flow, user=member_only)]

    policies = [
        json.dumps(created["policy"]).replace(f"sessions/{session.pk}/", "sessions/<own>/")
        for created, session in zip(gateway.created, sessions, strict=True)
    ]
    assert policies[0] == policies[1]
    assert _actions(json.loads(policies[0]), "Allow", "reports/*", acme) == {GET, PUT}
    stored = [TemporaryStorageAccount.objects.get(session=session) for session in sessions]
    assert [account.shared_actions for account in stored] == [["read", "write"], ["read", "write"]]


@pytest.mark.django_db
def test_code_node_gets_exactly_its_picked_rows_and_its_run_folder(acme, flow, gateway, published):
    picked = _flow_row(flow, "reports/q1.csv", FLOW_VIEW)
    _flow_row(flow, "archive/", EVERY_FLOW_ACTION)
    _chain(flow, _python_node(flow, "code", [picked]))

    session = _run(flow)

    assert _object_resources(_only_policy(gateway)) == {
        f"arn:aws:s3:::bucket/org_{acme.pk}/reports/q1.csv",
        f"arn:aws:s3:::bucket/org_{acme.pk}/sessions/{session.pk}/*",
    }


@pytest.mark.django_db
def test_a_python_node_in_a_subflow_gets_the_rows_it_picks_in_the_subflow(acme, flow, gateway, published):
    subflow = Graph.objects.create(name="sub reads files", org=acme)
    _chain(subflow, _python_node(subflow, "sub code", [_flow_row(subflow, "archive/", FLOW_VIEW)]))
    _chain(flow, SubGraphNode.objects.create(graph=flow, subgraph=subflow, node_name="subflow"))

    _run(flow)

    assert _actions(_only_policy(gateway), "Allow", "archive/*", acme) == {GET}
    (call,) = published
    (subflow_data,) = call["session_data"].unique_subgraph_list
    sub_code = subflow_data.data.python_node_list[0].python_code
    assert list(call["storage_credentials_by_access_key"]) == [sub_code.storage_access_key]


@pytest.mark.django_db
def test_file_extractor_gets_view_only_of_a_picked_row_with_every_action(acme, flow, gateway, published):
    node = FileExtractorNode.objects.create(
        graph=flow, node_name="extract", input_map={"file": "variables.file"}
    )
    node.graph_storage_file_permissions.add(_flow_row(flow, "docs/a.pdf", EVERY_FLOW_ACTION))
    _chain(flow, node)

    session = _run(flow)

    policy = _only_policy(gateway)
    assert _actions(policy, "Allow", "docs/a.pdf", acme) == {GET}
    # View of a single file is read by its key: the row's List gives no listing anywhere.
    assert [
        prefix
        for statement in policy["Statement"]
        if statement["Effect"] == "Allow" and statement["Action"] == [LIST]
        for prefix in statement["Condition"]["StringLike"]["s3:prefix"]
    ] == [f"org_{acme.pk}/sessions/{session.pk}/*"]


@pytest.mark.django_db
def test_nodes_picking_the_same_rows_share_one_account(acme, flow, gateway, published):
    shared = _flow_row(flow, "shared/", FLOW_VIEW)
    _chain(flow, _python_node(flow, "first", [shared]), _python_node(flow, "second", [shared]))

    session = _run(flow)

    assert len(gateway.created) == 1
    assert _actions(_only_policy(gateway), "Allow", "shared/*", acme) == {GET}
    assert TemporaryStorageAccount.objects.filter(session=session).count() == 1
    (call,) = published
    keys = {node.python_code.storage_access_key for node in call["session_data"].graph.python_node_list}
    assert len(keys) == 1


@pytest.mark.django_db
def test_a_list_only_row_starts_the_run_and_gives_the_sandbox_list(
    acme, flow, gateway, published
):
    _chain(flow, _python_node(flow, "code", [_flow_row(flow, "reports/", FLOW_LIST)]))

    _run(flow)

    policy = _only_policy(gateway)
    assert any(
        statement["Effect"] == "Allow"
        and statement["Action"] == [LIST]
        and f"org_{acme.pk}/reports/*" in statement["Condition"]["StringLike"]["s3:prefix"]
        for statement in policy["Statement"]
    )
    (call,) = published
    (credentials,) = call["storage_credentials_by_access_key"].values()
    assert credentials.shared_actions == [StorageAction.LIST]


# ---- agents: their surfaces intersected with the flow's Flow files ---------------------


@pytest.mark.django_db
def test_agent_tool_gets_its_surface_rows_capped_by_the_flow_files(acme, flow, gateway, published):
    _flow_row(flow, "reports/", FLOW_VIEW)
    _chain(flow, _storage_task_node(flow, {"reports/q1.csv": {"can_view": ALLOW, "can_edit": ALLOW}}, acme))

    session = _run(flow)

    policy = _only_policy(gateway)
    assert _actions(policy, "Allow", "reports/q1.csv", acme) == {GET}
    assert _object_resources(policy) == {
        f"arn:aws:s3:::bucket/org_{acme.pk}/reports/q1.csv",
        f"arn:aws:s3:::bucket/org_{acme.pk}/sessions/{session.pk}/*",
    }
    (call,) = published
    task_data = call["session_data"].graph.task_node_list[0]
    (credentials,) = call["storage_credentials_by_access_key"].values()
    assert task_data.storage_access_key in call["storage_credentials_by_access_key"]
    assert credentials.shared_actions == [StorageAction.READ]
    # The agent is told only what its credential allows: never Edit the flow does not give.
    assert [s3_file.path for s3_file in task_data.s3_files] == ["reports/q1.csv"]
    assert task_data.s3_files[0].metadata["flags"]["can_edit"] != ALLOW


@pytest.mark.django_db
def test_agent_in_a_flow_without_rows_reaches_no_file_and_is_told_of_none(acme, flow, gateway, published):
    _chain(flow, _storage_task_node(flow, {"archive/": {"can_view": ALLOW}}, acme))

    session = _run(flow)

    for created in gateway.created:
        assert _object_resources(created["policy"]) <= {
            f"arn:aws:s3:::bucket/org_{acme.pk}/sessions/{session.pk}/*"
        }
    (call,) = published
    assert call["session_data"].graph.task_node_list[0].s3_files == []


@pytest.mark.django_db
def test_inline_deny_row_narrows_the_agent_on_that_node(acme, flow, gateway, published):
    _flow_row(flow, "reports/", EVERY_FLOW_ACTION)
    _chain(
        flow,
        _storage_task_node(
            flow,
            {"reports/": {"can_view": ALLOW, "can_edit": ALLOW}},
            acme,
            inline_rows={"reports/": {"can_edit": DENY}},
        ),
    )

    _run(flow)

    policy = _only_policy(gateway)
    assert _can(policy, GET, f"org_{acme.pk}/reports/q1.csv")
    assert not _can(policy, PUT, f"org_{acme.pk}/reports/q1.csv")


@pytest.mark.django_db
@pytest.mark.parametrize("closed_file_flag", [UNSET, DENY])
def test_a_surface_file_row_decides_its_file_and_nothing_of_the_folder_reaches_the_agent(
    acme, flow, gateway, published, closed_file_flag
):
    """An unset row closes its file as a deny row does; only the allowed file reaches the agent."""
    _flow_row(flow, "general_folder/", EVERY_FLOW_ACTION)
    _chain(
        flow,
        _storage_task_node(
            flow,
            {
                "general_folder/": {
                    "can_list": UNSET,
                    "can_view": UNSET,
                    "can_edit": DENY,
                    "can_delete": DENY,
                },
                "general_folder/final_DB_structure1.md": dict.fromkeys(
                    SURFACE_FLAGS, closed_file_flag
                ),
                "general_folder/theory.txt": dict.fromkeys(SURFACE_FLAGS, ALLOW),
            },
            acme,
        ),
    )

    _run(flow)

    (call,) = published
    task_data = call["session_data"].graph.task_node_list[0]
    assert call["session_data"].storage_access_by_key[task_data.storage_access_key] == [
        StorageAccessEntry(
            path="general_folder/theory.txt",
            allowed_actions={StorageAction.READ, StorageAction.WRITE, StorageAction.DELETE},
            denied_actions=set(),
        )
    ]


@pytest.mark.django_db
@pytest.mark.parametrize("machine", ["agent", "code node picking the folder"])
def test_a_flow_files_row_with_nothing_ticked_closes_its_file_inside_a_ticked_folder(
    acme, flow, gateway, published, machine
):
    folder = _flow_row(flow, "general_folder/", FLOW_LIST | FLOW_VIEW)
    _flow_row(flow, "general_folder/theory.txt", 0)
    if machine == "agent":
        node = _storage_task_node(
            flow, {"general_folder/": dict.fromkeys(SURFACE_FLAGS, ALLOW)}, acme
        )
    else:
        node = _python_node(flow, "code", [folder])
    _chain(flow, node)

    _run(flow)

    policy = _only_policy(gateway)
    assert not _can(policy, GET, f"org_{acme.pk}/general_folder/theory.txt")
    assert _can(policy, GET, f"org_{acme.pk}/general_folder/notes.txt")


@pytest.mark.django_db
@pytest.mark.parametrize("binned_row_in", ["surface", "flow files"])
def test_a_row_of_a_binned_folder_gives_nothing_to_a_live_file_at_its_path(
    acme, flow, gateway, published, binned_row_in
):
    every_surface_flag = dict.fromkeys(SURFACE_FLAGS, ALLOW)
    binned_folder = _file(acme, "docs/")
    if binned_row_in == "surface":
        task_node = _storage_task_node(flow, {"docs/": every_surface_flag}, acme)
    else:
        _flow_row(flow, "docs/", EVERY_FLOW_ACTION)
    # The folder is in the recycle bin while a row still names it.
    StorageFile.all_objects.filter(pk=binned_folder.pk).update(
        active=False, soft_deleted_at=timezone.now()
    )
    _file(acme, "docs/")
    _file(acme, "docs/new.txt")
    if binned_row_in == "surface":
        _flow_row(flow, "docs/", EVERY_FLOW_ACTION)
    else:
        task_node = _storage_task_node(flow, {"docs/new.txt": every_surface_flag}, acme)
    _chain(flow, task_node)

    _run(flow)

    for created in gateway.created:
        assert not _can(created["policy"], GET, f"org_{acme.pk}/docs/new.txt")
    (call,) = published
    assert call["session_data"].graph.task_node_list[0].s3_files == []


@pytest.mark.django_db
def test_too_long_list_of_node_code_refuses_the_run_at_start(acme, flow, gateway, published):
    # Node code must get its account. Tools alone are best-effort: a session starts without
    # their storage (test_session_start_without_agent_tool_storage.py).
    invoices = [
        _flow_row(flow, f"reports/2026/invoice-{index:04}.pdf", FLOW_VIEW) for index in range(60)
    ]
    _chain(flow, _python_node(flow, "invoice reader", invoices))

    with pytest.raises(MachineFileAccessTooLargeError) as refusal:
        _run(flow)

    assert "'invoice reader" in str(refusal.value)
    assert "Too many single files — grant their folder instead" in str(refusal.value)
    assert gateway.created == []
    assert published == []
    assert Session.objects.get(graph=flow).status == Session.SessionStatus.ERROR
