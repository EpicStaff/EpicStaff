"""The machine file access checks cost the same however large the folder or the save.

A folder row is checked against everything inside the folder, and a flow save checks
every node it carries; neither may read a row, or run a query, per item or per node.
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
from django.urls import reverse
from rest_framework import status

from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.models import Graph, PythonCode
from tables.models.graph_models import AgentNode, PythonNode, TaskNode
from tables.models.node_storage_access_models import NodeStorageAccessItem, NodeStorageAccessList
from tables.services.machine_file_access.ceiling import _ceiling_for_user
from tests.entity_permission_fixtures import client_of, make_role, store
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

ALLOW = "allow"
CODE = {"code": "def main(): return 1", "entrypoint": "main"}
FILE_ACTIONS = Permission.READ | Permission.CREATE | Permission.UPDATE | Permission.DELETE
_PACKAGE = str(Path("tables", "services", "machine_file_access"))


@contextmanager
def _machine_file_access_reads():
    """Record each statement the machine file access package runs, with the rows it returned."""
    statements: list[tuple[str, int]] = []

    def record(execute, sql, params, many, context):
        result = execute(sql, params, many, context)
        if any(_PACKAGE in frame.filename for frame in inspect.stack(context=0)):
            statements.append((sql, context["cursor"].rowcount))
        return result

    with connection.execute_wrapper(record):
        yield statements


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
            ceiling.assert_holds_all([(folder.path, "folder", ALLOW, ALLOW, ALLOW, ALLOW)])
        cost[count] = (len(statements), sum(rows for _, rows in statements))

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


def _python_node(flow, report, index):
    access_list = NodeStorageAccessList.objects.create()
    NodeStorageAccessItem.objects.create(access_list=access_list, storage_file=report, can_view=ALLOW)
    return PythonNode.objects.create(
        graph=flow,
        node_name=f"code-{index}",
        python_code=PythonCode.objects.create(**CODE),
        storage_access_list=access_list,
    )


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
        "storage_access_list": [{"storage_file": report.pk, "can_view": ALLOW}],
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

    reads_of_one = [sql for sql, _ in one if sql.startswith("SELECT")]
    reads_of_ten = [sql for sql, _ in ten if sql.startswith("SELECT")]
    assert len(reads_of_ten) == len(reads_of_one), reads_of_ten
