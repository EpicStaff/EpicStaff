import pytest

from agents.models import Surface
from tables.models.python_models import PythonCode
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tools.models import PythonCodeTool

SURFACES_URL = "/api/surfaces/"


@pytest.fixture
def client(client_as, admin_acme, acme):
    api_client = client_as(admin_acme)
    api_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return api_client


@pytest.fixture
def python_tool(acme):
    return PythonCodeTool.objects.create(
        org=acme,
        name="connection-api-tool",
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


@pytest.mark.django_db
def test_surface_returns_connection_fields_and_keeps_the_id_on_update(client, python_tool):
    created = client.post(
        SURFACES_URL,
        {
            "name": "connection-api-surface",
            "python_tools": [
                {
                    "python_tool": python_tool.pk,
                    "mode": "allow",
                    "name": "production_db",
                    "description": "Read the production database.",
                    "settings": {"db_uri": "epicstaff_secret(prod_db)"},
                }
            ],
        },
        format="json",
    )
    assert created.status_code == 201, created.json()
    (connection,) = created.json()["python_tools"]
    assert connection["id"] is not None
    assert connection["name"] == "production_db"
    assert connection["description"] == "Read the production database."
    assert connection["settings"] == {"db_uri": "epicstaff_secret(prod_db)"}

    surface_id = created.json()["id"]
    updated = client.patch(
        f"{SURFACES_URL}{surface_id}/",
        {"python_tools": [{**connection, "name": "renamed_db"}]},
        format="json",
    )

    assert updated.status_code == 200, updated.json()
    (updated_connection,) = updated.json()["python_tools"]
    assert (updated_connection["id"], updated_connection["name"]) == (
        connection["id"],
        "renamed_db",
    )


@pytest.mark.django_db
def test_surface_rejects_a_connection_id_of_another_surface(client, acme, python_tool):
    other_surface = Surface.objects.create(org=acme, name="connection-api-other")
    foreign_connection = other_surface.python_tools.create(python_tool=python_tool, mode="allow")
    surface = Surface.objects.create(org=acme, name="connection-api-target")

    response = client.patch(
        f"{SURFACES_URL}{surface.pk}/",
        {
            "python_tools": [
                {"id": foreign_connection.pk, "python_tool": python_tool.pk, "mode": "allow"}
            ]
        },
        format="json",
    )

    assert response.status_code == 400, response.json()
    foreign_connection.refresh_from_db()
    assert foreign_connection.surface_id == other_surface.pk
