"""A run's storage credentials come from the machines' saved file access lists and nothing else.

Spec 8.3: a flow runs identically for every user with Run on it. Exercised through
`run_session` with the real services and database; only the storage backend's admin API
(FakeStorageGateway) and the publish to crew are replaced. The minted policy is what
enforces the lists, so it is what is asserted.
"""

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agents.models import Surface
from agents.models.surface_models import (
    InlineSurface,
    InlineSurfaceStorageItem,
    SurfacePythonTool,
    SurfaceStorageItem,
    ToolMode,
)
from src.shared.models.storage_scope import StorageAction
from storage_credentials.models import TemporaryStorageAccount
from tables.models import (
    Edge,
    FileExtractorNode,
    Graph,
    NodeStorageAccessItem,
    NodeStorageAccessList,
    PythonCode,
    PythonCodeTool,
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
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.services_tests.test_run_code_storage_credentials import (
    GATEWAY_PATH,
    ORG_CREDENTIALS_PATH,
    FakeStorageGateway,
)

GET, PUT, DELETE, LIST = "s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:ListBucket"
ALLOW, DENY = "allow", "deny"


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


def _access_list(org, rows: dict[str, dict[str, str]]) -> NodeStorageAccessList:
    access_list = NodeStorageAccessList.objects.create()
    for path, flags in rows.items():
        NodeStorageAccessItem.objects.create(access_list=access_list, storage_file=_file(org, path), **flags)
    return access_list


def _python_node(flow, name: str, access_list=None) -> PythonNode:
    python_code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
    return PythonNode.objects.create(
        graph=flow, node_name=name, python_code=python_code, storage_access_list=access_list
    )


def _chain(flow, *nodes) -> None:
    start = StartNode.objects.create(graph=flow, variables={})
    for start_id, end_id in zip([start.pk, *[n.pk for n in nodes]], [n.pk for n in nodes], strict=False):
        Edge.objects.create(graph=flow, start_node_id=start_id, end_node_id=end_id)


def _run(flow, user=None) -> Session:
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
    """A task node whose listed surface holds `surface_rows` and allows a storage python tool."""
    surface = Surface.objects.create(org=org, name=f"surface of {flow.name}", instructions="")
    for path, flags in surface_rows.items():
        SurfaceStorageItem.objects.create(surface=surface, storage_file=_file(org, path), **flags)
    tool = PythonCodeTool.objects.create(
        name="file tool",
        description="",
        use_storage=True,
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


@pytest.mark.django_db
def test_same_flow_run_by_two_users_gets_the_same_credentials(
    acme, flow, gateway, published, admin_acme, member_only
):
    _chain(flow, _python_node(flow, "code", _access_list(acme, {"reports/": {"can_view": ALLOW, "can_edit": ALLOW}})))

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
def test_agent_tool_gets_exactly_the_surface_rows(acme, flow, gateway, published):
    _chain(flow, _storage_task_node(flow, {"reports/q1.csv": {"can_view": ALLOW}}, acme))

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


@pytest.mark.django_db
def test_surface_file_not_attached_to_anything_is_still_reachable(acme, flow, gateway, published):
    _chain(flow, _storage_task_node(flow, {"archive/": {"can_view": ALLOW}}, acme))

    _run(flow)

    assert _actions(_only_policy(gateway), "Allow", "archive/*", acme) == {GET}


@pytest.mark.django_db
def test_inline_deny_row_narrows_the_agent_on_that_node(acme, flow, gateway, published):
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
    assert _actions(policy, "Allow", "reports/*", acme) == {GET}
    assert _actions(policy, "Deny", "reports/*", acme) == {PUT}


@pytest.mark.django_db
def test_a_python_node_in_a_subflow_gets_the_entries_of_its_own_list(acme, flow, gateway, published):
    subflow = Graph.objects.create(name="sub reads files", org=acme)
    _chain(subflow, _python_node(subflow, "sub code", _access_list(acme, {"archive/": {"can_view": ALLOW}})))
    _chain(flow, SubGraphNode.objects.create(graph=flow, subgraph=subflow, node_name="subflow"))

    _run(flow)

    assert _actions(_only_policy(gateway), "Allow", "archive/*", acme) == {GET}
    (call,) = published
    (subflow_data,) = call["session_data"].unique_subgraph_list
    sub_code = subflow_data.data.python_node_list[0].python_code
    assert list(call["storage_credentials_by_access_key"]) == [sub_code.storage_access_key]


@pytest.mark.django_db
def test_code_node_without_a_list_reaches_only_its_session_folder(acme, flow, gateway, published):
    _chain(flow, _python_node(flow, "code"))

    session = _run(flow)

    assert _object_resources(_only_policy(gateway)) == {
        f"arn:aws:s3:::bucket/org_{acme.pk}/sessions/{session.pk}/*"
    }


@pytest.mark.django_db
def test_file_extractor_gets_view_on_its_rows_only(acme, flow, gateway, published):
    node = FileExtractorNode.objects.create(
        graph=flow,
        node_name="extract",
        input_map={"file": "variables.file"},
        storage_access_list=_access_list(
            acme, {"docs/a.pdf": {"can_list": ALLOW, "can_view": ALLOW, "can_edit": ALLOW, "can_delete": ALLOW}}
        ),
    )
    _chain(flow, node)

    _run(flow)

    policy = _only_policy(gateway)
    assert _actions(policy, "Allow", "docs/a.pdf", acme) == {GET}


@pytest.mark.django_db
def test_identical_lists_share_one_account(acme, flow, gateway, published):
    shared = _file(acme, "shared/")
    nodes = []
    for name in ("first", "second"):
        access_list = NodeStorageAccessList.objects.create()
        NodeStorageAccessItem.objects.create(access_list=access_list, storage_file=shared, can_view=ALLOW)
        nodes.append(_python_node(flow, name, access_list))
    _chain(flow, *nodes)

    session = _run(flow)

    assert len(gateway.created) == 1
    assert TemporaryStorageAccount.objects.filter(session=session).count() == 1
    (call,) = published
    keys = {node.python_code.storage_access_key for node in call["session_data"].graph.python_node_list}
    assert len(keys) == 1


@pytest.mark.django_db
def test_too_long_combined_list_refuses_the_run_at_start(acme, flow, gateway, published):
    task_node = _storage_task_node(
        flow, {f"reports/2026/invoice-{index:04}.pdf": {"can_view": ALLOW} for index in range(30)}, acme
    )
    second_surface = Surface.objects.create(org=acme, name="more invoices", instructions="")
    for index in range(30, 60):
        SurfaceStorageItem.objects.create(
            surface=second_surface,
            storage_file=_file(acme, f"reports/2026/invoice-{index:04}.pdf"),
            can_view=ALLOW,
        )
    task_node.surface_list.add(second_surface)
    _chain(flow, task_node)

    with pytest.raises(MachineFileAccessTooLargeError) as refusal:
        _run(flow)

    assert "'task" in str(refusal.value)
    assert "Too many single files — grant their folder instead" in str(refusal.value)
    assert gateway.created == []
    assert published == []
    assert Session.objects.get(graph=flow).status == Session.SessionStatus.ERROR


@pytest.mark.django_db
def test_a_list_only_row_starts_the_run_and_keeps_list_out_of_the_sandbox_actions(
    acme, flow, gateway, published
):
    _chain(flow, _python_node(flow, "code", _access_list(acme, {"reports/": {"can_list": ALLOW}})))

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
    assert credentials.shared_actions == []
