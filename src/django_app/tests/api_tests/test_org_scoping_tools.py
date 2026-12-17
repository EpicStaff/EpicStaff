import pytest
from rest_framework.test import APIClient

from tables.models.python_models import PythonCode
from rbac.models import Organization, OrganizationUser, Role
from rbac.models.enums import BuiltInRole
from tools.models import McpTool, PythonCodeTool, PythonCodeToolConfig


# ---- fixtures ----


@pytest.fixture
def role_member(db):
    return Role.objects.get(name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True)


@pytest.fixture
def org_a(db):
    return Organization.objects.create(name="Org A")


@pytest.fixture
def org_b(db):
    return Organization.objects.create(name="Org B")


@pytest.fixture
def member_a(db, django_user_model, org_a, role_member):
    user = django_user_model.objects.create_user(
        email="tm_a@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org_a, role=role_member)
    return user


@pytest.fixture
def client_a(member_a, org_a):  # Member: tools CRU
    c = APIClient()
    c.force_authenticate(user=member_a)
    c.credentials(HTTP_X_ORGANIZATION_ID=str(org_a.id))
    return c


def _results(resp):
    body = resp.data
    return body["results"] if isinstance(body, dict) and "results" in body else body


def _make_tool(*, org=None, built_in=False, name="tool"):
    code = PythonCode.objects.create(code="x", entrypoint="main")
    return PythonCodeTool.objects.create(
        name=name,
        description="",
        python_code=code,
        built_in=built_in,
        org=org,
    )


# url, make(org, name)
STRICTLY_SCOPED_LISTS = {
    "mcp-tools": (
        "/api/mcp-tools/",
        lambda org, name: McpTool.objects.create(name=name, transport="t", tool_name="x", org=org),
    ),
    "custom-python-code-tools": (
        "/api/python-code-tool/",
        lambda org, name: _make_tool(built_in=False, org=org, name=name),
    ),
    "python-code-tool-configs": (
        "/api/python-code-tool-configs/",
        lambda org, name: PythonCodeToolConfig.objects.create(
            name=name, tool=_make_tool(built_in=True, org=None, name=f"bt-{name}"), org=org
        ),
    ),
}


@pytest.mark.django_db
@pytest.mark.parametrize("resource", list(STRICTLY_SCOPED_LISTS))
def test_list_shows_only_the_active_orgs_rows(client_a, org_a, org_b, resource):
    url, make = STRICTLY_SCOPED_LISTS[resource]
    make(org_a, "mine")
    make(org_b, "theirs")

    names = {row["name"] for row in _results(client_a.get(url))}

    assert "mine" in names and "theirs" not in names


@pytest.mark.django_db
@pytest.mark.parametrize("resource", ["mcp-tools", "custom-python-code-tools"])
def test_tools_are_listed_newest_first(client_a, org_a, resource):
    url, make = STRICTLY_SCOPED_LISTS[resource]
    for name in ("b-first", "c-second", "a-third"):
        make(org_a, name)

    names = [row["name"] for row in _results(client_a.get(url))]

    assert names == ["a-third", "c-second", "b-first"]


@pytest.mark.django_db
def test_mcptool_detail_cross_org_404(client_a, org_b):
    other = McpTool.objects.create(
        name="theirs", transport="t", tool_name="x", org=org_b
    )
    assert client_a.get(f"/api/mcp-tools/{other.id}/").status_code == 404


@pytest.mark.django_db
def test_mcptool_copy_cross_org_404(client_a, org_b):
    other = McpTool.objects.create(
        name="theirs", transport="t", tool_name="x", org=org_b
    )
    resp = client_a.post(f"/api/mcp-tools/{other.id}/copy/", {}, format="json")
    assert resp.status_code == 404
    assert McpTool.objects.count() == 1


# ---- PythonCodeTool (hybrid: built-in global + custom per-org) ----


@pytest.mark.django_db
def test_pythoncodetool_builtin_visible_to_every_org(client_a):
    _make_tool(built_in=True, org=None, name="builtin-tool")
    names = {t["name"] for t in _results(client_a.get("/api/python-code-tool/"))}
    assert "builtin-tool" in names


@pytest.mark.django_db
def test_pythoncodetool_create_lands_as_custom(client_a, org_a):
    resp = client_a.post(
        "/api/python-code-tool/",
        {
            "name": "custom-tool",
            "description": "d",
            "python_code": {"code": "x", "entrypoint": "main", "libraries": []},
        },
        format="json",
    )
    assert resp.status_code == 201, resp.data
    created = PythonCodeTool.objects.get(id=resp.data["id"])
    assert created.org_id == org_a.id
    assert created.built_in is False


@pytest.mark.django_db
def test_pythoncodetool_copy_with_custom_name(client_a, org_a):
    tool = _make_tool(built_in=False, org=org_a, name="mine")
    resp = client_a.post(
        f"/api/python-code-tool/{tool.id}/copy/", {"name": "renamed"}, format="json"
    )
    assert resp.status_code == 201, resp.data
    assert PythonCodeTool.objects.get(id=resp.data["id"]).name == "renamed"
