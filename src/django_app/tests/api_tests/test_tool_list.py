"""GET /api/tool-list/: one paged list of the active organization's Python and MCP tools.

Rows are slim (no code, full variables, libraries or MCP connection settings), carry their
usage counts, labels and settable variables, and are filtered, sorted and paged by the server.
Each reader sees only the tools their role may view, with their own actions on each and
whether they may copy it.
"""

import datetime
import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from agents.models import (
    AgentDefinition,
    AgentInlineSurface,
    AgentInlineSurfacePythonTool,
    Surface,
    SurfaceMcpTool,
    SurfacePythonTool,
    ToolMode,
)
from rbac.models import OrganizationUser, RolePermission
from rbac.models.enums import Permission, ResourceType
from tables.models.graph_models import AgentNode, Graph
from tables.models.label_models import Label
from tables.models.python_models import PythonCode
from tables.models.secret_models import Secret
from tests.entity_permission_fixtures import ITEM_FACTORIES, client_of, give_rule, make_role
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tools.models import McpTool, PythonCodeTool

URL = "/api/tool-list/"
ROW_FIELDS = {
    "kind",
    "id",
    "name",
    "description",
    "built_in",
    "labels",
    "built_in_labels",
    "uses_secrets",
    "updated_at",
    "usage",
    "setting_variables",
    "entity_actions_allowed",
    "copy_blocked_reason",
}
ZERO_USAGE = {"agent_surface": 0, "shared_surface": 0, "inline_surface": 0}


# ---- helpers ----


def _in_org(client, org):
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


def _python(name, *, org=None, description="", labels=(), variables=None):
    """A custom tool of `org`, or a built-in one when `org` is None."""
    code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
    tool = PythonCodeTool.objects.create(
        name=name,
        description=description,
        python_code=code,
        org=org,
        built_in=org is None,
        variables=variables if variables is not None else [],
    )
    tool.labels.add(*labels)
    return tool


def _mcp(name, *, org, labels=()):
    tool = McpTool.objects.create(
        name=name, transport="https://example.com/mcp", tool_name="do_thing", org=org
    )
    tool.labels.add(*labels)
    return tool


def _label(name, *, org, parent=None, scope=Label.Scope.TOOL):
    return Label.objects.create(name=name, org=org, parent=parent, scope=scope)


def _attach(surface, tool):
    if isinstance(tool, McpTool):
        SurfaceMcpTool.objects.create(surface=surface, mcp_tool=tool, mode=ToolMode.ALLOW)
    else:
        SurfacePythonTool.objects.create(surface=surface, python_tool=tool, mode=ToolMode.ALLOW)


def _agent_surface(tool, org, agent=None):
    number = Surface.objects.count()
    agent = agent or AgentDefinition.objects.create(name=f"agent-{number}", org=org)
    _attach(Surface.objects.create(name=f"owned-{number}", org=org, owner_agent=agent), tool)


def _shared_surface(tool, org):
    _attach(Surface.objects.create(name=f"shared-{Surface.objects.count()}", org=org), tool)


def _inline_surface(python_tool, org, graph=None):
    graph = graph or Graph.objects.create(name=f"graph-{Graph.objects.count()}", org=org)
    agent_node = AgentNode.objects.create(graph=graph, node_name="agent_node")
    inline = AgentInlineSurface.objects.create(agent_node=agent_node)
    AgentInlineSurfacePythonTool.objects.create(
        agent_inline_surface=inline, python_tool=python_tool, mode=ToolMode.ALLOW
    )


def _key(tool):
    return ("mcp" if isinstance(tool, McpTool) else "custom", tool.id)


def _ok(response):
    assert response.status_code == 200, (response.status_code, getattr(response, "data", None))
    return response


def _get(client, **params):
    return _ok(client.get(URL, {"limit": 1000, **params}))


def _keys(response):
    return [(row["kind"], row["id"]) for row in response.data["results"]]


def _rows(response):
    return {(row["kind"], row["id"]): row for row in response.data["results"]}


def _names(response, tools):
    """Names (keys of `tools`) of the listed tools among `tools`, in the order the server returned them."""
    name_of = {_key(tool): name for name, tool in tools.items()}
    return [name_of[key] for key in _keys(response) if key in name_of]


# ---- fixtures ----


@pytest.fixture
def acme_client(client_as, admin_acme, acme):
    return _in_org(client_as(admin_acme), acme)


@pytest.fixture
def beta_client(client_as, django_user_model, beta, role_org_admin):
    from rbac.models import OrganizationUser

    user = django_user_model.objects.create_user(
        email="admin-beta-tool-list@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=beta, role=role_org_admin)
    return _in_org(client_as(user), beta)


# ---- visibility ----


@pytest.mark.django_db
def test_lists_the_orgs_tools_and_built_ins_but_never_another_orgs(acme_client, beta_client, acme, beta):
    tools = {
        "acme custom": _python("acme custom", org=acme),
        "acme mcp": _mcp("acme mcp", org=acme),
        "built in": _python("built in"),
        "beta custom": _python("beta custom", org=beta),
        "beta mcp": _mcp("beta mcp", org=beta),
    }

    assert set(_names(_get(acme_client), tools)) == {"acme custom", "acme mcp", "built in"}
    assert set(_names(_get(beta_client), tools)) == {"beta custom", "beta mcp", "built in"}


# ---- row shape ----


@pytest.mark.django_db
def test_rows_carry_only_the_slim_fields(acme_client, acme):
    custom = _python("with secret", org=acme, description="reads a key")
    custom.python_code.secrets.add(Secret.objects.create(name="api_key", value="x", org=acme))
    plain = _python("no secret", org=acme)
    mcp = _mcp("remote", org=acme)

    rows = _rows(_get(acme_client))

    for tool in (custom, plain, mcp):
        assert set(rows[_key(tool)]) == ROW_FIELDS
        assert rows[_key(tool)]["updated_at"]
    picked = ("name", "description", "built_in", "uses_secrets", "usage")
    assert {field: rows[_key(custom)][field] for field in picked} == {
        "name": "with secret",
        "description": "reads a key",
        "built_in": False,
        "uses_secrets": True,
        "usage": ZERO_USAGE,
    }
    assert rows[_key(plain)]["uses_secrets"] is False
    assert {field: rows[_key(mcp)][field] for field in ("name", "description", "built_in")} == {
        "name": "remote",
        "description": "",
        "built_in": False,
    }


def _variable(name, input_type, **extra):
    return {
        "name": name,
        "type": "string",
        "description": f"{name} description",
        "input_type": input_type,
        "required": True,
        "default_value": f"{name} default",
        **extra,
    }


@pytest.mark.django_db
def test_setting_variables_are_the_user_settable_variables_with_six_keys(acme_client, acme):
    settable = _python(
        "settable",
        org=acme,
        variables=[
            _variable("api_url", "user_input", secret_id=7, order=1),
            _variable("query", "agent_input"),
            _variable("region", "mixed"),
            "not a variable",
            {"input_type": "user_input"},
        ],
    )
    agent_only = _python("agent only", org=acme, variables=[_variable("query", "agent_input")])
    malformed = _python("malformed", org=acme, variables={"type": "object", "properties": {}})
    mcp = _mcp("remote", org=acme)

    rows = _rows(_get(acme_client))

    assert rows[_key(settable)]["setting_variables"] == [
        _variable("api_url", "user_input"),
        _variable("region", "mixed"),
    ]
    assert rows[_key(agent_only)]["setting_variables"] == []
    assert rows[_key(malformed)]["setting_variables"] == []
    assert rows[_key(mcp)]["setting_variables"] == []


# ---- usage ----


@pytest.mark.django_db
def test_usage_counts_each_surface_family_and_ignores_other_orgs(acme_client, acme, beta):
    custom = _python("used", org=acme)
    _agent_surface(custom, acme)
    _shared_surface(custom, acme)
    _shared_surface(custom, acme)
    _inline_surface(custom, acme)
    built_in = _python("built in used elsewhere")
    _agent_surface(built_in, beta)
    _shared_surface(built_in, beta)
    mcp = _mcp("mcp used", org=acme)
    _agent_surface(mcp, acme)

    rows = _rows(_get(acme_client))

    assert rows[_key(custom)]["usage"] == {"agent_surface": 1, "shared_surface": 2, "inline_surface": 1}
    assert rows[_key(built_in)]["usage"] == ZERO_USAGE
    assert rows[_key(mcp)]["usage"] == {"agent_surface": 1, "shared_surface": 0, "inline_surface": 0}


# ---- labels ----


@pytest.mark.django_db
def test_labels_are_the_active_orgs_and_built_in_labels_come_apart(acme_client, beta_client, acme, beta):
    acme_label = _label("Billing", org=acme)
    beta_label = _label("Ops", org=beta)
    built_in_label = _label("Storage", org=None)
    built_in = _python("File Create", labels=[acme_label, beta_label, built_in_label])

    acme_row = _rows(_get(acme_client))[_key(built_in)]
    beta_row = _rows(_get(beta_client))[_key(built_in)]

    assert (acme_row["labels"], acme_row["built_in_labels"]) == ([acme_label.id], [built_in_label.id])
    assert (beta_row["labels"], beta_row["built_in_labels"]) == ([beta_label.id], [built_in_label.id])


@pytest.fixture
def labelled(acme, beta):
    parent = _label("Parent", org=acme)
    child = _label("Child", org=acme, parent=parent)
    other = _label("Other", org=acme)
    storage = _label("Storage", org=None)
    storage_write = _label("Write", org=None, parent=storage)
    beta_label = _label("Theirs", org=beta)
    tools = {
        "child+other": _python("child and other", org=acme, labels=[child, other]),
        "parent": _mcp("parent only", org=acme, labels=[parent]),
        "other": _python("other only", org=acme, labels=[other]),
        "built-in write+other": _python("built in write", labels=[storage_write, other]),
        "built-in storage": _python("built in storage", labels=[storage]),
        "built-in beta label only": _python("built in beta", labels=[beta_label]),
        "none": _mcp("no labels", org=acme),
    }
    labels = {"parent": parent, "child": child, "other": other, "storage": storage}
    return tools, labels


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("ticked", "expected"),
    [
        (["parent"], {"child+other", "parent"}),
        (["parent", "other"], {"child+other"}),
        (["child"], {"child+other"}),
        (["storage"], {"built-in write+other", "built-in storage"}),
        (["storage", "other"], {"built-in write+other"}),
    ],
    ids=["descendant-counts", "and", "child-only", "built-in-label", "built-in-and-org-label"],
)
def test_labels_filter_needs_every_ticked_label_or_a_descendant(acme_client, labelled, ticked, expected):
    tools, labels = labelled

    response = _get(acme_client, labels=",".join(str(labels[name].id) for name in ticked))

    assert set(_names(response, tools)) == expected


@pytest.mark.django_db
def test_unlabeled_lists_tools_without_org_or_built_in_labels(acme_client, labelled):
    tools, _ = labelled

    response = _get(acme_client, unlabeled="true")

    # Another org's label is not a label in the active org.
    assert set(_names(response, tools)) == {"none", "built-in beta label only"}


# ---- type / search / usage filters ----


@pytest.fixture
def mixed(acme):
    return {
        "custom": _python("Weather Lookup", org=acme),
        "built-in": _python("weather built in"),
        "mcp": _mcp("MCP Weather", org=acme),
        "described": _python("Calendar", org=acme, description="weather in the description"),
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("type_param", "expected"),
    [
        ("custom", {"custom", "described"}),
        ("built-in", {"built-in"}),
        ("mcp", {"mcp"}),
        ("custom,mcp", {"custom", "described", "mcp"}),
    ],
)
def test_type_filter(acme_client, mixed, type_param, expected):
    assert set(_names(_get(acme_client, type=type_param), mixed)) == expected


@pytest.mark.django_db
def test_search_matches_the_name_case_insensitively_only(acme_client, mixed):
    assert set(_names(_get(acme_client, search="WEATHER"), mixed)) == {"custom", "built-in", "mcp"}


@pytest.fixture
def used(acme, beta):
    tools = {
        "agent": _python("agent only", org=acme),
        "shared": _mcp("shared only", org=acme),
        "inline": _python("inline only", org=acme),
        "unused": _python("unused", org=acme),
        "beta-only": _python("built in used by beta"),
    }
    _agent_surface(tools["agent"], acme)
    _shared_surface(tools["shared"], acme)
    _inline_surface(tools["inline"], acme)
    _agent_surface(tools["beta-only"], beta)
    return tools


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("usage", "expected"),
    [
        ("agent_surface", {"agent"}),
        ("shared_surface", {"shared"}),
        ("inline_surface", {"inline"}),
        ("agent_surface,inline_surface", {"agent", "inline"}),
        ("unused", {"unused", "beta-only"}),
    ],
)
def test_usage_filter(acme_client, used, usage, expected):
    assert set(_names(_get(acme_client, usage=usage), used)) == expected


# ---- sorting ----


@pytest.fixture
def sortable(acme):
    tools = {
        "delta": _python("delta", org=acme),
        "alpha": _python("alpha"),
        "charlie": _mcp("charlie", org=acme),
        "bravo": _python("bravo", org=acme),
    }
    for _ in range(3):
        _agent_surface(tools["delta"], acme)
    _agent_surface(tools["bravo"], acme)
    _shared_surface(tools["bravo"], acme)
    _shared_surface(tools["charlie"], acme)
    now = timezone.now()
    for name, hours_ago in (("charlie", 1), ("alpha", 2), ("delta", 3), ("bravo", 4)):
        tool = tools[name]
        type(tool).objects.filter(id=tool.id).update(updated_at=now - datetime.timedelta(hours=hours_ago))
    return tools


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("sort", "expected"),
    [
        ("name_asc", ["alpha", "bravo", "charlie", "delta"]),
        ("name_desc", ["delta", "charlie", "bravo", "alpha"]),
        ("most_used", ["delta", "bravo", "charlie", "alpha"]),
        ("unused_first", ["alpha", "charlie", "bravo", "delta"]),
        ("last_modified", ["charlie", "alpha", "delta", "bravo"]),
    ],
)
def test_sort_orders(acme_client, sortable, sort, expected):
    assert _names(_get(acme_client, sort=sort), sortable) == expected


@pytest.mark.django_db
@pytest.mark.parametrize(
    "sort", ["default", "last_modified", "name_asc", "name_desc", "most_used", "unused_first"]
)
def test_ties_go_custom_then_built_in_then_mcp(acme_client, acme, sort):
    # Created in reverse group order so creation order cannot decide.
    stamp = timezone.now() - datetime.timedelta(days=1)
    tools = {"mcp": _mcp("same", org=acme), "built-in": _python("same"), "custom": _python("same", org=acme)}
    for tool in tools.values():
        type(tool).objects.filter(id=tool.id).update(updated_at=stamp)

    response = _get(acme_client, sort=sort, search="same")

    assert _names(response, tools) == ["custom", "built-in", "mcp"]


# ---- paging ----


@pytest.mark.django_db
def test_limit_offset_paging(acme_client, acme):
    for index in range(3):
        _mcp(f"zqpage {index}", org=acme)

    first = _ok(acme_client.get(URL, {"search": "zqpage", "limit": 2}))
    second = _ok(acme_client.get(URL, {"search": "zqpage", "limit": 2, "offset": 2}))

    assert (first.data["count"], len(first.data["results"]), first.data["previous"]) == (3, 2, None)
    assert "offset=2" in first.data["next"]
    assert (second.data["count"], len(second.data["results"]), second.data["next"]) == (3, 1, None)
    assert second.data["previous"] is not None
    assert set(_keys(first)).isdisjoint(_keys(second))


@pytest.mark.django_db
def test_default_page_is_fifty_rows(acme_client, acme):
    McpTool.objects.bulk_create(
        McpTool(name=f"zqdefault {index}", transport="https://example.com/mcp", tool_name="t", org=acme)
        for index in range(51)
    )

    response = _ok(acme_client.get(URL, {"search": "zqdefault"}))

    assert (response.data["count"], len(response.data["results"])) == (51, 50)
    assert response.data["next"] is not None


@pytest.mark.django_db
def test_has_tools_and_has_exportable_tools_ignore_filters(acme_client, acme, beta):
    _python("their custom", org=beta)
    _mcp("their mcp", org=beta)
    _python("a built in")

    only_built_ins = _get(acme_client, search="matches nothing at all")
    _mcp("our mcp", org=acme)
    with_own = _get(acme_client, search="matches nothing at all")

    assert (only_built_ins.data["count"], only_built_ins.data["has_tools"]) == (0, True)
    assert only_built_ins.data["has_exportable_tools"] is False
    assert (with_own.data["has_tools"], with_own.data["has_exportable_tools"]) == (True, True)


# ---- refusals ----


@pytest.mark.django_db
@pytest.mark.parametrize(
    "params",
    [
        {"type": "python"},
        {"type": "custom,bogus"},
        {"usage": "sometimes"},
        {"usage": "unused,agent_surface"},
        {"sort": "newest"},
        {"labels": "LABEL:own", "unlabeled": "true"},
        {"labels": "LABEL:beta"},
        {"labels": "LABEL:agent"},
        {"labels": "999999999"},
        {"labels": "abc"},
        {"labels": "\u00b2"},
        {"labels": "\u0661"},
    ],
    ids=[
        "unknown-type",
        "one-unknown-type",
        "unknown-usage",
        "unused-mixed-with-buckets",
        "unknown-sort",
        "unlabeled-with-labels",
        "another-orgs-label",
        "not-a-tool-label",
        "missing-label",
        "not-an-id",
        # str.isdigit() accepts these, int() refuses the superscript: they must be refused like any bad id.
        "superscript-two",
        "arabic-indic-one",
    ],
)
def test_bad_params_are_400(acme_client, acme, beta, params):
    label_ids = {
        "LABEL:own": _label("Own", org=acme).id,
        "LABEL:beta": _label("Theirs", org=beta).id,
        "LABEL:agent": _label("Agents", org=acme, scope=Label.Scope.AGENT).id,
    }
    query = {name: label_ids.get(value, value) for name, value in params.items()}

    response = acme_client.get(URL, query)

    assert response.status_code == 400, (response.status_code, getattr(response, "data", None))
    if params.get("labels") in ("abc", "\u00b2", "\u0661"):
        assert response.json() == acme_client.get(URL, {"labels": "abc"}).json()


@pytest.mark.django_db
@pytest.mark.parametrize(("permissions", "status"), [(Permission.CREATE, 403), (Permission.READ, 200)])
def test_needs_tools_read(client_as, custom_role_user, acme, permissions, status):
    user = custom_role_user(acme, f"tools-{int(permissions)}@example.com", {ResourceType.TOOLS: permissions})

    response = _in_org(client_as(user), acme).get(URL)

    assert response.status_code == status


# ---- per-item rules ----
# The custom role "Support" may View (and create) tools, agents and flows and View secrets
# and surfaces by default; own rules widen or hide single items.

READ, CREATE, UPDATE, DELETE, USE = (
    Permission.READ,
    Permission.CREATE,
    Permission.UPDATE,
    Permission.DELETE,
    Permission.USE,
)


@pytest.fixture
def support_role(acme):
    return make_role(
        acme,
        "Support",
        **{
            ResourceType.TOOLS.value: int(READ | CREATE),
            ResourceType.SECRETS.value: int(READ),
            ResourceType.AGENTS.value: int(READ),
            ResourceType.FLOWS.value: int(READ),
            ResourceType.SURFACES.value: int(READ),
        },
    )


@pytest.fixture
def support_client(django_user_model, acme, support_role):
    user = django_user_model.objects.create_user(
        email="support-tool-list@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=support_role)
    return client_of(user, acme)


@pytest.mark.django_db
def test_tool_list_hides_a_tool_hidden_by_a_rule(support_client, support_role, acme):
    for hidden in (_python("Payroll export", org=acme), _mcp("Payroll sync", org=acme)):
        give_rule(support_role, hidden, 0)
    only_hidden = _get(support_client)
    shown = _python("Order lookup", org=acme)
    visible_agent = AgentDefinition.objects.create(name="Order desk", org=acme)
    hidden_agent = AgentDefinition.objects.create(name="Payroll agent", org=acme)
    visible_flow = Graph.objects.create(name="Refunds flow", org=acme)
    hidden_flow = Graph.objects.create(name="Payroll flow", org=acme)
    give_rule(support_role, hidden_agent, 0)
    give_rule(support_role, hidden_flow, 0)
    for agent in (visible_agent, hidden_agent):
        _agent_surface(shown, acme, agent=agent)
    for flow in (visible_flow, hidden_flow):
        _inline_surface(shown, acme, graph=flow)

    listed = _get(support_client)

    assert (only_hidden.data["count"], only_hidden.data["results"]) == (0, [])
    assert (only_hidden.data["has_tools"], only_hidden.data["has_exportable_tools"]) == (False, False)
    assert (listed.data["count"], _keys(listed)) == (1, [_key(shown)])
    assert (listed.data["has_tools"], listed.data["has_exportable_tools"]) == (True, True)
    # The surfaces of the hidden agent and the hidden flow are not counted.
    assert _rows(listed)[_key(shown)]["usage"] == {
        "agent_surface": 1,
        "shared_surface": 0,
        "inline_surface": 1,
    }


@pytest.mark.django_db
def test_a_reader_who_may_not_view_surfaces_sees_every_tool_unused(support_client, support_role, acme):
    # Counted or filtered by usage, the list would tell what surfaces hidden from the reader hold.
    RolePermission.objects.filter(role=support_role, resource_type=ResourceType.SURFACES.value).delete()
    used = _python("Order lookup", org=acme)
    _agent_surface(used, acme, agent=AgentDefinition.objects.create(name="Order desk", org=acme))
    _shared_surface(used, acme)
    _inline_surface(used, acme, graph=Graph.objects.create(name="Refunds flow", org=acme))

    assert _rows(_get(support_client))[_key(used)]["usage"] == ZERO_USAGE
    assert _keys(_get(support_client, usage="unused")) == [_key(used)]
    assert _keys(_get(support_client, usage="agent_surface,shared_surface,inline_surface")) == []


@pytest.mark.django_db
def test_tool_list_rows_carry_the_readers_actions(support_client, support_role, acme):
    tools = {
        "python view-only": _python("Order lookup", org=acme),
        "mcp view-only": _mcp("Order search", org=acme),
        "python editable": _python("Refund helper", org=acme),
        "mcp editable": _mcp("Refund sync", org=acme),
        "built-in": _python("Web search"),
    }
    for name in ("python editable", "mcp editable"):
        give_rule(support_role, tools[name], READ | UPDATE | DELETE)

    rows = _rows(_get(support_client))

    assert {name: rows[_key(tool)]["entity_actions_allowed"] for name, tool in tools.items()} == {
        "python view-only": ["read"],
        "mcp view-only": ["read"],
        "python editable": ["read", "update", "delete"],
        "mcp editable": ["read", "update", "delete"],
        "built-in": ["read"],
    }


@pytest.mark.django_db
def test_tool_list_copy_blocked_names_no_hidden_secret(support_client, support_role, acme):
    make_secret = ITEM_FACTORIES["secret"]
    usable = make_secret(acme, "OpenAI key")
    view_only = make_secret(acme, "Stripe key")
    hidden = make_secret(acme, "Payroll key")
    # Use comes from each secret's own rule; the role's Default Actions hold no Use.
    give_rule(support_role, usable, READ | USE)
    give_rule(support_role, hidden, 0)

    def python_reading(name, *secrets):
        tool = _python(name, org=acme)
        tool.python_code.secrets.set(secrets)
        return tool

    def mcp_authenticated_by(name, secret):
        return McpTool.objects.create(
            name=name,
            transport="https://example.com/mcp",
            tool_name="do_thing",
            auth_secret=secret,
            org=acme,
        )

    tools = {
        "no secret": _python("Order lookup", org=acme),
        "usable": python_reading("Refund helper", usable),
        "view-only": python_reading("Invoice reader", usable, view_only),
        "hidden": python_reading("Bonus export", usable, hidden),
        "mcp usable": mcp_authenticated_by("Refund sync", usable),
        "mcp view-only": mcp_authenticated_by("Invoice sync", view_only),
    }

    rows = _rows(_get(support_client))
    reasons = {name: rows[_key(tool)]["copy_blocked_reason"] for name, tool in tools.items()}

    assert {name: reason is None for name, reason in reasons.items()} == {
        "no secret": True,
        "usable": True,
        "view-only": False,
        "hidden": False,
        "mcp usable": True,
        "mcp view-only": False,
    }
    for name in ("view-only", "hidden", "mcp view-only"):
        assert isinstance(reasons[name], str) and reasons[name].strip(), (name, reasons[name])
    # A secret out of the reader's sight is neither named nor counted.
    assert hidden.name not in reasons["hidden"], reasons["hidden"]
    assert not re.search(r"\d", reasons["hidden"]), reasons["hidden"]


# ---- query count ----


def _populate(org, count, label, built_in_label):
    """`count` tools of both kinds, each labelled and used; the Python ones read a secret and have settable variables."""
    secret = Secret.objects.create(name=f"secret-{Secret.objects.count()}", value="x", org=org)
    for index in range(count):
        if index % 2:
            tool = _mcp(f"zqcount mcp {count}-{index}", org=org, labels=[label])
        else:
            tool = _python(
                f"zqcount py {count}-{index}",
                org=org,
                labels=[label],
                variables=[_variable("api_url", "user_input")],
            )
            tool.python_code.secrets.add(secret)
        _shared_surface(tool, org)
    built_in = _python(f"zqcount built in {count}", labels=[label, built_in_label])
    _agent_surface(built_in, org)


@pytest.mark.django_db
@pytest.mark.parametrize("reader", ["org admin", "role with own rules"])
def test_query_count_does_not_grow_with_the_page(
    request, acme, support_role, django_assert_max_num_queries, reader
):
    client = request.getfixturevalue("acme_client" if reader == "org admin" else "support_client")
    label = _label("Counted", org=acme)
    built_in_label = _label("Built", org=None)

    def populate(count):
        _populate(acme, count, label, built_in_label)
        if reader == "role with own rules":
            # The page's actions and copy reasons read these rules.
            give_rule(support_role, Secret.objects.filter(org=acme).latest("id"), READ | USE)
            give_rule(support_role, McpTool.objects.filter(org=acme).latest("id"), READ | UPDATE)

    populate(5)
    with CaptureQueriesContext(connection) as small_page:
        _ok(client.get(URL, {"search": "zqcount", "sort": "most_used"}))

    populate(50)
    with django_assert_max_num_queries(len(small_page.captured_queries)):
        response = _ok(client.get(URL, {"search": "zqcount", "sort": "most_used"}))

    assert len(response.data["results"]) == 50
