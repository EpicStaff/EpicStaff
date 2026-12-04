"""Combining python tool connections: deny removes a tool's every connection, equal
connections are listed once, and two different connections may not reach the agent
under one tool name, neither at run time nor when a node is saved."""

from __future__ import annotations

import pytest

from agents.exceptions import SurfaceValidationError
from agents.models.surface_models import Surface
from agents.services.surface_combine_service import SurfaceCombineService
from tables.models.graph_models import Graph
from tables.models.python_models import PythonCode, PythonCodeTool


def _tool(org, name):
    return PythonCodeTool.objects.create(
        org=org,
        name=name,
        description="test",
        python_code=PythonCode.objects.create(code="def main(): pass"),
        variables=[
            {
                "name": "db_uri",
                "type": "string",
                "input_type": "user_input",
                "required": False,
                "default_value": None,
                "description": "",
            }
        ],
    )


def _surface(*connections, name="catalog"):
    return {"name": name, "python_tools": list(connections)}


def _allow(tool, name="", settings=None):
    return {
        "python_tool": tool.pk,
        "mode": "allow",
        "name": name,
        "description": "",
        "settings": settings or {},
    }


def _deny(tool):
    return {"python_tool": tool.pk, "mode": "deny"}


@pytest.fixture
def database_tool(default_org):
    return _tool(default_org, "Database Search")


@pytest.fixture
def web_tool(default_org):
    return _tool(default_org, "Web Search")


@pytest.mark.django_db
class TestCombinePythonToolConnections:
    def test_deny_removes_every_connection_of_the_tool(self, database_tool, web_tool):
        combined = SurfaceCombineService.combine_python_tools(
            [
                _surface(_allow(database_tool, "prod"), _allow(database_tool, "stage")),
                _surface(_deny(database_tool), _allow(web_tool)),
            ]
        )

        assert [(entry["python_tool"], entry["mode"]) for entry in combined] == [
            (web_tool.pk, "allow"),
            (database_tool.pk, "deny"),
        ]

    def test_connections_of_one_tool_with_own_names_are_all_kept(self, database_tool):
        combined = SurfaceCombineService.combine_python_tools(
            [
                _surface(_allow(database_tool, "prod", {"db_uri": "a"})),
                _surface(_allow(database_tool, "stage", {"db_uri": "b"})),
            ]
        )

        assert [entry["name"] for entry in combined] == ["prod", "stage"]

    def test_equal_connections_from_two_surfaces_are_listed_once(self, database_tool):
        connection = _allow(database_tool, settings={"db_uri": "a"})

        combined = SurfaceCombineService.combine_python_tools(
            [_surface(connection), _surface(dict(connection))]
        )

        assert combined == [connection]

    def test_different_unnamed_connections_of_one_tool_conflict(self, database_tool):
        with pytest.raises(SurfaceValidationError) as raised:
            SurfaceCombineService.combine_python_tools(
                [
                    _surface(_allow(database_tool, settings={"db_uri": "a"}), name="first"),
                    _surface(_allow(database_tool, settings={"db_uri": "b"}), name="second"),
                ]
            )

        message = str(raised.value.detail["python_tools"])
        assert "'first'" in message and "'second'" in message and "Database_Search" in message

    def test_connection_named_like_another_tool_conflicts(self, database_tool, web_tool):
        with pytest.raises(SurfaceValidationError):
            SurfaceCombineService.combine_python_tools(
                [_surface(_allow(web_tool)), _surface(_allow(database_tool, "Web Search"))]
            )


@pytest.mark.django_db
class TestNodeSaveChecksToolNames:
    @pytest.fixture
    def graph(self, default_org):
        return Graph.objects.create(org=default_org, name="connection-combine-graph")

    @pytest.fixture
    def shared_surface(self, default_org, database_tool):
        surface = Surface.objects.create(org=default_org, name="shared-db")
        surface.python_tools.create(
            python_tool=database_tool, mode="allow", settings={"db_uri": "a"}
        )
        return surface

    def _post_node(self, auth_client, graph, surface, inline_settings):
        return auth_client.post(
            "/api/tasknodes/",
            {
                "graph": graph.pk,
                "node_name": "connection-combine-node",
                "surface_list": [surface.pk],
                "inline_surface": {
                    "python_tools": [
                        {
                            "python_tool": surface.python_tools.get().python_tool_id,
                            "mode": "allow",
                            "settings": inline_settings,
                        }
                    ]
                },
            },
            format="json",
        )

    def test_conflicting_tool_names_reject_the_save(self, auth_client, graph, shared_surface):
        response = self._post_node(auth_client, graph, shared_surface, {"db_uri": "b"})

        assert response.status_code == 400, response.json()
        assert not graph.task_node_list.exists()

    def test_the_same_connection_twice_saves(self, auth_client, graph, shared_surface):
        response = self._post_node(auth_client, graph, shared_surface, {"db_uri": "a"})

        assert response.status_code == 201, response.json()
