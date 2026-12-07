import pytest
from django.contrib.auth import get_user_model

from rbac.models import OrganizationUser
from tables.models.graph_models import Graph, GraphOrganization, GraphOrganizationUser


@pytest.fixture
def graph_organization(default_org):
    graph = Graph.objects.create(name="persistent", org=default_org)
    yield GraphOrganization.objects.create(graph=graph, user_variables={"theme": "dark"})


@pytest.fixture
def graph_users(graph_organization, default_org, org_admin_role):
    graph_users = []
    for index in range(3):
        user = get_user_model().objects.create_user(
            email=f"flow-user-{index}@example.com", password="UserStrongPass123!"
        )
        membership = OrganizationUser.objects.create(
            user=user, org=default_org, role=org_admin_role
        )
        graph_users.append(
            GraphOrganizationUser.objects.create(
                graph=graph_organization.graph,
                organization_user=membership,
                persistent_variables={"theme": "light"},
            )
        )
    yield graph_users


@pytest.mark.parametrize("update_fields", [None, ["user_variables"]])
@pytest.mark.django_db
def test_saving_user_variables_seeds_new_keys_into_every_flow_user(
    graph_organization, graph_users, update_fields
):
    graph_organization.user_variables = {"theme": "dark", "language": "en"}

    graph_organization.save(update_fields=update_fields)

    for graph_user in graph_users:
        graph_user.refresh_from_db()
        assert graph_user.persistent_variables == {"theme": "light", "language": "en"}
