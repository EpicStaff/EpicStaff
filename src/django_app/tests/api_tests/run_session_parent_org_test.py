"""
Tests for the org-ownership validation of `parent_session_id` on
POST /api/run-session/.

A `parent_session_id` must only be accepted when the parent Session's graph
belongs to the SAME organization as the graph/session being created. This
closes the vector where a tool (subflow_tool) could otherwise link -- and
later read back, via the recursion-guard walk over GET /api/sessions/<id>/ --
a session belonging to a different organization by simply passing its id as
parent_session_id.

NOTE: rewritten for RBAC org-scoping (main). Graph.org is now a
required FK (see migrations 0185/0186) and is the sole org boundary enforced
by `RunSession.post` -- the older `GraphOrganization` model is unrelated to
org ownership post-RBAC (it only carries persistent "user_variables" for a
flow) so it is no longer used to establish the org boundary in this test.
"""

import pytest

from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

from rbac.models import Organization, OrganizationUser, Role
from tables.models import Graph, Session
from tests.helpers import start_to_end_graph
from rbac.models.enums import BuiltInRole
from tests.fixtures import *  # noqa: F401,F403


@pytest.fixture
def role_member(db):
    return Role.objects.get(name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True)


@pytest.fixture
def org_a(db):
    return Organization.objects.create(name="parent-org-a")


@pytest.fixture
def org_b(db):
    return Organization.objects.create(name="parent-org-b")


@pytest.fixture
def member_a(db, django_user_model, org_a, role_member):
    user = django_user_model.objects.create_user(
        email="parent_session_member_a@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org_a, role=role_member)
    return user


@pytest.fixture
def auth_client(member_a, org_a):
    """A member of org_a only -- single-org membership needs no active-org
    header for the RBAC context resolver to pick org_a."""
    client = APIClient()
    client.force_authenticate(user=member_a)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org_a.id))
    return client


@pytest.fixture
def graph_in_org_a(org_a: Organization) -> Graph:
    return start_to_end_graph("graph-in-org-a", org_a)


@pytest.fixture
def graph_in_org_b(org_b: Organization) -> Graph:
    return start_to_end_graph("graph-in-org-b", org_b)


@pytest.fixture
def session_in_org_a(graph_in_org_a) -> Session:
    return Session.objects.create(
        graph=graph_in_org_a, status=Session.SessionStatus.END
    )


@pytest.fixture
def session_in_org_b(graph_in_org_b) -> Session:
    return Session.objects.create(
        graph=graph_in_org_b, status=Session.SessionStatus.END
    )


def _run_with_parent(client, graph: Graph, parent_session_id: int):
    return client.post(
        reverse("run-session"),
        {"graph_id": graph.pk, "variables": {}, "parent_session_id": parent_session_id},
        format="json",
    )


def _other_org_parent(request, org_a) -> int:
    return request.getfixturevalue("session_in_org_b").pk


def _missing_parent(request, org_a) -> int:
    return 999_999


def _parent_of_a_binned_flow(request, org_a) -> int:
    binned_parent_flow = start_to_end_graph("binned-parent-flow", org_a)
    parent_session = Session.objects.create(
        graph=binned_parent_flow, status=Session.SessionStatus.RUN
    )
    binned_parent_flow.delete()
    return parent_session.pk


@pytest.mark.django_db
@pytest.mark.parametrize(
    "make_parent", [_other_org_parent, _missing_parent, _parent_of_a_binned_flow]
)
def test_parent_session_outside_the_org_is_refused_the_same_way(
    request, auth_client, redis_client_mock, graph_in_org_a, org_a, make_parent
):
    """Another org's session answers exactly like a missing one, so ids cannot be probed."""
    parent_session_id = make_parent(request, org_a)

    response = _run_with_parent(auth_client, graph_in_org_a, parent_session_id)

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert response.data["errors"][0]["code"] == "parent_session_not_found"
    assert not Session.objects.filter(graph=graph_in_org_a).exists()


@pytest.mark.django_db
def test_same_org_parent_session_id_is_accepted(
    auth_client, redis_client_mock, graph_in_org_a, session_in_org_a
):
    response = _run_with_parent(auth_client, graph_in_org_a, session_in_org_a.pk)

    assert response.status_code == status.HTTP_201_CREATED, response.content
    new_session = Session.objects.get(pk=response.data["session_id"])
    assert new_session.parent_session_id == session_in_org_a.pk
