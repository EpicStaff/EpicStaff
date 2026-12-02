"""A secret marker in a python tool connection's settings hands that secret to the
tool at run time, so adding one needs secrets:USE, exactly like a marker in a
config's extra_headers. Keeping or removing a marker needs no permission."""

import pytest
from rest_framework.test import APIClient

from agents.models import Surface
from agents.services.inline_surface_service import InlineSurfaceService
from rbac.models.enums import Permission, ResourceType
from tables.models.graph_models import Graph, TaskNode
from tables.models.python_models import PythonCode, PythonCodeTool
from tables.services.secrets.exceptions import SecretUseDeniedError
from tables.services.secrets import secret_service
from tables.services.secrets.secret_use_checks import check_task_node_write
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

SURFACES_URL = "/api/surfaces/"
SURFACES_CRUD = Permission.CREATE | Permission.READ | Permission.UPDATE | Permission.DELETE
MARKER_SETTINGS = {"db_uri": "epicstaff_secret(prod_db)"}


def _client(user, org):
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


def _user_client(custom_role_user, org, email, secrets_permission):
    user = custom_role_user(
        org,
        email,
        {
            ResourceType.SECRETS: secrets_permission,
            ResourceType.SURFACES: SURFACES_CRUD,
            # A connection names its python tool, which needs View on that tool.
            ResourceType.TOOLS: Permission.READ,
        },
    )
    return _client(user, org)


@pytest.fixture
def no_use_client(custom_role_user, default_org):
    return _user_client(custom_role_user, default_org, "connection-nouse@example.com", Permission.READ)


@pytest.fixture
def use_client(custom_role_user, default_org):
    return _user_client(
        custom_role_user,
        default_org,
        "connection-use@example.com",
        Permission.READ | Permission.USE,
    )


@pytest.fixture
def prod_db_secret(default_org):
    # A custom role may name only a secret it can view in a marker.
    return secret_service.create(text="prod-db-connection-uri", org=default_org, name="prod_db")


@pytest.fixture
def python_tool(default_org):
    return PythonCodeTool.objects.create(
        org=default_org,
        name="connection-secret-tool",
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


@pytest.fixture
def surface_with_marker(default_org, python_tool):
    surface = Surface.objects.create(org=default_org, name="connection-secret-surface")
    connection = surface.python_tools.create(
        python_tool=python_tool, mode="allow", settings=MARKER_SETTINGS
    )
    return surface, connection


def _connection(python_tool, settings, connection_id=None):
    item = {"python_tool": python_tool.pk, "mode": "allow", "settings": settings}
    if connection_id is not None:
        item["id"] = connection_id
    return item


@pytest.mark.django_db
class TestSurfaceConnectionMarkers:
    def test_creating_with_a_marker_without_use_is_rejected(self, no_use_client, python_tool):
        response = no_use_client.post(
            SURFACES_URL,
            {"name": "marker-create", "python_tools": [_connection(python_tool, MARKER_SETTINGS)]},
            format="json",
        )

        assert response.status_code == 400, response.json()
        assert "python_tools" in response.json()["message"]
        assert not Surface.objects.filter(name="marker-create").exists()

    def test_creating_with_a_marker_with_use_is_allowed(
        self, use_client, python_tool, prod_db_secret
    ):
        response = use_client.post(
            SURFACES_URL,
            {"name": "marker-create", "python_tools": [_connection(python_tool, MARKER_SETTINGS)]},
            format="json",
        )

        assert response.status_code == 201, response.json()

    def test_keeping_a_marker_without_use_is_allowed(
        self, no_use_client, python_tool, surface_with_marker
    ):
        surface, connection = surface_with_marker

        response = no_use_client.patch(
            f"{SURFACES_URL}{surface.pk}/",
            {
                "instructions": "edited",
                "python_tools": [_connection(python_tool, MARKER_SETTINGS, connection.pk)],
            },
            format="json",
        )

        assert response.status_code == 200, response.json()

    def test_removing_a_marker_without_use_is_allowed(
        self, no_use_client, python_tool, surface_with_marker
    ):
        surface, connection = surface_with_marker

        response = no_use_client.patch(
            f"{SURFACES_URL}{surface.pk}/",
            {"python_tools": [_connection(python_tool, {"db_uri": "postgres://"}, connection.pk)]},
            format="json",
        )

        assert response.status_code == 200, response.json()

    def test_copying_a_marker_into_a_new_connection_without_use_is_rejected(
        self, no_use_client, python_tool, surface_with_marker
    ):
        surface, connection = surface_with_marker
        copy = {**_connection(python_tool, MARKER_SETTINGS), "name": "copy"}

        response = no_use_client.patch(
            f"{SURFACES_URL}{surface.pk}/",
            {"python_tools": [_connection(python_tool, MARKER_SETTINGS, connection.pk), copy]},
            format="json",
        )

        assert response.status_code == 400, response.json()
        assert surface.python_tools.count() == 1


@pytest.mark.django_db
class TestInlineSurfaceConnectionMarkers:
    @pytest.fixture
    def task_node(self, default_org):
        graph = Graph.objects.create(org=default_org, name="connection-secret-graph")
        return TaskNode.objects.create(graph=graph, node_name="connection-secret-node")

    def _inline_data(self, python_tool, settings, connection_id=None):
        item = {"python_tool": python_tool, "mode": "allow", "settings": settings}
        if connection_id is not None:
            item["id"] = connection_id
        return {"inline_surface": {"instructions": "", "python_tools": [item]}}

    def test_adding_a_marker_without_an_actor_is_rejected(self, task_node, python_tool):
        with pytest.raises(SecretUseDeniedError):
            check_task_node_write(None, task_node, self._inline_data(python_tool, MARKER_SETTINGS))

    def test_keeping_a_marker_needs_no_permission(self, task_node, python_tool):
        data = self._inline_data(python_tool, MARKER_SETTINGS)
        inline = InlineSurfaceService.apply(task_node=task_node, data=data["inline_surface"])
        connection_id = inline.python_tools.get().pk
        task_node.refresh_from_db()

        check_task_node_write(
            None, task_node, self._inline_data(python_tool, MARKER_SETTINGS, connection_id)
        )

    def test_removing_the_inline_surface_needs_no_permission(self, task_node):
        check_task_node_write(None, task_node, {"inline_surface": None})
