import json

import pytest
from rest_framework.test import APIClient

from tables.models.label_models import Label
from tables.models.python_models import PythonCode
from rbac.models import Organization, OrganizationUser, Role
from rbac.models.enums import Permission, ResourceType
from rbac.models.role import RolePermission
from import_export.models import TransferJob
from tables.services.secrets import secret_service
from tests.transfer_job_helpers import FinishedExport, export_via_job
from tests.error_envelope import error_text
from tools.models import McpTool, PythonCodeTool


# ---- fixtures ----
#
# A custom role with TOOLS export rights drives most tests; built-in role
# coverage is test_builtin_roles_can_export_and_import_tools below.


@pytest.fixture
def org_a(db):
    return Organization.objects.create(name="Org A")


@pytest.fixture
def org_b(db):
    return Organization.objects.create(name="Org B")


@pytest.fixture
def exporter_role_a(db, org_a):
    role = Role.objects.create(name="ToolExporter", org=org_a, is_built_in=False)
    RolePermission.objects.create(
        role=role,
        resource_type=ResourceType.TOOLS,
        permissions=int(Permission.CREATE | Permission.READ | Permission.EXPORT),
    )
    return role


@pytest.fixture
def user_a(db, django_user_model, org_a, exporter_role_a):
    user = django_user_model.objects.create_user(
        email="exporter_a@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org_a, role=exporter_role_a)
    return user


@pytest.fixture
def client_a(user_a, org_a):
    c = APIClient()
    c.force_authenticate(user=user_a)
    c.credentials(HTTP_X_ORGANIZATION_ID=str(org_a.id))
    return c


@pytest.fixture
def tool_label_a(org_a):
    return Label.objects.create(name="Billing", org=org_a, scope=Label.Scope.TOOL)


@pytest.fixture
def python_tool_a(org_a, tool_label_a):
    code = PythonCode.objects.create(
        code="def main(): return 1", entrypoint="main"
    )
    tool = PythonCodeTool.objects.create(
        name="PyToolA",
        description="desc",
        python_code=code,
        org=org_a,
    )
    tool.labels.add(tool_label_a)
    return tool


@pytest.fixture
def mcp_tool_a(org_a, tool_label_a):
    tool = McpTool.objects.create(
        name="McpToolA",
        transport="https://example.com/mcp",
        tool_name="do_thing",
        org=org_a,
    )
    tool.labels.add(tool_label_a)
    return tool


@pytest.fixture
def mcp_tool_with_auth_a(org_a, tool_label_a):
    secret = secret_service.create(
        text="Bearer sk-super-secret-token", org=org_a, name="MCP_AUTH_SECRET_A"
    )
    tool = McpTool.objects.create(
        name="McpToolWithAuthA",
        transport="https://example.com/mcp-secret",
        tool_name="do_secret_thing",
        auth_secret=secret,
        org=org_a,
    )
    tool.labels.add(tool_label_a)
    return tool


@pytest.fixture
def python_tool_a2(org_a, tool_label_a):
    code = PythonCode.objects.create(
        code="def main(): return 2", entrypoint="main"
    )
    tool = PythonCodeTool.objects.create(
        name="PyToolA2",
        description="desc2",
        python_code=code,
        org=org_a,
    )
    return tool


@pytest.fixture
def mcp_tool_a2(org_a):
    return McpTool.objects.create(
        name="McpToolA2",
        transport="https://example.com/mcp2",
        tool_name="do_other_thing",
        org=org_a,
    )


@pytest.fixture
def builtin_python_tool(db):
    code = PythonCode.objects.create(
        code="def main(): return 3", entrypoint="main"
    )
    return PythonCodeTool.objects.create(
        name="BuiltInPyTool",
        description="builtin",
        python_code=code,
        org=None,
        built_in=True,
    )


@pytest.fixture
def user_b(db, django_user_model, org_b, exporter_role_a):
    # `exporter_role_a` is bound to org_a; org_b needs its own role instance
    # with the same permission shape.
    role_b = Role.objects.create(name="ToolExporterB", org=org_b, is_built_in=False)
    RolePermission.objects.create(
        role=role_b,
        resource_type=ResourceType.TOOLS,
        permissions=int(Permission.CREATE | Permission.READ | Permission.EXPORT),
    )
    user = django_user_model.objects.create_user(
        email="exporter_b@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org_b, role=role_b)
    return user


@pytest.fixture
def client_b(user_b, org_b):
    c = APIClient()
    c.force_authenticate(user=user_b)
    c.credentials(HTTP_X_ORGANIZATION_ID=str(org_b.id))
    return c


@pytest.fixture
def shared_built_in_tool_with_both_orgs_labels(org_a, org_b):
    code = PythonCode.objects.create(
        code="def main(): return 1", entrypoint="main"
    )
    tool = PythonCodeTool.objects.create(
        name="SharedBuiltIn",
        description="desc",
        python_code=code,
        org=None,
        built_in=True,
    )
    label_a = Label.objects.create(name="OrgALabel", org=org_a, scope=Label.Scope.TOOL)
    label_b = Label.objects.create(name="OrgBLabel", org=org_b, scope=Label.Scope.TOOL)
    tool.labels.set([label_a, label_b])
    return tool


def _as_upload(content: bytes, filename: str):
    from io import BytesIO

    f = BytesIO(content)
    f.name = filename
    f.seek(0)
    return f


class ToolKind:
    def __init__(self, name, url, export_key, model, fixture, second_fixture, make_foreign):
        self.name, self.url, self.export_key, self.model = name, url, export_key, model
        self.fixture, self.second_fixture, self.make_foreign = fixture, second_fixture, make_foreign

    def __repr__(self):
        return self.name

    def start_export(self, client, ids):
        return client.post(f"{self.url}export-jobs/", {"ids": ids}, format="json")

    def export(self, client, *tools) -> FinishedExport:
        """Export `tools` through an export job and return its finished job and archive."""
        return export_via_job(client, f"{self.url}export-jobs/", {"ids": [tool.id for tool in tools]})

    def import_(self, client, content, *, filename="tool.zip", **fields):
        return client.post(
            f"{self.url}import/", {"file": _as_upload(content, filename), **fields}, format="multipart"
        )

    def import_json(self, client, payload: dict, **fields):
        """Import `payload` as the plain `.json` an export made before archives."""
        return self.import_(client, json.dumps(payload).encode(), filename="tool.json", **fields)


def _foreign_python_tool(org):
    code = PythonCode.objects.create(code="x", entrypoint="main")
    return PythonCodeTool.objects.create(name="theirs", description="", python_code=code, org=org)


TOOL_KINDS = [
    ToolKind("python", "/api/python-code-tool/", "PythonCodeTool", PythonCodeTool, "python_tool_a", "python_tool_a2", _foreign_python_tool),
    ToolKind("mcp", "/api/mcp-tools/", "MCPTool", McpTool, "mcp_tool_a", "mcp_tool_a2",
             lambda org: McpTool.objects.create(name="theirs", transport="t", tool_name="x", org=org)),
]
EACH_KIND = pytest.mark.parametrize("kind", TOOL_KINDS, ids=repr)


# ---- export ----


@pytest.mark.django_db
@EACH_KIND
def test_bulk_export_covers_all_ids(request, client_a, kind):
    tools = [request.getfixturevalue(kind.fixture), request.getfixturevalue(kind.second_fixture)]

    exported = kind.export(client_a, *tools)

    assert exported.job.status == TransferJob.Status.COMPLETED, exported.job.error
    assert {row["id"] for row in exported.envelope[kind.export_key]} == {tool.id for tool in tools}
    assert exported.job.display_name == f"2 {'tools' if kind.name == 'python' else 'MCP tools'}"


@pytest.mark.django_db
@EACH_KIND
@pytest.mark.parametrize("other", ["other-org", "missing"])
def test_export_with_an_id_outside_the_org_is_not_found(request, client_a, org_b, kind, other):
    tool = request.getfixturevalue(kind.fixture)
    other_id = kind.make_foreign(org_b).id if other == "other-org" else tool.id + 999999

    resp = kind.start_export(client_a, [tool.id, other_id])

    # The same 404 for another org's id and a missing one: nothing tells them apart.
    assert resp.status_code == 404
    assert resp.json()["errors"][0]["code"] == "export_entities_not_found"
    assert not TransferJob.objects.exists()


@pytest.mark.django_db
def test_pythoncodetool_export_includes_builtin_tool(client_a, python_tool_a, builtin_python_tool):
    # Built-in tools (org=None) are visible to every org, so they are exportable
    # like the org's own tools rather than refused as missing.
    exported = TOOL_KINDS[0].export(client_a, python_tool_a, builtin_python_tool)

    assert exported.job.status == TransferJob.Status.COMPLETED, exported.job.error
    exported_ids = {row["id"] for row in exported.envelope["PythonCodeTool"]}
    assert exported_ids == {python_tool_a.id, builtin_python_tool.id}


@pytest.mark.django_db
def test_mcptool_export_does_not_leak_auth_secret(client_a, mcp_tool_with_auth_a):
    """Exporting an MCP tool must never include the `auth` secret."""
    exported = TOOL_KINDS[1].export(client_a, mcp_tool_with_auth_a)

    tool_data = exported.envelope["MCPTool"][0]
    assert "auth" not in tool_data
    assert all(b"sk-super-secret-token" not in member for member in exported.members.values())


# ---- round-trip import ----


@pytest.mark.django_db
@EACH_KIND
@pytest.mark.parametrize(
    ("file_kind", "fields", "expected_labels"),
    [
        ("zip", {"import_labels": "true"}, {"Billing"}),
        ("zip", {}, {"Billing"}),
        ("zip", {"import_labels": "false"}, set()),
        # A plain `.json` export made before archives still imports.
        ("json", {"import_labels": "true"}, {"Billing"}),
    ],
    ids=["labels", "labels-by-default", "no-labels", "legacy-json"],
)
def test_import_recreates_the_tool_with_its_labels_when_asked(
    request, client_a, org_a, kind, fields, expected_labels, file_kind
):
    tool = request.getfixturevalue(kind.fixture)
    exported = kind.export(client_a, tool)
    count_before = kind.model.objects.count()

    if file_kind == "zip":
        resp = kind.import_(client_a, exported.archive, **fields)
    else:
        resp = kind.import_json(client_a, exported.envelope, **fields)

    assert resp.status_code == 200, resp.data
    assert kind.model.objects.count() == count_before + 1
    new_tool = kind.model.objects.filter(org=org_a).exclude(id=tool.id).latest("id")
    assert set(new_tool.labels.filter(scope=Label.Scope.TOOL).values_list("name", flat=True)) == expected_labels
    if kind.name == "python":
        assert new_tool.python_code.code == tool.python_code.code


@pytest.mark.django_db
@EACH_KIND
def test_import_ignores_a_label_id_the_file_does_not_carry(request, client_a, org_a, kind):
    tool = request.getfixturevalue(kind.fixture)
    payload = kind.export(client_a, tool).envelope
    payload[kind.export_key][0]["labels"].append(999999)

    resp = kind.import_json(client_a, payload, import_labels="true")

    assert resp.status_code == 200, resp.data
    new_tool = kind.model.objects.filter(org=org_a).exclude(id=tool.id).latest("id")
    assert set(new_tool.labels.values_list("name", flat=True)) == {"Billing"}


@pytest.mark.django_db
@EACH_KIND
def test_import_ignores_a_stale_created_by_reference(request, client_a, kind):
    """`created_by` is server-managed: a payload naming a user that no longer exists
    must be ignored on import, not validated into a 400 ("Invalid pk")."""
    payload = kind.export(client_a, request.getfixturevalue(kind.fixture)).envelope
    payload[kind.export_key][0]["created_by"] = 999999999

    resp = kind.import_json(client_a, payload, import_labels="false")

    assert resp.status_code == 200, resp.data


# ---- exporting a shared built-in tool must not leak other orgs' label names ----


@pytest.mark.django_db
def test_export_of_a_shared_built_in_tool_carries_only_the_callers_labels(
    client_b, org_b, shared_built_in_tool_with_both_orgs_labels
):
    tool = shared_built_in_tool_with_both_orgs_labels

    exported = TOOL_KINDS[0].export(client_b, tool)

    assert exported.job.status == TransferJob.Status.COMPLETED, exported.job.error
    assert exported.envelope["PythonCodeTool"][0]["labels"] == [
        *tool.labels.filter(org_id=org_b.id).values_list("id", flat=True)
    ]
    assert b"OrgALabel" not in exported.members["export.json"]


# ---- built-in role coverage (migration 0210) ----


@pytest.fixture
def builtin_role(db, request):
    role_name = request.param
    return Role.objects.get(name=role_name, is_built_in=True, org__isnull=True)


@pytest.fixture
def builtin_role_client(db, org_a, builtin_role):
    from django.contrib.auth import get_user_model

    user = get_user_model().objects.create_user(
        email=f"{builtin_role.name.lower().replace(' ', '_')}@example.com",
        password="StrongPass123!",
    )
    OrganizationUser.objects.create(user=user, org=org_a, role=builtin_role)
    c = APIClient()
    c.force_authenticate(user=user)
    c.credentials(HTTP_X_ORGANIZATION_ID=str(org_a.id))
    return c


@pytest.mark.django_db
@EACH_KIND
@pytest.mark.parametrize("builtin_role", ["Org Admin", "Member"], indirect=True)
def test_builtin_roles_can_export_and_import_tools(request, builtin_role_client, client_a, kind):
    tool = request.getfixturevalue(kind.fixture)

    exported = kind.export(builtin_role_client, tool)
    imported = kind.import_(builtin_role_client, exported.archive, import_labels="true")

    assert exported.job.status == TransferJob.Status.COMPLETED, exported.job.error
    assert imported.status_code == 200, imported.data


@pytest.mark.django_db
@pytest.mark.parametrize(
    "transport",
    [
        "/tmp/a.py",
        # A login in the server URL would be stored and exported in clear, so an
        # import carrying one is refused like an API save, not stripped.
        "https://alice@example.com/mcp",
        "https://alice:url-pass-7531@example.com/mcp",
    ],
    ids=["non-http", "user-in-url", "user-and-password-in-url"],
)
def test_mcptool_import_rejects_an_invalid_transport(client_a, mcp_tool_a, org_a, transport):
    payload = TOOL_KINDS[1].export(client_a, mcp_tool_a).envelope
    payload["MCPTool"][0]["transport"] = transport
    tool_count_before_import = McpTool.objects.filter(org=org_a).count()

    resp = TOOL_KINDS[1].import_json(client_a, payload, import_labels="false")

    assert resp.status_code == 400, resp.data
    assert "transport" in error_text(resp.data)
    assert "url-pass-7531" not in resp.content.decode()
    assert McpTool.objects.filter(org=org_a).count() == tool_count_before_import
    assert not McpTool.all_objects.filter(transport__contains="@").exists()


# ---- an imported python tool's description is cleaned like the API route cleans it ----


@pytest.mark.django_db
def test_import_stores_a_python_tool_description_without_control_characters_and_capped(
    client_a, org_a, python_tool_a
):
    python_kind = TOOL_KINDS[0]
    payload = python_kind.export(client_a, python_tool_a).envelope
    payload["PythonCodeTool"][0]["description"] = "Line one\x1b[31m\x07\n" + "x" * 2000

    resp = python_kind.import_json(client_a, payload, import_labels="false")

    assert resp.status_code == 200, resp.data
    imported = PythonCodeTool.objects.filter(org=org_a).exclude(id=python_tool_a.id).latest("id")
    assert imported.description == "Line one[31m" + "x" * 1012


# ---- python and MCP tools together, and any tools file through one import ----


TOOLS_URL = "/api/tools/"


def _export_mixed(client, python_tools=(), mcp_tools=()) -> FinishedExport:
    exported = export_via_job(
        client,
        f"{TOOLS_URL}export-jobs/",
        {
            "python_code_tools": [tool.id for tool in python_tools],
            "mcp_tools": [tool.id for tool in mcp_tools],
        },
    )
    assert exported.job.status == TransferJob.Status.COMPLETED, exported.job.error
    return exported


def _send_file(client, url, content: bytes, filename="tools.zip", **fields):
    return client.post(url, {"file": _as_upload(content, filename), **fields}, format="multipart")


def _tool_names(org) -> dict[str, list[str]]:
    return {
        kind.name: sorted(kind.model.objects.filter(org=org).values_list("name", flat=True))
        for kind in TOOL_KINDS
    }


def _client_with(django_user_model, org, permissions) -> APIClient:
    role = Role.objects.create(name="Limited", org=org, is_built_in=False)
    RolePermission.objects.create(
        role=role, resource_type=ResourceType.TOOLS, permissions=int(permissions)
    )
    user = django_user_model.objects.create_user(
        email="limited@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org, role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


@pytest.mark.django_db
def test_a_mixed_export_holds_both_kinds_and_their_shared_label_once(
    client_a, org_a, tool_label_a, python_tool_a, builtin_python_tool
):
    # The same number in both lists names two different tools.
    mcp_tool = McpTool.objects.create(
        id=python_tool_a.id,
        name="McpToolA",
        transport="https://example.com/mcp",
        tool_name="do_thing",
        org=org_a,
    )
    mcp_tool.labels.add(tool_label_a)

    exported = _export_mixed(client_a, [python_tool_a, builtin_python_tool], [mcp_tool])

    assert set(exported.members) == {"export.json"}
    envelope = exported.envelope
    assert envelope["main_entity"] == "Tools"
    assert {tool["name"] for tool in envelope["PythonCodeTool"]} == {"PyToolA", "BuiltInPyTool"}
    assert [tool["name"] for tool in envelope["MCPTool"]] == ["McpToolA"]
    assert [label["name"] for label in envelope["Label"]] == ["Billing"]


@pytest.mark.django_db
@EACH_KIND
@pytest.mark.parametrize("other", ["other-org", "missing"])
def test_a_mixed_export_with_an_id_outside_the_org_is_not_found(
    client_a, org_b, python_tool_a, mcp_tool_a, kind, other
):
    body = {"python_code_tools": [python_tool_a.id], "mcp_tools": [mcp_tool_a.id]}
    ids_of_kind = body["python_code_tools" if kind.name == "python" else "mcp_tools"]
    ids_of_kind.append(kind.make_foreign(org_b).id if other == "other-org" else 999999999)

    response = client_a.post(f"{TOOLS_URL}export-jobs/", body, format="json")

    assert response.status_code == 404
    assert response.json()["errors"][0]["code"] == "export_entities_not_found"
    assert not TransferJob.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("fields", "labels"),
    [({}, {"Billing"}), ({"import_labels": "false"}, set())],
    ids=["labels-by-default", "no-labels"],
)
def test_each_import_of_a_mixed_file_into_another_org_makes_new_tools(
    client_a, client_b, org_b, python_tool_a, mcp_tool_a, fields, labels
):
    exported = _export_mixed(client_a, [python_tool_a], [mcp_tool_a])

    first = _send_file(client_b, f"{TOOLS_URL}import/", exported.archive, **fields)

    assert first.status_code == 200, first.data
    assert _tool_names(org_b) == {"python": ["PyToolA"], "mcp": ["McpToolA"]}
    assert set(Label.objects.filter(org=org_b).values_list("name", flat=True)) == labels
    python_tool, mcp_tool = PythonCodeTool.objects.get(org=org_b), McpTool.objects.get(org=org_b)
    assert python_tool.python_code.code == "def main(): return 1"
    assert mcp_tool.transport == "https://example.com/mcp"
    for tool in (python_tool, mcp_tool):
        assert set(tool.labels.values_list("name", flat=True)) == labels

    second = _send_file(client_b, f"{TOOLS_URL}import/", exported.archive, **fields)

    assert second.status_code == 200, second.data
    assert {name: len(tools) for name, tools in _tool_names(org_b).items()} == {
        "python": 2,
        "mcp": 2,
    }


@pytest.mark.django_db
@EACH_KIND
@pytest.mark.parametrize("file_kind", ["zip", "json"])
def test_a_single_kind_export_imports_through_the_tools_import(
    request, client_a, client_b, org_b, kind, file_kind
):
    tool = request.getfixturevalue(kind.fixture)
    exported = kind.export(client_a, tool)
    content = exported.archive if file_kind == "zip" else exported.members["export.json"]

    response = _send_file(client_b, f"{TOOLS_URL}import/", content, f"tool.{file_kind}")

    assert response.status_code == 200, response.data
    assert _tool_names(org_b) == {"python": [], "mcp": [], kind.name: [tool.name]}


@pytest.mark.django_db
def test_inspecting_a_mixed_file_lists_both_kinds_and_creates_nothing(
    client_a, client_b, org_b, python_tool_a, mcp_tool_a
):
    exported = _export_mixed(client_a, [python_tool_a], [mcp_tool_a])

    response = _send_file(client_b, f"{TOOLS_URL}import/inspect/", exported.archive)

    assert response.status_code == 200, response.data
    assert {(item["kind"], item["name"]) for item in response.json()["review_items"]} == {
        ("python_code_tool", "PyToolA"),
        ("mcp_tool", "McpToolA"),
    }
    assert _tool_names(org_b) == {"python": [], "mcp": []}


@pytest.mark.django_db
@pytest.mark.parametrize("action", ["import/", "import/inspect/"])
@pytest.mark.parametrize("main_entity", ["Flow", "AgentDefinition"])
def test_a_file_of_another_entity_is_no_tools_export(
    client_a, org_a, python_tool_a, action, main_entity
):
    # A flow or agent export carries the tools it uses; they must not be imported from it.
    envelope = {
        **TOOL_KINDS[0].export(client_a, python_tool_a).envelope,
        "main_entity": main_entity,
        main_entity: [],
    }

    response = _send_file(
        client_a, f"{TOOLS_URL}{action}", json.dumps(envelope).encode(), "export.json"
    )

    assert response.status_code == 400
    assert error_text(response.json()) == "This file contains no tools export."
    assert _tool_names(org_a) == {"python": ["PyToolA"], "mcp": []}


@pytest.mark.django_db
@EACH_KIND
@pytest.mark.parametrize("action", ["import/", "import/inspect/"])
def test_the_single_kind_endpoints_refuse_a_mixed_file(
    client_a, client_b, org_b, python_tool_a, mcp_tool_a, kind, action
):
    exported = _export_mixed(client_a, [python_tool_a], [mcp_tool_a])

    response = _send_file(client_b, f"{kind.url}{action}", exported.archive)

    assert response.status_code == 400
    assert _tool_names(org_b) == {"python": [], "mcp": []}


@pytest.mark.django_db
@pytest.mark.parametrize("action", ["import/", "import/inspect/"])
@pytest.mark.parametrize(
    ("permissions", "status"),
    [
        pytest.param(Permission.CREATE, 200, id="create"),
        pytest.param(Permission.READ | Permission.UPDATE | Permission.EXPORT, 403, id="no-create"),
    ],
)
def test_tools_import_and_inspect_need_the_create_right(
    client_a, django_user_model, org_b, python_tool_a, mcp_tool_a, action, permissions, status
):
    exported = _export_mixed(client_a, [python_tool_a], [mcp_tool_a])
    client = _client_with(django_user_model, org_b, permissions)

    response = _send_file(client, f"{TOOLS_URL}{action}", exported.archive)

    assert response.status_code == status, response.data
