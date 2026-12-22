"""The machine file access checks cost the same however large the folder or the save.

A folder row is checked against everything inside the folder, and a flow save checks
every node it carries; neither may read a row, or run a query, per item or per node. A
session start resolves file access in memory on the rows it already reads.
"""

import inspect
from contextlib import contextmanager
from pathlib import Path

import pytest
from agents.models.surface_models import (
    AgentInlineSurface,
    AgentInlineSurfaceStorageItem,
    InlineSurface,
    InlineSurfaceStorageItem,
    Surface,
    SurfaceStorageItem,
)
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework import status

from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.models import Graph, GraphStorageFilePermission, PythonCode, StorageFile
from tables.models.graph_models import AgentNode, PythonNode, TaskNode
from tables.services.copy_services.graph_copy_service import GraphCopyService
from tables.services.machine_file_access.ceiling import _ceiling_for_user
from tables.services.machine_file_access.file_access_resolution import resolve_list
from tests.entity_permission_fixtures import client_of, make_role, store
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.services_tests.test_run_rule_same_credentials import (  # noqa: F401
    EVERY_FLOW_ACTION,
    _chain,
    _run,
    _storage_settings,
    _storage_task_node,
    gateway,
    published,
)
from tests.services_tests.test_run_rule_same_credentials import _flow_row as _run_flow_row
from tests.services_tests.test_run_rule_same_credentials import _python_node as _run_python_node

ALLOW = "allow"
CODE = {"code": "def main(): return 1", "entrypoint": "main"}
FILE_ACTIONS = Permission.READ | Permission.CREATE | Permission.UPDATE | Permission.DELETE
_PACKAGE = str(Path("tables", "services", "machine_file_access"))


@contextmanager
def _machine_file_access_reads(module: str = ""):
    """Record each statement the machine file access package (or one module of it) runs.

    Each as (sql, rows it returned, the command the database ran: SELECT, INSERT, ...).
    """
    location = str(Path(_PACKAGE, module))
    statements: list[tuple[str, int, str]] = []

    def record(execute, sql, params, many, context):
        result = execute(sql, params, many, context)
        if any(location in frame.filename for frame in inspect.stack(context=0)):
            command = (context["cursor"].statusmessage or "").split(" ")[0]
            statements.append((sql, context["cursor"].rowcount, command))
        return result

    with connection.execute_wrapper(record):
        yield statements


def _reads(statements):
    return [sql for sql, _, command in statements if command == "SELECT"]


@pytest.fixture
def files_editor(django_user_model, acme):
    role = make_role(
        acme,
        "Files editor",
        **{
            ResourceType.FLOWS.value: int(
                Permission.READ | Permission.CREATE | Permission.UPDATE | Permission.DELETE
            ),
            ResourceType.SURFACES.value: int(Permission.READ | Permission.UPDATE),
            ResourceType.FILES.value: int(FILE_ACTIONS),
        },
    )
    user = django_user_model.objects.create_user(
        email="files-editor@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=role)
    return user


def _folder_holding(org, name, count):
    folder, *_ = store(org, f"{name}/", *(f"{name}/{index}.csv" for index in range(count)))
    return folder


@pytest.mark.django_db
def test_a_folder_row_costs_the_same_for_ten_or_a_thousand_items_the_saver_holds(
    acme, files_editor
):
    folders = {count: _folder_holding(acme, f"folder-{count}", count) for count in (10, 1000)}
    cost = {}
    for count, folder in folders.items():
        ceiling = _ceiling_for_user(files_editor, acme.id)
        with _machine_file_access_reads() as statements:
            ceiling.assert_may_pick(
                before={},
                after=resolve_list([(folder.path, "folder", ALLOW, ALLOW, ALLOW, ALLOW)]),
                picks={folder.path: "folder"},
            )
        cost[count] = (len(statements), sum(rows for _, rows, _ in statements))

    assert cost[10] == cost[1000]
    assert cost[1000][1] == 0


def _task_node(flow, surface, report, index):
    node = TaskNode.objects.create(graph=flow, node_name=f"task-{index}")
    node.surface_list.set([surface])
    InlineSurfaceStorageItem.objects.create(
        inline_surface=InlineSurface.objects.create(task_node=node),
        storage_file=report,
        can_view=ALLOW,
    )
    return node


def _agent_node(flow, surface, report, index):
    node = AgentNode.objects.create(graph=flow, node_name=f"agent-{index}")
    node.surface_list.set([surface])
    AgentInlineSurfaceStorageItem.objects.create(
        agent_inline_surface=AgentInlineSurface.objects.create(agent_node=node),
        storage_file=report,
        can_view=ALLOW,
    )
    return node


def _flow_row(flow, report):
    """The row of the flow's Flow files viewing `report`, added on first use."""
    row, _ = GraphStorageFilePermission.objects.get_or_create(
        graph=flow, storage_file=report, defaults={"permissions": int(Permission.READ)}
    )
    return row


def _python_node(flow, report, index):
    node = PythonNode.objects.create(
        graph=flow, node_name=f"code-{index}", python_code=PythonCode.objects.create(**CODE)
    )
    node.graph_storage_file_permissions.add(_flow_row(flow, report))
    return node


def _surface_node_item(node, surface, report):
    return {
        "id": node.pk,
        "graph": node.graph_id,
        "node_name": f"{node.node_name}-renamed",
        "surface_list": [surface.pk],
        "inline_surface": {"storage_items": [{"storage_file": report.pk, "can_view": ALLOW}]},
    }


def _python_node_item(node, report):
    return {
        "id": node.pk,
        "graph": node.graph_id,
        "node_name": f"{node.node_name}-renamed",
        "python_code": CODE,
        "graph_storage_file_permissions": [report.pk],
    }


def _reads_of_a_save(client, acme, count):
    flow = Graph.objects.create(name=f"flow-{count}", org=acme)
    report = store(acme, f"report-{count}.csv")[0]
    surface = Surface.objects.create(org=acme, name=f"Reports {count}")
    SurfaceStorageItem.objects.create(surface=surface, storage_file=report, can_view=ALLOW)
    task_nodes = [_task_node(flow, surface, report, index) for index in range(count)]
    agent_nodes = [_agent_node(flow, surface, report, index) for index in range(count)]
    python_nodes = [_python_node(flow, report, index) for index in range(count)]
    with _machine_file_access_reads() as statements:
        response = client.post(
            reverse("graphs-save-flow", args=[flow.pk]),
            {
                "save_version": flow.save_version,
                "task_node_list": [_surface_node_item(node, surface, report) for node in task_nodes],
                "agent_node_list": [
                    _surface_node_item(node, surface, report) for node in agent_nodes
                ],
                "python_node_list": [_python_node_item(node, report) for node in python_nodes],
            },
            format="json",
        )
    assert response.status_code == status.HTTP_200_OK, response.content
    return statements


@pytest.mark.django_db
def test_a_flow_save_reads_stored_file_access_rows_once_however_many_nodes(acme, files_editor):
    client = client_of(files_editor, acme)

    one = _reads_of_a_save(client, acme, 1)
    ten = _reads_of_a_save(client, acme, 10)

    assert _reads(one)
    assert len(_reads(ten)) == len(_reads(one)), _reads(ten)


def _ceiling_reads_of_a_copy(user, acme, count):
    flow = Graph.objects.create(name=f"copied-{count}", org=acme)
    reports = store(acme, *(f"copied-{count}/{index}.csv" for index in range(count)))
    surface = Surface.objects.create(org=acme, name=f"Copied {count}")
    for index, report in enumerate(reports):
        _python_node(flow, report, index)
        _task_node(flow, surface, report, index)
    with _machine_file_access_reads("ceiling.py") as statements:
        GraphCopyService().copy(flow, user=user)
    return statements


@pytest.mark.django_db
def test_a_flow_copy_judges_every_nodes_rows_in_one_ceiling_pass(acme, files_editor):
    one = _ceiling_reads_of_a_copy(files_editor, acme, 1)
    ten = _ceiling_reads_of_a_copy(files_editor, acme, 10)

    assert _reads(one)
    assert len(_reads(ten)) == len(_reads(one)), _reads(ten)


# The reads of file access rows a session start of the flow below costs.
SESSION_START_FILE_ACCESS_READS = 7


def _file_access_tables() -> list[str]:
    return [
        model._meta.db_table
        for model in (
            GraphStorageFilePermission,
            StorageFile,
            SurfaceStorageItem,
            InlineSurfaceStorageItem,
            AgentInlineSurfaceStorageItem,
            PythonNode.graph_storage_file_permissions.through,
        )
    ]


@pytest.mark.django_db
def test_a_session_start_reads_no_more_file_access_rows_to_resolve_them(  # noqa: F811
    acme, gateway, published
):
    flow = Graph.objects.create(name="session start reads", org=acme)
    folder = _run_flow_row(flow, "general_folder/", EVERY_FLOW_ACTION)
    _run_flow_row(flow, "general_folder/theory.txt", 0)
    agent = _storage_task_node(
        flow,
        {"general_folder/": {"can_list": ALLOW, "can_view": ALLOW, "can_edit": ALLOW}},
        acme,
        inline_rows={"general_folder/": {"can_edit": "deny"}},
    )
    _chain(flow, agent, _run_python_node(flow, "code", [folder]))
    tables = _file_access_tables()

    with CaptureQueriesContext(connection) as captured:
        _run(flow)

    reads = [
        query["sql"]
        for query in captured.captured_queries
        if query["sql"].lstrip().upper().startswith("SELECT")
        and any(f'"{table}"' in query["sql"] for table in tables)
    ]
    assert len(reads) <= SESSION_START_FILE_ACCESS_READS, reads
