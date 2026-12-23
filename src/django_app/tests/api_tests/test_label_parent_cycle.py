import pytest
from rest_framework.test import APIClient

from tables.models import Graph
from tables.models.label_models import Label
from rbac.models import Organization, OrganizationUser, Role
from tests.error_envelope import details_by_attr


# ---- fixtures ----


@pytest.fixture
def org_admin_role(db):
    return Role.objects.get(name="Org Admin", is_built_in=True, org__isnull=True)


@pytest.fixture
def org_a(db):
    return Organization.objects.create(name="Org A")


@pytest.fixture
def member_a(db, django_user_model, org_a, org_admin_role):
    user = django_user_model.objects.create_user(
        email="member_a@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org_a, role=org_admin_role)
    return user


@pytest.fixture
def client_a(member_a, org_a):
    client = APIClient()
    client.force_authenticate(user=member_a)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org_a.id))
    return client


def _assert_parent_error(resp):
    assert list(details_by_attr(resp.data)) == ["parent"], resp.data


# ---- self-parent ----


@pytest.mark.django_db
@pytest.mark.parametrize("endpoint", ["labels", "tool-labels"])
def test_patch_label_parent_to_self_returns_400_not_500(client_a, org_a, endpoint):
    scope = Label.Scope.FLOW if endpoint == "labels" else Label.Scope.TOOL
    label = Label.objects.create(name="Loopy", org=org_a, scope=scope)

    resp = client_a.patch(
        f"/api/{endpoint}/{label.id}/",
        {"parent": label.id},
        format="json",
    )

    assert resp.status_code == 400
    _assert_parent_error(resp)


# ---- deeper loop A -> B -> C -> A ----


@pytest.mark.django_db
def test_deeper_three_label_loop_is_400(client_a, org_a):
    label_a = Label.objects.create(name="LabelA", org=org_a, scope=Label.Scope.FLOW)
    label_b = Label.objects.create(
        name="LabelB", org=org_a, scope=Label.Scope.FLOW, parent=label_a
    )
    label_c = Label.objects.create(
        name="LabelC", org=org_a, scope=Label.Scope.FLOW, parent=label_b
    )

    # Attempt to close the loop: A's parent -> C (A is an ancestor of C).
    resp = client_a.patch(
        f"/api/labels/{label_a.id}/", {"parent": label_c.id}, format="json"
    )
    assert resp.status_code == 400
    _assert_parent_error(resp)


# ---- sanity: legit re-parent still works ----


@pytest.mark.django_db
def test_legit_reparent_to_non_descendant_succeeds_and_full_path_is_correct(
    client_a, org_a
):
    root = Label.objects.create(name="Root", org=org_a, scope=Label.Scope.FLOW)
    other_root = Label.objects.create(
        name="OtherRoot", org=org_a, scope=Label.Scope.FLOW
    )
    child = Label.objects.create(
        name="Child", org=org_a, scope=Label.Scope.FLOW, parent=root
    )

    resp = client_a.patch(
        f"/api/labels/{child.id}/", {"parent": other_root.id}, format="json"
    )
    assert resp.status_code == 200
    assert resp.data["full_path"] == "OtherRoot/Child"

    child.refresh_from_db()
    assert child.parent_id == other_root.id


# ---- a cycle already stored in the DB still reads ----


@pytest.mark.django_db
def test_label_with_stored_parent_cycle_reads_partial_path(client_a, org_a):
    label1 = Label.objects.create(name="Label1", org=org_a, scope=Label.Scope.FLOW)
    label2 = Label.objects.create(
        name="Label2", org=org_a, scope=Label.Scope.FLOW, parent=label1
    )
    # Bypass the serializer to store a cycle, as a row corrupted before the check existed.
    Label.objects.filter(pk=label1.pk).update(parent_id=label2.pk)

    resp = client_a.get(f"/api/labels/{label1.id}/")

    assert resp.status_code == 200
    assert resp.data["full_path"] == "Label2/Label1"


@pytest.mark.django_db
def test_filtering_flows_by_a_label_in_a_stored_parent_cycle_ends(client_a, org_a):
    label1 = Label.objects.create(name="Label1", org=org_a, scope=Label.Scope.FLOW)
    label2 = Label.objects.create(
        name="Label2", org=org_a, scope=Label.Scope.FLOW, parent=label1
    )
    Label.objects.filter(pk=label1.pk).update(parent_id=label2.pk)
    labelled = Graph.objects.create(name="Labelled", org=org_a)
    labelled.labels.set([label2])
    Graph.objects.create(name="Unlabelled", org=org_a)

    resp = client_a.get(f"/api/graphs/?label_id={label1.id}")

    assert resp.status_code == 200
    rows = resp.data["results"] if "results" in resp.data else resp.data
    assert [row["id"] for row in rows] == [labelled.id]
