"""A USER API key acts only in its own org: the X-Organization-Id header is never read.
A key of a dead org is refused in test_api_key_dead_org_auth."""

import pytest
from rest_framework.test import APIClient

from rbac.models import OrganizationUser
from tables.models import Graph
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

GRAPHS_URL = "/api/graphs/"
PROFILE_URL = "/api/profile/"
ORGS_PERMISSIONS_URL = "/api/permissions/me/orgs/"


@pytest.fixture
def member_of_both(member_only, beta, role_member):
    """Member of Acme (from `member_only`) and of Beta."""
    OrganizationUser.objects.create(user=member_only, org=beta, role=role_member)
    return member_only


@pytest.fixture(params=["member_of_both", "superadmin"])
def owner_of_both(request):
    """Reaches Acme and Beta, through membership or as a superadmin."""
    return request.getfixturevalue(request.param)


def _key_client(issue_api_key, user, org, header_org_id=None):
    raw_key, _ = issue_api_key(user=user, org=org)
    headers = {"HTTP_X_API_KEY": raw_key}
    if header_org_id is not None:
        headers["HTTP_X_ORGANIZATION_ID"] = header_org_id
    client = APIClient()
    client.credentials(**headers)
    return client


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("owner", "key_org", "header"),
    [
        ("member_of_both", "acme", None),
        ("member_of_both", "acme", "beta"),
        ("member_of_both", "acme", "not-a-number"),
        ("superadmin", "beta", "acme"),
    ],
    ids=["no-header", "other-org-header", "malformed-header", "superadmin-other-org-header"],
)
def test_key_lists_only_its_own_orgs_flows(request, issue_api_key, acme, beta, owner, key_org, header):
    Graph.objects.create(name="acme flow", org=acme)
    Graph.objects.create(name="beta flow", org=beta)
    orgs = {"acme": acme, "beta": beta}
    header_org_id = str(orgs[header].id) if header in orgs else header
    client = _key_client(issue_api_key, request.getfixturevalue(owner), orgs[key_org], header_org_id)

    response = client.get(GRAPHS_URL)

    assert response.status_code == 200, response.content
    assert [graph["name"] for graph in response.json()["results"]] == [f"{key_org} flow"]


@pytest.mark.django_db
def test_flow_assistant_with_key_acts_in_key_org_despite_header(issue_api_key, member_of_both, acme, beta):
    acme_flow = Graph.objects.create(name="acme flow", org=acme)
    client = _key_client(issue_api_key, member_of_both, acme, str(beta.id))

    response = client.get(f"/api/flow-assistants/{acme_flow.id}/conversations/")

    assert response.status_code == 200, response.content


@pytest.mark.django_db
def test_profile_with_key_reports_and_lists_only_the_key_org(issue_api_key, owner_of_both, acme, beta):
    client = _key_client(issue_api_key, owner_of_both, acme, str(beta.id))

    response = client.get(PROFILE_URL)

    assert response.status_code == 200, response.content
    body = response.json()
    assert body["active_organization_id"] == acme.id
    assert [membership["organization"]["id"] for membership in body["memberships"]] == [acme.id]


@pytest.mark.django_db
def test_orgs_permissions_with_key_list_only_the_key_org(issue_api_key, owner_of_both, acme, beta):
    client = _key_client(issue_api_key, owner_of_both, acme, str(beta.id))

    response = client.get(ORGS_PERMISSIONS_URL)

    assert response.status_code == 200, response.content
    body = response.json()
    assert [entry["org"]["id"] for entry in body["orgs"]] == [acme.id]
    assert body["is_superadmin"] is owner_of_both.is_superadmin
    assert "permissions" not in body
