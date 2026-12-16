"""Two saves of one python tool, flow node, surface or agent in flight at once (spec 8.2).

The second save reads the row before the first commits. It must still be checked, and
must write, against what the first one left: otherwise it can restore a file access row,
a surface, a declared secret or `use_storage` the first one removed, or change code
under rows it was never checked for. Real threads, each with its own database connection; the first save's transaction
is held open until the second one waits on a lock, then committed.
"""

import threading
import time

import pytest
from agents.models import AgentDefinition
from agents.models.agent_models import AgentDefaultSurface, SurfacePlace
from agents.models.surface_models import (
    InlineSurface,
    InlineSurfaceStorageItem,
    Surface,
    SurfacePythonTool,
    SurfaceStorageItem,
)
from django.db import connection, transaction
from rest_framework import status

from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.models import Graph, PythonCode
from tables.models.graph_models import PythonNode, TaskNode
from tables.models.node_storage_access_models import NodeStorageAccessItem, NodeStorageAccessList
from tables.serializers.model_serializers import PythonCodeToolSerializer
from tables.services.secrets import secret_service
from tests.entity_permission_fixtures import (
    assert_use_denied,
    client_of,
    make_python_tool,
    make_role,
    store,
)
from tests.error_envelope import error_context, error_text
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

READ, CREATE, UPDATE, DELETE, USE = (
    Permission.READ,
    Permission.CREATE,
    Permission.UPDATE,
    Permission.DELETE,
    Permission.USE,
)
ALLOW = "allow"
ORIGINAL_CODE = "def main(): return 1"
OTHER_CODE = "def main(): return 2"
WAIT_SECONDS = 10


def _second_save_meets_the_first_uncommitted(first, second):
    """Run `first` in a transaction kept open until `second` waits on a lock, then commit it.

    `second` starts once `first` has written, so whatever it reads before waiting is the
    state before `first`. Returns both results; an exception in either is raised here.
    """
    results, errors = {}, []
    first_written, release_first = threading.Event(), threading.Event()
    second_backend = []

    def run_first():
        try:
            with transaction.atomic():
                results["first"] = first()
                first_written.set()
                release_first.wait(WAIT_SECONDS)
        except Exception as error:  # noqa: BLE001 - re-raised on the test's thread
            errors.append(error)
        finally:
            first_written.set()
            connection.close()

    def run_second():
        try:
            first_written.wait(WAIT_SECONDS)
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                second_backend.append(cursor.fetchone()[0])
            results["second"] = second()
        except Exception as error:  # noqa: BLE001 - re-raised on the test's thread
            errors.append(error)
        finally:
            second_backend.append(None)
            connection.close()

    first_thread = threading.Thread(target=run_first)
    second_thread = threading.Thread(target=run_second)
    first_thread.start()
    second_thread.start()
    deadline = time.monotonic() + WAIT_SECONDS
    while second_thread.is_alive() and time.monotonic() < deadline:
        if second_backend and second_backend[0] is not None and _waits_on_a_lock(
            second_backend[0]
        ):
            break
        time.sleep(0.02)
    release_first.set()
    first_thread.join(WAIT_SECONDS)
    second_thread.join(WAIT_SECONDS)
    if errors:
        raise errors[0]
    return results["first"], results["second"]


def _waits_on_a_lock(backend_pid: int) -> bool:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", [backend_pid]
        )
        row = cursor.fetchone()
    return row is not None and row[0] == "Lock"


def _member(django_user_model, org, role, email):
    user = django_user_model.objects.create_user(email=email, password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=org, role=role)
    return client_of(user, org)


@pytest.fixture
def report(acme):
    return store(acme, "report.csv")[0]


@pytest.fixture
def admin_client(admin_acme, acme):
    return client_of(admin_acme, acme)


# ---- python tool ----------------------------------------------------------------------


@pytest.fixture
def tool_editor_client(django_user_model, acme):
    """May edit tools and only view files."""
    role = make_role(
        acme,
        "Tool editor",
        **{
            ResourceType.TOOLS.value: int(READ | CREATE | UPDATE | DELETE),
            ResourceType.FILES.value: int(READ),
        },
    )
    return _member(django_user_model, acme, role, "tool-editor@example.com")


def _tool_reaching(report, org, *, use_storage):
    """The tool "CSV parser", allowed on an agent's surface that may edit `report`."""
    tool = make_python_tool("CSV parser", org=org, use_storage=use_storage)
    agent = AgentDefinition.objects.create(org=org, name="Accountant")
    surface = Surface.objects.create(org=org, name="Accountant surface", owner_agent=agent)
    SurfacePythonTool.objects.create(surface=surface, python_tool=tool, mode=ALLOW)
    SurfaceStorageItem.objects.create(
        surface=surface, storage_file=report, can_view=ALLOW, can_edit=ALLOW
    )
    return tool


def _patch_tool(client, tool, data):
    return client.patch(f"/api/python-code-tool/{tool.pk}/", data, format="json")


def _new_code():
    return {"python_code": {"code": OTHER_CODE, "entrypoint": "main"}}


@pytest.mark.django_db(transaction=True)
def test_a_tool_save_read_before_storage_was_turned_off_does_not_turn_it_back_on(
    tool_editor_client, acme, report
):
    tool = _tool_reaching(report, acme, use_storage=True)

    first, second = _second_save_meets_the_first_uncommitted(
        lambda: _patch_tool(tool_editor_client, tool, {"use_storage": False, **_new_code()}),
        lambda: _patch_tool(tool_editor_client, tool, {"description": "Parses CSV"}),
    )

    assert first.status_code == status.HTTP_200_OK, first.content
    assert second.status_code == status.HTTP_200_OK, second.content
    tool.refresh_from_db()
    tool.python_code.refresh_from_db()
    assert (tool.use_storage, tool.python_code.code, tool.description) == (
        False,
        OTHER_CODE,
        "Parses CSV",
    )


@pytest.mark.django_db(transaction=True)
def test_a_tool_code_edit_read_before_storage_was_turned_on_is_checked_against_storage_on(
    tool_editor_client, admin_client, acme, report
):
    tool = _tool_reaching(report, acme, use_storage=False)

    first, second = _second_save_meets_the_first_uncommitted(
        lambda: _patch_tool(admin_client, tool, {"use_storage": True}),
        lambda: _patch_tool(tool_editor_client, tool, _new_code()),
    )

    assert first.status_code == status.HTTP_200_OK, first.content
    assert second.status_code == status.HTTP_403_FORBIDDEN, second.content
    assert error_text(second.json()) == (
        "Can't edit 'CSV parser': it runs with file access you don't have"
    )
    tool.refresh_from_db()
    tool.python_code.refresh_from_db()
    assert (tool.use_storage, tool.python_code.code) == (True, ORIGINAL_CODE)


@pytest.mark.django_db
def test_a_tool_save_writes_only_the_columns_it_changes(acme):
    tool = make_python_tool("CSV parser", org=acme, use_storage=True)
    stale = type(tool).objects.get(pk=tool.pk)
    type(tool).objects.filter(pk=tool.pk).update(use_storage=False)

    serializer = PythonCodeToolSerializer(stale, data={"description": "Parses CSV"}, partial=True)
    serializer.is_valid(raise_exception=True)
    serializer.save()

    tool.refresh_from_db()
    assert (tool.use_storage, tool.description) == (False, "Parses CSV")


# ---- code node ------------------------------------------------------------------------


@pytest.fixture
def files_viewer_client(django_user_model, acme):
    """May edit flows and only view files."""
    role = make_role(
        acme,
        "Files viewer",
        **{
            ResourceType.FLOWS.value: int(READ | CREATE | UPDATE | DELETE),
            ResourceType.FILES.value: int(READ),
        },
    )
    return _member(django_user_model, acme, role, "files-viewer@example.com")


@pytest.fixture
def flow(acme):
    return Graph.objects.create(name="race-flow", org=acme)


GRANTED = {"can_view": ALLOW, "can_delete": ALLOW}


def _python_node(flow, *storage_files):
    """A python node whose list gives each of `storage_files` view and delete."""
    access_list = NodeStorageAccessList.objects.create()
    for storage_file in storage_files:
        NodeStorageAccessItem.objects.create(
            access_list=access_list, storage_file=storage_file, **GRANTED
        )
    return PythonNode.objects.create(
        graph=flow,
        node_name="code",
        python_code=PythonCode.objects.create(code=ORIGINAL_CODE, entrypoint="main"),
        storage_access_list=access_list,
    )


def _patch_node(client, node, data):
    return client.patch(f"/api/pythonnodes/{node.pk}/", data, format="json")


def _node_state(node):
    node.refresh_from_db()
    rows = list(
        NodeStorageAccessItem.objects.filter(access_list=node.storage_access_list_id).values_list(
            "storage_file__path", "can_view", "can_delete"
        )
    )
    return node.python_code.code, rows


def _code(code):
    return {"python_code": {"code": code, "entrypoint": "main"}}



@pytest.mark.django_db(transaction=True)
def test_a_node_save_read_before_its_rows_were_removed_cannot_put_them_back(
    files_viewer_client, flow, report
):
    node = _python_node(flow, report)
    row_as_stored = {"storage_file": report.pk, **GRANTED}

    first, second = _second_save_meets_the_first_uncommitted(
        lambda: _patch_node(
            files_viewer_client, node, {"storage_access_list": [], **_code(OTHER_CODE)}
        ),
        lambda: _patch_node(files_viewer_client, node, {"storage_access_list": [row_as_stored]}),
    )

    assert first.status_code == status.HTTP_200_OK, first.content
    assert second.status_code == status.HTTP_403_FORBIDDEN, second.content
    assert error_context(second.json())["denied_entities"] == [
        {"entity_type": "file", "id": report.pk, "name": "report.csv", "action": "delete"}
    ]
    assert _node_state(node) == (OTHER_CODE, [])


@pytest.mark.django_db(transaction=True)
def test_a_node_code_edit_read_before_rows_were_granted_is_checked_against_them(
    files_viewer_client, admin_client, flow, report
):
    node = _python_node(flow)
    granted_row = {"storage_file": report.pk, **GRANTED}

    # The second save sends back the code it read: unchanged for it, a change for the row.
    first, second = _second_save_meets_the_first_uncommitted(
        lambda: _patch_node(
            admin_client, node, {"storage_access_list": [granted_row], **_code(OTHER_CODE)}
        ),
        lambda: _patch_node(files_viewer_client, node, _code(ORIGINAL_CODE)),
    )

    assert first.status_code == status.HTTP_200_OK, first.content
    assert second.status_code == status.HTTP_403_FORBIDDEN, second.content
    assert _node_state(node) == (OTHER_CODE, [("report.csv", ALLOW, ALLOW)])


# ---- task node surfaces, shared surface, agent default surfaces, code secrets ----------


@pytest.fixture
def builder_client(django_user_model, acme):
    """Builds flows, agents, surfaces and tools; may only view files and secrets."""
    every_action = int(READ | CREATE | UPDATE | DELETE | USE)
    role = make_role(
        acme,
        "Flow builder",
        **{
            ResourceType.FLOWS.value: every_action,
            ResourceType.AGENTS.value: every_action,
            ResourceType.SURFACES.value: every_action,
            ResourceType.TOOLS.value: every_action,
            ResourceType.FILES.value: int(READ),
            ResourceType.SECRETS.value: int(READ),
        },
    )
    return _member(django_user_model, acme, role, "flow-builder@example.com")


@pytest.fixture
def reports_surface(acme, report):
    """The shared surface "Reports", which may edit "report.csv"."""
    surface = Surface.objects.create(org=acme, name="Reports")
    SurfaceStorageItem.objects.create(
        surface=surface, storage_file=report, can_view=ALLOW, can_edit=ALLOW
    )
    return surface


@pytest.fixture
def storage_tool(acme):
    return make_python_tool("Builder CSV parser", org=acme, use_storage=True)


def _allowed(tool):
    return [{"python_tool": tool.pk, "mode": ALLOW}]


@pytest.mark.django_db(transaction=True)
def test_a_task_node_save_read_before_its_surface_was_detached_cannot_attach_it_again(
    builder_client, flow, reports_surface, storage_tool
):
    node = TaskNode.objects.create(graph=flow, node_name="summarize")
    node.surface_list.set([reports_surface])
    url = f"/api/tasknodes/{node.pk}/"

    # Detached, the surface's rows no longer reach the node, so the storage tool is free.
    first, second = _second_save_meets_the_first_uncommitted(
        lambda: builder_client.patch(
            url,
            {"surface_list": [], "inline_surface": {"python_tools": _allowed(storage_tool)}},
            format="json",
        ),
        lambda: builder_client.patch(url, {"surface_list": [reports_surface.pk]}, format="json"),
    )

    assert first.status_code == status.HTTP_200_OK, first.content
    assert second.status_code == status.HTTP_403_FORBIDDEN, second.content
    assert list(node.surface_list.all()) == []


@pytest.mark.django_db(transaction=True)
def test_a_surface_save_read_before_its_rows_were_removed_cannot_put_them_back(
    builder_client, flow, report, reports_surface, storage_tool
):
    TaskNode.objects.create(graph=flow, node_name="summarize").surface_list.set([reports_surface])
    url = f"/api/surfaces/{reports_surface.pk}/"
    row_as_stored = {"storage_file": report.pk, "can_view": ALLOW, "can_edit": ALLOW}

    first, second = _second_save_meets_the_first_uncommitted(
        lambda: builder_client.patch(
            url, {"storage_items": [], "python_tools": _allowed(storage_tool)}, format="json"
        ),
        lambda: builder_client.patch(url, {"storage_items": [row_as_stored]}, format="json"),
    )

    assert first.status_code == status.HTTP_200_OK, first.content
    assert second.status_code == status.HTTP_403_FORBIDDEN, second.content
    assert not SurfaceStorageItem.objects.filter(surface=reports_surface).exists()


@pytest.mark.django_db(transaction=True)
def test_an_agent_save_read_before_its_default_surface_was_removed_cannot_put_it_back(
    builder_client, acme, reports_surface, storage_tool
):
    agent = AgentDefinition.objects.create(org=acme, name="Accountant")
    AgentDefaultSurface.objects.create(
        agent_definition=agent, surface=reports_surface, place=SurfacePlace.REALTIME
    )
    owned = Surface.objects.create(org=acme, name="Accountant surface", owner_agent=agent)
    agent_url = f"/api/agent-definitions/{agent.pk}/"

    def remove_the_default_surface_then_add_a_storage_tool():
        # Without "Reports" the agent's chat has no row, so the storage tool is free.
        removed = builder_client.patch(agent_url, {"default_surfaces": []}, format="json")
        tool_added = builder_client.patch(
            f"/api/surfaces/{owned.pk}/", {"python_tools": _allowed(storage_tool)}, format="json"
        )
        return removed, tool_added

    (removed, tool_added), second = _second_save_meets_the_first_uncommitted(
        remove_the_default_surface_then_add_a_storage_tool,
        lambda: builder_client.patch(
            agent_url,
            {"default_surfaces": [{"surface": reports_surface.pk, "place": "realtime"}]},
            format="json",
        ),
    )

    assert removed.status_code == status.HTTP_200_OK, removed.content
    assert tool_added.status_code == status.HTTP_200_OK, tool_added.content
    assert second.status_code == status.HTTP_403_FORBIDDEN, second.content
    assert not AgentDefaultSurface.objects.filter(agent_definition=agent).exists()


@pytest.mark.django_db(transaction=True)
def test_a_code_node_save_read_before_its_secret_was_dropped_cannot_declare_it_again(
    builder_client, acme, flow
):
    secret = secret_service.create(text="sk-race", org=acme, name="RACE_KEY")
    code = PythonCode.objects.create(code=ORIGINAL_CODE, entrypoint="main")
    code.secrets.set([secret])
    node = PythonNode.objects.create(graph=flow, node_name="code", python_code=code)
    url = f"/api/pythonnodes/{node.pk}/"

    # Code that declares nothing reads no secret, so it changes freely.
    first, second = _second_save_meets_the_first_uncommitted(
        lambda: builder_client.patch(
            url, {"python_code": {"code": OTHER_CODE, "secret_ids": []}}, format="json"
        ),
        lambda: builder_client.patch(
            url, {"python_code": {"secret_ids": [secret.id]}}, format="json"
        ),
    )

    assert first.status_code == status.HTTP_200_OK, first.content
    assert_use_denied(second, secret)
    code.refresh_from_db()
    assert (code.code, list(code.secrets(manager="all_objects").all())) == (OTHER_CODE, [])


# ---- two saves of different things, each reaching the other's rows ---------------------


@pytest.mark.django_db(transaction=True)
def test_a_node_attaching_a_surface_while_the_surface_gets_a_storage_tool_is_checked_with_it(
    builder_client, acme, flow, report, storage_tool
):
    # The task node's own surface may edit "report.csv"; the builder may only view it.
    node = TaskNode.objects.create(graph=flow, node_name="summarize")
    InlineSurfaceStorageItem.objects.create(
        inline_surface=InlineSurface.objects.create(task_node=node),
        storage_file=report,
        can_view=ALLOW,
        can_edit=ALLOW,
    )
    shared = Surface.objects.create(org=acme, name="Tools")

    # No machine uses "Tools" yet, so its storage tool is free; attaching "Tools" as read
    # before that commits adds no row and no storage tool.
    first, second = _second_save_meets_the_first_uncommitted(
        lambda: builder_client.patch(
            f"/api/surfaces/{shared.pk}/", {"python_tools": _allowed(storage_tool)}, format="json"
        ),
        lambda: builder_client.patch(
            f"/api/tasknodes/{node.pk}/", {"surface_list": [shared.pk]}, format="json"
        ),
    )

    assert first.status_code == status.HTTP_200_OK, first.content
    assert second.status_code == status.HTTP_403_FORBIDDEN, second.content
    assert list(node.surface_list.all()) == []
