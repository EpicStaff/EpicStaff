"""Built-in Tool labels: org-less Tool labels every organization reads and nobody changes.

They ship with the product and are attached only to built-in tools; a tool returns them in
`built_in_labels`, apart from the organization's own `labels`.
"""

import pytest

from tables.models.label_models import Label
from tables.models.python_models import PythonCode
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tools.models import PythonCodeTool

TOOL_LABELS = "/api/tool-labels/"
TOOLS = "/api/python-code-tool/"
DEFAULT_COLOR = {"color": "default"}


def _results(response):
    body = response.data
    return body["results"] if isinstance(body, dict) and "results" in body else body


def _built_in_label(name, parent=None) -> Label:
    return Label.objects.create(
        name=name, parent=parent, org=None, scope=Label.Scope.TOOL, metadata=dict(DEFAULT_COLOR)
    )


def _tool(name, *, org=None) -> PythonCodeTool:
    code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
    return PythonCodeTool.objects.create(
        name=name, description="", python_code=code, org=org, built_in=org is None
    )


def _in_org(client, org):
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


@pytest.fixture
def storage(db):
    return _built_in_label("Storage")


@pytest.fixture
def storage_read(storage):
    return _built_in_label("Read", parent=storage)


@pytest.fixture
def storage_write(storage):
    return _built_in_label("Write", parent=storage)


@pytest.fixture
def web(db):
    return _built_in_label("Web")


@pytest.fixture
def admin_client(client_as, admin_acme, acme):
    return _in_org(client_as(admin_acme), acme)


@pytest.fixture
def beta_admin_client(client_as, django_user_model, beta, role_org_admin):
    from rbac.models import OrganizationUser

    user = django_user_model.objects.create_user(
        email="admin-beta-builtin-labels@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=beta, role=role_org_admin)
    return _in_org(client_as(user), beta)


@pytest.fixture
def viewer_client(client_as, viewer_only, acme):
    return _in_org(client_as(viewer_only), acme)


@pytest.fixture
def built_in_tool(storage_write, acme):
    tool = _tool("File Create Tool")
    tool.labels.add(storage_write)
    return tool


@pytest.fixture
def acme_tool_label(acme):
    return Label.objects.create(name="Billing", org=acme, scope=Label.Scope.TOOL)


# ---- reading ----


@pytest.mark.django_db
def test_tool_label_list_returns_built_in_labels_first_then_the_orgs_own(
    admin_client, acme, beta, storage, storage_read
):
    Label.objects.create(name="Zeta", org=acme, scope=Label.Scope.TOOL)
    Label.objects.create(name="Alpha", org=acme, scope=Label.Scope.TOOL)
    Label.objects.create(name="Theirs", org=beta, scope=Label.Scope.TOOL)

    response = admin_client.get(TOOL_LABELS)

    assert response.status_code == 200
    rows = _results(response)
    assert [(row["full_path"], row["built_in"]) for row in rows] == [
        ("Storage", True),
        ("Storage/Read", True),
        ("Alpha", False),
        ("Zeta", False),
    ]
    assert [row["metadata"] for row in rows[:2]] == [DEFAULT_COLOR, DEFAULT_COLOR]


@pytest.mark.django_db
def test_a_built_in_label_is_readable_by_every_org_but_another_orgs_label_is_not(
    beta_admin_client, acme, storage
):
    acme_label = Label.objects.create(name="AcmeOnly", org=acme, scope=Label.Scope.TOOL)

    built_in = beta_admin_client.get(f"{TOOL_LABELS}{storage.id}/")
    foreign = beta_admin_client.get(f"{TOOL_LABELS}{acme_label.id}/")

    assert (built_in.status_code, built_in.data["built_in"]) == (200, True)
    assert foreign.status_code == 404


# ---- writing ----


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("method", "body"),
    [
        ("patch", {"name": "Renamed"}),
        ("put", {"name": "Renamed", "metadata": {"color": "red"}}),
        ("delete", None),
    ],
    ids=["patch", "put", "delete"],
)
@pytest.mark.parametrize("caller", ["org-admin", "superadmin"])
def test_writes_to_a_built_in_label_are_refused(
    request, client_as, acme, storage, storage_read, method, body, caller
):
    user = request.getfixturevalue("admin_acme" if caller == "org-admin" else "superadmin")
    client = _in_org(client_as(user), acme)

    response = getattr(client, method)(f"{TOOL_LABELS}{storage.id}/", body, format="json")

    assert response.status_code == 403, response.data
    error = response.data["errors"][0]
    assert (error["code"], error["attr"], error["detail"]) == (
        "built_in_label_immutable",
        None,
        "Built-in labels cannot be changed or deleted.",
    )
    storage.refresh_from_db()
    assert (storage.name, storage.metadata) == ("Storage", DEFAULT_COLOR)
    assert Label.objects.filter(id=storage_read.id, parent=storage).exists()


@pytest.mark.django_db
def test_the_rbac_refusal_comes_before_the_built_in_refusal(viewer_client, storage):
    response = viewer_client.patch(f"{TOOL_LABELS}{storage.id}/", {"name": "Renamed"}, format="json")

    assert response.status_code == 403
    assert response.data["errors"][0]["code"] == "permission_denied"


@pytest.mark.django_db
@pytest.mark.parametrize("url", ["/api/labels/", "/api/agent-labels/", "/api/surface-labels/"])
def test_other_label_trees_never_see_built_in_labels(admin_client, storage, url):
    listed = {row["id"] for row in _results(admin_client.get(url))}
    patched = admin_client.patch(f"{url}{storage.id}/", {"name": "Renamed"}, format="json")
    deleted = admin_client.delete(f"{url}{storage.id}/")

    assert storage.id not in listed
    assert (patched.status_code, deleted.status_code) == (404, 404)
    assert Label.objects.filter(id=storage.id, name="Storage").exists()


@pytest.mark.django_db
def test_a_built_in_label_cannot_be_a_parent(admin_client, storage):
    response = admin_client.post(TOOL_LABELS, {"name": "Mine", "parent": storage.id}, format="json")

    assert response.status_code == 400
    error = response.data["errors"][0]
    assert (error["attr"], error["code"]) == ("parent", "does_not_exist")
    assert not Label.objects.filter(name="Mine").exists()


CLASH = ("name", "invalid", "A built-in label with this name already exists.")


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["Storage", "storage", "STORAGE"])
def test_a_top_level_label_cannot_take_a_built_in_labels_name(admin_client, acme, storage, name):
    response = admin_client.post(TOOL_LABELS, {"name": name}, format="json")

    assert response.status_code == 400
    error = response.data["errors"][0]
    assert (error["attr"], error["code"], error["detail"]) == CLASH
    assert not Label.objects.filter(org=acme, name__iexact="storage").exists()


@pytest.mark.django_db
def test_an_org_label_cannot_be_renamed_to_a_built_in_labels_name(admin_client, acme, web):
    own = Label.objects.create(name="Mine", org=acme, scope=Label.Scope.TOOL)

    response = admin_client.patch(f"{TOOL_LABELS}{own.id}/", {"name": "Web"}, format="json")

    assert response.status_code == 400
    error = response.data["errors"][0]
    assert (error["attr"], error["code"], error["detail"]) == CLASH
    own.refresh_from_db()
    assert own.name == "Mine"


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("method", "body"),
    [
        ("patch", {"metadata": {"color": "red"}}),
        # The edit form resends the unchanged name with the new colour.
        ("patch", {"name": "Storage", "metadata": {"color": "red"}}),
        ("put", {"name": "Storage", "metadata": {"color": "red"}}),
    ],
    ids=["patch-colour-only", "patch-same-name", "put-same-name"],
)
def test_the_name_clash_rule_leaves_recolouring_and_child_labels_alone(
    admin_client, acme, storage, method, body
):
    # An organization label that predates the built-in labels keeps working.
    own_storage = Label.objects.create(name="Storage", org=acme, scope=Label.Scope.TOOL)

    recoloured = getattr(admin_client, method)(f"{TOOL_LABELS}{own_storage.id}/", body, format="json")
    child = admin_client.post(TOOL_LABELS, {"name": "Read", "parent": own_storage.id}, format="json")

    assert recoloured.status_code == 200, recoloured.data
    assert child.status_code == 201, child.data
    own_storage.refresh_from_db()
    assert own_storage.metadata == {"color": "red"}
    assert Label.objects.filter(org=acme, name="Read", parent=own_storage).exists()


# ---- a tool's labels ----


@pytest.mark.django_db
def test_a_tool_returns_its_built_in_labels_apart_from_the_orgs_labels(
    admin_client, acme, built_in_tool, storage_write, acme_tool_label
):
    built_in_tool.labels.add(acme_tool_label)
    custom_tool = _tool("Mine", org=acme)

    listed = {row["id"]: row for row in _results(admin_client.get(TOOLS))}
    retrieved = admin_client.get(f"{TOOLS}{built_in_tool.id}/").data

    for row in (listed[built_in_tool.id], retrieved):
        assert (row["labels"], row["built_in_labels"]) == ([acme_tool_label.id], [storage_write.id])
    assert (listed[custom_tool.id]["labels"], listed[custom_tool.id]["built_in_labels"]) == ([], [])


@pytest.mark.django_db
@pytest.mark.parametrize("kind", ["custom", "built-in"])
def test_a_user_cannot_attach_a_built_in_label(admin_client, acme, built_in_tool, storage_read, kind):
    tool = built_in_tool if kind == "built-in" else _tool("Mine", org=acme)

    response = admin_client.patch(f"{TOOLS}{tool.id}/", {"labels": [storage_read.id]}, format="json")

    assert response.status_code == 400
    error = response.data["errors"][0]
    assert (error["attr"], error["code"]) == ("labels", "does_not_exist")
    assert not tool.labels.filter(id=storage_read.id).exists()


@pytest.mark.django_db
def test_saving_a_built_in_tools_labels_keeps_its_built_in_labels(
    admin_client, built_in_tool, storage_write, storage_read, acme_tool_label
):
    built_in_tool.labels.add(acme_tool_label)

    response = admin_client.patch(
        f"{TOOLS}{built_in_tool.id}/",
        {"labels": [], "built_in_labels": [storage_read.id]},
        format="json",
    )

    assert response.status_code == 200, response.data
    assert (response.data["labels"], response.data["built_in_labels"]) == ([], [storage_write.id])
    assert set(built_in_tool.labels.values_list("id", flat=True)) == {storage_write.id}
