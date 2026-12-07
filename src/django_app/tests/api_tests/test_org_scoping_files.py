import pytest
from rest_framework.test import APIClient

from tables.models import Graph
from rbac.models import Organization, OrganizationUser, Role, RolePermission
from rbac.models.enums import BuiltInRole, Permission, ResourceType


# These tests exercise the RBAC gating on StorageAPIView without touching the
# storage backend (every assertion fails before any manager.* call).


@pytest.fixture
def org_a(db):
    return Organization.objects.create(name="Org A")


@pytest.fixture
def org_b(db):
    return Organization.objects.create(name="Org B")


def _user(django_user_model, org, role_name, email):
    role = Role.objects.get(name=role_name, is_built_in=True, org__isnull=True)
    user = django_user_model.objects.create_user(email=email, password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=org, role=role)
    return user


def _client(user, org):
    c = APIClient()
    c.force_authenticate(user=user)
    c.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return c


@pytest.fixture
def client_member(db, django_user_model, org_a):  # files = CRU + EXPORT
    return _client(
        _user(django_user_model, org_a, BuiltInRole.MEMBER, "fm@example.com"), org_a
    )


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["move", "copy"])
def test_cross_org_transfer_denied_for_member(client_member, org_a, org_b, operation):
    resp = client_member.post(
        f"/api/storage/{operation}/",
        {
            "from_path": "a.txt",
            "to_path": "b.txt",
            "source_org_id": org_a.id,
            "destination_org_id": org_b.id,
        },
        format="json",
    )
    assert resp.status_code == 403  # cross-org transfer is superadmin-only


@pytest.mark.django_db
def test_graph_files_cross_org_404(client_member, org_b):
    other = Graph.objects.create(name="B flow", org=org_b)
    resp = client_member.get(f"/api/storage/graph-files/?graph_id={other.id}")
    assert resp.status_code == 404


# add-to-graph: a cross-org graph id and a non-existent id are rejected
# identically — no cross-org existence leak. The check runs before any
# storage-backend call.


@pytest.mark.django_db
def test_add_to_graph_cross_org_graph_answers_like_a_missing_one(client_member, org_b):
    b_graph = Graph.objects.create(name="B flow", org=org_b)

    def add(graph_id):
        return client_member.post(
            "/api/storage/add-to-graph/",
            {"paths": ["report.pdf"], "graph_ids": [graph_id]},
            format="json",
        )

    missing_id = 987654321
    foreign = add(b_graph.id)
    missing = add(missing_id)

    assert foreign.status_code == missing.status_code == 400
    # The error names the ids it could not find; apart from the id, both answers match.
    assert str(foreign.data).replace(f"[{b_graph.id}]", "[<id>]") == str(missing.data).replace(
        f"[{missing_id}]", "[<id>]"
    )


# ---- Negative RBAC tests for add_to_graph / remove_from_graph ----
# These two actions now require FLOWS:UPDATE, not FILES:CREATE / FILES:DELETE.
# A user who has FILES:CREATE/DELETE but NOT FLOWS:UPDATE must be denied.


@pytest.fixture
def files_only_role(db, org_a):
    """Custom role with full FILES permissions but no FLOWS permissions."""
    role = Role.objects.create(name="Files Only", org=org_a, is_built_in=False)
    RolePermission.objects.create(
        role=role,
        resource_type=ResourceType.FILES.value,
        permissions=Permission.CREATE | Permission.READ | Permission.UPDATE | Permission.DELETE,
    )
    return role


@pytest.fixture
def client_files_only(db, django_user_model, org_a, files_only_role):
    user = django_user_model.objects.create_user(
        email="files-only@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org_a, role=files_only_role)
    return _client(user, org_a)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("method", "path"),
    [("post", "add-to-graph"), ("delete", "remove-from-graph")],
)
def test_graph_link_needs_flows_update(client_files_only, org_a, method, path):
    graph = Graph.objects.create(name="A flow", org=org_a)
    resp = getattr(client_files_only, method)(
        f"/api/storage/{path}/",
        {"paths": ["report.pdf"], "graph_ids": [graph.id]},
        format="json",
    )
    assert resp.status_code == 403
