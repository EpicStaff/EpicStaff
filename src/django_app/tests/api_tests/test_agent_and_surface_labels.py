"""Agent labels and shared-surface labels: two separate, nestable, org-scoped label trees.

Covers the `agent-labels/` and `surface-labels/` endpoints (scope, nesting, permission,
org scoping), the `labels` list on agent definitions and surfaces (org- and scope-checked
ids, only shared surfaces carry labels) and that deleting a label keeps its items.
"""

import pytest

from agents.exceptions import SurfaceValidationError
from agents.models import AgentDefinition
from agents.models.surface_models import Surface
from agents.services.surface_service import SurfaceService
from rbac.models.enums import Permission, ResourceType
from tables.models.label_models import Label
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.error_envelope import error_text

pytestmark = pytest.mark.django_db

AGENT_LABELS_URL = "/api/agent-labels/"
SURFACE_LABELS_URL = "/api/surface-labels/"
AGENTS_URL = "/api/agent-definitions/"
SURFACES_URL = "/api/surfaces/"

LABEL_TREES = [
    pytest.param(AGENT_LABELS_URL, Label.Scope.AGENT, id="agent-labels"),
    pytest.param(SURFACE_LABELS_URL, Label.Scope.SURFACE, id="surface-labels"),
]


@pytest.fixture
def acme_client(client_as, admin_acme, acme):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


def _label(org, scope, name="Sales", parent=None):
    return Label.objects.create(name=name, org=org, scope=scope, parent=parent)


def _rows(response):
    body = response.data
    return body["results"] if isinstance(body, dict) and "results" in body else body


# ---- label endpoints ----


@pytest.mark.parametrize(("url", "scope"), LABEL_TREES)
def test_create_label_lands_in_its_tree_of_active_org(acme_client, acme, url, scope):
    response = acme_client.post(url, {"name": "Sales"}, format="json")

    assert response.status_code == 201
    label = Label.objects.get(pk=response.data["id"])
    assert (label.scope, label.org_id) == (scope, acme.id)


@pytest.mark.parametrize(("url", "scope"), LABEL_TREES)
def test_list_shows_only_its_tree_of_active_org(acme_client, acme, beta, url, scope):
    own = _label(acme, scope, name="Own")
    for other_scope in Label.Scope.values:
        if other_scope != scope:
            _label(acme, other_scope, name="Other tree")
    _label(beta, scope, name="Other org")

    response = acme_client.get(url)

    assert response.status_code == 200
    assert {row["id"] for row in _rows(response)} == {own.id}


@pytest.mark.parametrize(("url", "scope"), LABEL_TREES)
def test_label_nests_under_a_parent_of_its_own_tree(acme_client, acme, url, scope):
    parent = _label(acme, scope, name="Outer")

    response = acme_client.post(url, {"name": "Inner", "parent": parent.id}, format="json")

    assert response.status_code == 201
    child = Label.objects.get(pk=response.data["id"])
    assert (child.parent_id, child.scope) == (parent.id, scope)


# Agent and surface labels are separate trees: a parent from the other one is refused.
@pytest.mark.parametrize(
    ("url", "parent_scope"),
    [
        (AGENT_LABELS_URL, Label.Scope.SURFACE),
        (SURFACE_LABELS_URL, Label.Scope.AGENT),
    ],
)
def test_label_cannot_nest_under_a_parent_of_another_tree(acme_client, acme, url, parent_scope):
    parent = _label(acme, parent_scope, name="Outer")

    response = acme_client.post(url, {"name": "Inner", "parent": parent.id}, format="json")

    assert response.status_code == 400
    assert not Label.objects.filter(name="Inner").exists()


# Agent labels are gated by the agents permission, surface labels by the surfaces one.
@pytest.mark.parametrize(
    ("granted", "url", "expected_status"),
    [
        (ResourceType.AGENTS, AGENT_LABELS_URL, 201),
        (ResourceType.AGENTS, SURFACE_LABELS_URL, 403),
        (ResourceType.SURFACES, SURFACE_LABELS_URL, 201),
        (ResourceType.SURFACES, AGENT_LABELS_URL, 403),
    ],
)
def test_label_create_needs_the_permission_of_its_tree(
    client_as, custom_role_user, acme, granted, url, expected_status
):
    user = custom_role_user(
        acme, "labels-role@example.com", {granted: Permission.CREATE | Permission.READ}
    )
    client = client_as(user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = client.post(url, {"name": "Sales"}, format="json")

    assert response.status_code == expected_status
    assert Label.objects.filter(org=acme).count() == (1 if expected_status == 201 else 0)


@pytest.mark.parametrize(("url", "scope"), LABEL_TREES)
@pytest.mark.parametrize("method", ["get", "patch", "delete"])
def test_another_orgs_label_is_404(acme_client, beta, url, scope, method):
    beta_label = _label(beta, scope)

    response = getattr(acme_client, method)(
        f"{url}{beta_label.id}/", {"name": "Renamed"}, format="json"
    )

    assert response.status_code == 404
    beta_label.refresh_from_db()
    assert beta_label.name == "Sales"


# ---- agent definition labels ----


def test_agent_labels_are_set_kept_when_omitted_and_cleared(acme_client, acme):
    sales = _label(acme, Label.Scope.AGENT, name="Sales")
    support = _label(acme, Label.Scope.AGENT, name="Support", parent=sales)
    agent = AgentDefinition.objects.create(name="closer", org=acme)
    url = f"{AGENTS_URL}{agent.id}/"

    labelled = acme_client.patch(url, {"labels": [sales.id, support.id]}, format="json")
    untouched = acme_client.patch(url, {"description": "closes deals"}, format="json")
    cleared = acme_client.patch(url, {"labels": []}, format="json")

    assert labelled.status_code == 200
    assert sorted(labelled.data["labels"]) == sorted([sales.id, support.id])
    assert untouched.status_code == 200
    assert sorted(untouched.data["labels"]) == sorted([sales.id, support.id])
    assert cleared.status_code == 200
    assert cleared.data["labels"] == []
    assert not agent.labels.exists()


@pytest.mark.parametrize(
    ("org_fixture", "scope"),
    [
        ("beta", Label.Scope.AGENT),
        ("acme", Label.Scope.SURFACE),
        ("acme", Label.Scope.FLOW),
        ("acme", Label.Scope.TOOL),
    ],
    ids=["other-org", "surface-scope", "flow-scope", "tool-scope"],
)
def test_agent_label_from_another_org_or_tree_is_invalid_pk(
    request, acme_client, acme, org_fixture, scope
):
    label = _label(request.getfixturevalue(org_fixture), scope)

    response = acme_client.post(
        AGENTS_URL, {"name": "closer", "labels": [label.id]}, format="json"
    )

    assert response.status_code == 400
    assert "labels: Invalid pk" in error_text(response.data)
    assert not AgentDefinition.objects.filter(org=acme).exists()


# ---- surface labels ----


def test_shared_surface_labels_are_set_and_kept_when_omitted(acme_client, acme):
    sales = _label(acme, Label.Scope.SURFACE, name="Sales")
    created = acme_client.post(
        SURFACES_URL, {"name": "playbook", "labels": [sales.id]}, format="json"
    )
    url = f"{SURFACES_URL}{created.data['id']}/"

    untouched = acme_client.patch(url, {"instructions": "be brief"}, format="json")

    assert created.status_code == 201
    assert created.data["labels"] == [sales.id]
    assert untouched.status_code == 200
    assert untouched.data["labels"] == [sales.id]


def test_create_owned_surface_with_labels_is_400(acme_client, acme):
    label = _label(acme, Label.Scope.SURFACE)
    agent = AgentDefinition.objects.create(name="closer", org=acme)

    response = acme_client.post(
        SURFACES_URL,
        {"name": "playbook", "owner_agent": agent.id, "labels": [label.id]},
        format="json",
    )

    assert response.status_code == 400
    assert "labels" in {item["attr"] for item in response.data["errors"]}
    assert not Surface.objects.filter(org=acme).exists()


def test_patch_labels_onto_owned_surface_is_400(acme_client, acme):
    label = _label(acme, Label.Scope.SURFACE)
    agent = AgentDefinition.objects.create(name="closer", org=acme)
    surface = Surface.objects.create(name="playbook", org=acme, owner_agent=agent)

    response = acme_client.patch(
        f"{SURFACES_URL}{surface.id}/", {"labels": [label.id]}, format="json"
    )

    assert response.status_code == 400
    assert not surface.labels.exists()


def test_giving_labelled_shared_surface_an_owner_clears_its_labels(acme_client, acme):
    label = _label(acme, Label.Scope.SURFACE)
    agent = AgentDefinition.objects.create(name="closer", org=acme)
    surface = Surface.objects.create(name="playbook", org=acme)
    surface.labels.set([label])

    response = acme_client.patch(
        f"{SURFACES_URL}{surface.id}/", {"owner_agent": agent.id}, format="json"
    )

    assert response.status_code == 200
    assert response.data["owner_agent"] == agent.id
    assert response.data["labels"] == []
    assert not surface.labels.exists()


def test_labelling_surface_owned_since_validation_is_rejected(acme):
    label = _label(acme, Label.Scope.SURFACE)
    surface = Surface.objects.create(name="playbook", org=acme)
    stale_surface = Surface.objects.get(pk=surface.pk)
    agent = AgentDefinition.objects.create(name="closer", org=acme)
    Surface.objects.filter(pk=surface.pk).update(owner_agent=agent)

    with pytest.raises(SurfaceValidationError):
        SurfaceService.update_surface(
            instance=stale_surface, validated_data={"labels": [label]}, partial=True
        )

    surface.refresh_from_db()
    assert surface.owner_agent_id == agent.id
    assert not surface.labels.exists()


@pytest.mark.parametrize(
    ("org_fixture", "scope"),
    [("beta", Label.Scope.SURFACE), ("acme", Label.Scope.AGENT)],
    ids=["other-org", "agent-scope"],
)
def test_surface_label_from_another_org_or_tree_is_invalid_pk(
    request, acme_client, acme, org_fixture, scope
):
    label = _label(request.getfixturevalue(org_fixture), scope)

    response = acme_client.post(
        SURFACES_URL, {"name": "playbook", "labels": [label.id]}, format="json"
    )

    assert response.status_code == 400
    assert "labels: Invalid pk" in error_text(response.data)
    assert not Surface.objects.filter(org=acme).exists()


# ---- deleting a label ----


@pytest.mark.parametrize(("url", "scope"), LABEL_TREES)
def test_deleting_a_label_keeps_its_agents_and_surfaces(acme_client, acme, url, scope):
    label = _label(acme, scope)
    agent = AgentDefinition.objects.create(name="closer", org=acme)
    surface = Surface.objects.create(name="playbook", org=acme)
    (agent if scope == Label.Scope.AGENT else surface).labels.set([label])

    response = acme_client.delete(f"{url}{label.id}/")

    assert response.status_code == 204
    assert not Label.objects.filter(pk=label.id).exists()
    assert AgentDefinition.objects.filter(pk=agent.pk).exists()
    assert Surface.objects.filter(pk=surface.pk).exists()
    assert not agent.labels.exists()
    assert not surface.labels.exists()
