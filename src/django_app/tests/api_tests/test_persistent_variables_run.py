import pytest
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.models.graph_models import Edge, EndNode, Graph, GraphOrganization, StartNode
from tables.models.session_models import Session
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.fixtures import redis_client_mock  # noqa: F401
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


@pytest.fixture
def org_client(regular_user, default_org):
    client = APIClient()
    client.force_authenticate(user=regular_user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(default_org.id))
    return client


def _flow(default_org, *, flag, org_paths, defaults, org_stored=None):
    graph = Graph.objects.create(
        name="run", org=default_org, enable_persistent_variables=flag
    )
    start_node = StartNode.objects.create(
        graph=graph,
        variables={
            "variables": defaults,
            "persistent_variables": {"organization": org_paths, "user": []},
        },
    )
    # run_session refuses a start node that leads nowhere.
    end_node = EndNode.objects.create(graph=graph, output_map={})
    Edge.objects.create(graph=graph, start_node_id=start_node.id, end_node_id=end_node.id)
    GraphOrganization.objects.create(graph=graph, persistent_variables=org_stored or {})
    return graph


@pytest.fixture
def runner_acme(custom_role_member, acme):
    """May run Acme's flows (flows read + use) but not edit them (no flows update)."""
    return custom_role_member(
        acme, {ResourceType.FLOWS: Permission.READ | Permission.USE}, "flow-runner-acme"
    )


@pytest.fixture
def counter_flow_acme(acme):
    return _flow(
        acme,
        flag=True,
        org_paths=["counter"],
        defaults={"counter": 0},
        org_stored={"counter": 5},
    )


def _run_counter_flow(client, graph, variables):
    resp = client.post(
        reverse("run-session"),
        {"graph_id": graph.id, "variables": variables},
        format="json",
    )
    assert resp.status_code == status.HTTP_201_CREATED, resp.content
    return Session.objects.get(id=resp.data["session_id"]).variables


@pytest.mark.django_db
@pytest.mark.parametrize(
    "payload, expected_extra",
    [
        ({"counter": 999, "topic": "news"}, {"topic": "news"}),
        ({"variables": {"variables": {"counter": 999}}}, {}),
    ],
    ids=["flat-override", "nested-variables-wrapper"],
)
def test_run_without_flows_update_takes_declared_org_value_from_storage(
    client_as, runner_acme, counter_flow_acme, redis_client_mock, payload, expected_extra
):
    variables = _run_counter_flow(client_as(runner_acme), counter_flow_acme, payload)

    assert variables["counter"] == 5
    for key, value in expected_extra.items():
        assert variables[key] == value


@pytest.mark.django_db
def test_run_as_member_with_flows_update_overrides_declared_org_value(
    client_as, member_only, counter_flow_acme, redis_client_mock
):
    variables = _run_counter_flow(client_as(member_only), counter_flow_acme, {"counter": 999})

    assert variables["counter"] == 999


@pytest.mark.django_db
def test_sub_flow_run_with_flows_update_key_takes_declared_org_value_from_storage(
    client_as, member_only, counter_flow_acme, redis_client_mock
):
    parent_session = Session.objects.create(
        graph=counter_flow_acme, status=Session.SessionStatus.RUN
    )
    resp = client_as(member_only).post(
        reverse("run-session"),
        {
            "graph_id": counter_flow_acme.id,
            "variables": {"counter": 999},
            "parent_session_id": parent_session.id,
        },
        format="json",
    )
    assert resp.status_code == status.HTTP_201_CREATED, resp.content

    assert Session.objects.get(id=resp.data["session_id"]).variables["counter"] == 5


@pytest.mark.django_db
def test_run_with_api_key_without_flows_update_takes_declared_org_value_from_storage(
    issue_api_key, runner_acme, counter_flow_acme, redis_client_mock
):
    raw_key, _ = issue_api_key(user=runner_acme)
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=raw_key)

    variables = _run_counter_flow(client, counter_flow_acme, {"counter": 999})

    assert variables["counter"] == 5


@pytest.mark.django_db
def test_run_with_flows_update_only_in_active_org_takes_stored_value(
    client_as, runner_acme, beta, role_member, counter_flow_acme, redis_client_mock
):
    OrganizationUser.objects.create(user=runner_acme, org=beta, role=role_member)
    client = client_as(runner_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(beta.id))

    variables = _run_counter_flow(client, counter_flow_acme, {"counter": 999})

    assert variables["counter"] == 5


@pytest.mark.django_db
def test_run_without_flows_update_cannot_seed_unstored_declared_path_through_domain_template(
    client_as, runner_acme, acme, redis_client_mock
):
    graph = _flow(
        acme,
        flag=True,
        org_paths=["counter"],
        defaults={"counter": "{seed}", "seed": ""},
        org_stored={},
    )

    variables = _run_counter_flow(client_as(runner_acme), graph, {"seed": "forged"})

    assert variables["counter"] == "{seed}"
    assert variables["seed"] == "forged"


@pytest.mark.django_db
@pytest.mark.parametrize("default_value", [0, None], ids=["zero", "null"])
def test_domain_save_seeds_storage_and_flips_flag(org_client, default_org, default_value):
    graph = Graph.objects.create(name="domain", org=default_org)
    GraphOrganization.objects.create(graph=graph)
    start_node = StartNode.objects.create(
        graph=graph, variables={"variables": {"counter": default_value}}
    )

    response = org_client.patch(
        reverse("startnode-detail", args=[start_node.id]),
        {
            "variables": {
                "variables": {"counter": default_value},
                "persistent_variables": {"organization": ["counter"], "user": []},
            }
        },
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    graph.refresh_from_db()
    assert graph.enable_persistent_variables is True
    assert GraphOrganization.objects.get(graph=graph).persistent_variables == {
        "counter": default_value
    }


@pytest.mark.django_db
def test_domain_save_rejects_undeclared_path(org_client, default_org):
    graph = Graph.objects.create(name="domain-bad", org=default_org)
    GraphOrganization.objects.create(graph=graph)
    sn = StartNode.objects.create(graph=graph, variables={"variables": {"counter": 0}})
    url = reverse("startnode-detail", args=[sn.id])
    resp = org_client.patch(
        url,
        {
            "variables": {
                "variables": {"counter": 0},
                "persistent_variables": {"organization": ["ghost"], "user": []},
            }
        },
        format="json",
    )
    assert resp.status_code == status.HTTP_400_BAD_REQUEST, resp.content
