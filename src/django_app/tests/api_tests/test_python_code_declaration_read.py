"""A PythonCode's declared secrets are readable over the API, names only."""

import pytest
from rest_framework.test import APIClient

from tables.models import PythonCode
from tables.models.graph_models import Graph, PythonNode
from rbac.models import Organization, OrganizationUser, Role
from rbac.models.enums import BuiltInRole
from tables.services.secrets import secret_service


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Org DeclRead")


@pytest.fixture
def admin_client(db, django_user_model, org):
    role = Role.objects.get(
        name=BuiltInRole.ORG_ADMIN, is_built_in=True, org__isnull=True
    )
    user = django_user_model.objects.create_user(
        email="declread_admin@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org, role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


@pytest.fixture
def secret(org):
    return secret_service.create(text="sk-declread", org=org, name="DECLREAD_KEY")


@pytest.fixture
def graph(org):
    return Graph.objects.create(name="DeclRead flow", org=org)


@pytest.fixture
def python_node(graph, secret):
    python_code = PythonCode.objects.create(
        code='def main(**kwargs):\n    return get_secret("DECLREAD_KEY")\n',
        entrypoint="main",
    )
    python_code.secrets.set([secret])
    return PythonNode.objects.create(
        graph=graph, node_name="reader", python_code=python_code
    )


@pytest.mark.django_db
class TestDeclarationIsReadable:
    def test_graph_detail_returns_declared_names_and_never_the_value(
        self, admin_client, graph, python_node, secret
    ):
        response = admin_client.get(f"/api/graphs/{graph.id}/")

        assert response.status_code == 200
        node = response.json()["python_node_list"][0]
        # Exact match: the secret value is never returned, only id and name.
        assert node["python_code"]["secrets"] == [
            {"id": secret.id, "name": "DECLREAD_KEY"}
        ]
