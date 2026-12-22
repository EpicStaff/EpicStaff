"""The kinds of items a role can hold its own actions on, and the rule "every action needs View"."""

import pytest

from rbac.access.catalog import grantable_bits_for, recommended_with_for
from rbac.access.entity_permissions import (
    ENTITY_PERMISSION_KINDS,
    PER_ENTITY_RESOURCE_TYPES,
    ActionDependencies,
    kind_for,
    kind_for_model,
    kinds_of,
)
from rbac.models import Role, RoleFlowEntityPermission
from rbac.models.enums import Permission, ResourceType
from tables.models import Graph, PythonCode, Secret
from tools.models import PythonCodeTool
from tests.entity_permission_fixtures import *  # noqa: F401,F403
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

VIEW_EDIT_DELETE_EXPORT = Permission.READ | Permission.UPDATE | Permission.DELETE | Permission.EXPORT

ALL_KINDS = pytest.mark.parametrize(
    "kind", ENTITY_PERMISSION_KINDS.values(), ids=list(ENTITY_PERMISSION_KINDS)
)


def test_registry_holds_the_seven_kinds():
    assert set(ENTITY_PERMISSION_KINDS) == {
        "flow", "agent", "python_tool", "mcp_tool", "knowledge_source", "secret", "file",
    }


@pytest.mark.parametrize(
    ("code", "resource_type", "entity_actions", "reference_action", "supports_auto_grant"),
    [
        ("flow", ResourceType.FLOWS, VIEW_EDIT_DELETE_EXPORT | Permission.USE, Permission.USE, True),
        ("agent", ResourceType.AGENTS, VIEW_EDIT_DELETE_EXPORT, Permission.READ, True),
        ("python_tool", ResourceType.TOOLS, VIEW_EDIT_DELETE_EXPORT, Permission.READ, True),
        ("mcp_tool", ResourceType.TOOLS, VIEW_EDIT_DELETE_EXPORT, Permission.READ, True),
        ("knowledge_source", ResourceType.KNOWLEDGE_SOURCES, VIEW_EDIT_DELETE_EXPORT, Permission.READ, True),
        ("secret", ResourceType.SECRETS, Permission.READ | Permission.UPDATE | Permission.USE | Permission.DELETE, Permission.USE, True),
        # A file row never holds Create; a folder row may (the drop box), through its dependencies.
        ("file", ResourceType.FILES, VIEW_EDIT_DELETE_EXPORT, Permission.READ, False),
    ],
)
def test_kind_values(code, resource_type, entity_actions, reference_action, supports_auto_grant):
    kind = kind_for(code)

    assert kind.code == code
    assert kind.resource_type == resource_type
    assert kind.entity_actions == entity_actions
    assert kind.reference_action == reference_action
    assert kind.supports_auto_grant is supports_auto_grant


def test_per_entity_resource_types_are_the_six():
    assert PER_ENTITY_RESOURCE_TYPES == {
        "flows", "agents", "tools", "knowledge_sources", "secrets", "files",
    }


def test_tools_resource_type_has_two_kinds():
    assert [kind.code for kind in kinds_of("tools")] == ["python_tool", "mcp_tool"]


def test_resource_type_outside_the_six_has_no_kinds():
    assert kinds_of("llm_configs") == ()


def test_unknown_kind_code_names_the_known_codes():
    with pytest.raises(ValueError, match="'folder'.*flow, agent, python_tool"):
        kind_for("folder")


def test_kind_is_found_by_its_item_model():
    assert kind_for_model(Graph) is kind_for("flow")
    assert kind_for_model(PythonCodeTool) is kind_for("python_tool")
    assert kind_for_model(Role) is None


@ALL_KINDS
def test_every_kind_model_and_rule_model_resolve(kind):
    link = kind.rule_model._meta.get_field(kind.link_field)

    assert link.related_model is kind.model
    assert kind.model._meta.get_field(kind.name_field).get_internal_type() in {"CharField", "TextField"}


@ALL_KINDS
def test_every_kind_action_is_grantable_on_its_resource_type(kind):
    grantable = grantable_bits_for(kind.resource_type)

    assert kind.entity_actions & ~grantable == 0
    assert kind.reference_action & ~kind.entity_actions == 0
    assert kind.dependencies.violations(int(kind.entity_actions)) == []


FILE_DEPENDENCIES = kind_for("file").dependencies


@pytest.mark.parametrize(
    ("dependencies", "mask", "is_folder_rule", "expected"),
    [
        (ActionDependencies(), Permission.UPDATE, False, ["update"]),
        (ActionDependencies(), 0, False, []),
        (ActionDependencies(), Permission.READ, False, []),
        (ActionDependencies(), Permission.READ | Permission.UPDATE | Permission.USE, False, []),
        (ActionDependencies(), Permission.UPDATE | Permission.DELETE | Permission.USE, False, ["update", "delete", "use"]),
        # Only a kind that declares the exemption gets it: a drop box exists for folders alone.
        (ActionDependencies(), Permission.CREATE, True, ["create"]),
        (FILE_DEPENDENCIES, Permission.CREATE, True, []),
        (FILE_DEPENDENCIES, Permission.CREATE, False, ["create"]),
        (FILE_DEPENDENCIES, Permission.CREATE | Permission.UPDATE, True, ["update"]),
        (FILE_DEPENDENCIES, Permission.READ | Permission.CREATE | Permission.UPDATE, True, []),
    ],
)
def test_every_action_needs_view(dependencies, mask, is_folder_rule, expected):
    assert dependencies.violations(int(mask), is_folder_rule=is_folder_rule) == expected


def test_only_the_file_kind_exempts_create_on_a_folder_rule():
    exempting = [
        code
        for code, kind in ENTITY_PERMISSION_KINDS.items()
        if kind.dependencies.violations(int(Permission.CREATE), is_folder_rule=True) == []
    ]

    assert exempting == ["file"]


@pytest.mark.django_db
def test_catalog_lists_entity_actions(client_as, admin_acme):
    catalog = client_as(admin_acme).get("/api/permissions/catalog/").json()

    entity_actions = {
        resource["code"]: resource["entity_actions"]
        for resource in catalog["resource_types"]
        if resource["entity_actions"]
    }
    assert entity_actions == {
        "flows": ["read", "update", "delete", "export", "use"],
        "agents": ["read", "update", "delete", "export"],
        "tools": ["read", "update", "delete", "export"],
        "knowledge_sources": ["read", "update", "delete", "export"],
        "files": ["read", "update", "delete", "export"],
        "secrets": ["read", "update", "delete", "use"],
    }
    llm_configs = next(r for r in catalog["resource_types"] if r["code"] == "llm_configs")
    assert llm_configs["entity_actions"] == []


def test_files_create_no_longer_recommends_flows_read():
    assert recommended_with_for("files")["create"] == [{"resource_type": "files", "action": "read"}]


@pytest.fixture
def support_role(acme):
    return Role.objects.create(name="Support", org=acme, is_built_in=False)


@pytest.mark.django_db
def test_own_rule_replaces_the_default_actions(acme, support_role, django_assert_num_queries):
    other_role = Role.objects.create(name="Finance", org=acme, is_built_in=False)
    with_rule = Graph.objects.create(name="with rule", org=acme)
    with_no_actions = Graph.objects.create(name="with no actions", org=acme)
    without_rule = Graph.objects.create(name="without rule", org=acme)
    RoleFlowEntityPermission.objects.create(
        role=support_role, graph=with_rule, permissions=Permission.READ | Permission.UPDATE
    )
    RoleFlowEntityPermission.objects.create(role=support_role, graph=with_no_actions, permissions=0)
    RoleFlowEntityPermission.objects.create(
        role=other_role, graph=without_rule, permissions=Permission.READ | Permission.DELETE
    )

    annotated = kind_for("flow").with_actions(
        Graph.objects.filter(org=acme), role=support_role, default_mask=int(Permission.READ)
    )

    with django_assert_num_queries(1):
        masks = {graph.name: graph.entity_permissions_mask for graph in annotated}
    assert masks == {"with rule": 6, "with no actions": 0, "without rule": 2}


def _in_scope(kind_code, org):
    kind = kind_for(kind_code)
    return set(kind.model.all_objects.filter(kind.org_scope_q(org.id)).values_list("name", flat=True))


@ALL_KINDS
@pytest.mark.django_db
def test_org_scope_keeps_other_organizations_out(kind, acme, beta):
    own = ITEM_FACTORIES[kind.code](acme, "acme item")
    foreign = ITEM_FACTORIES[kind.code](beta, "beta item")

    in_scope = kind.model._base_manager.filter(kind.org_scope_q(acme.id))

    assert in_scope.filter(pk=own.pk).exists()
    assert not in_scope.filter(pk=foreign.pk).exists()


@pytest.mark.django_db
def test_org_scope_of_python_tools_includes_built_ins(acme, beta):
    def make_tool(name, **fields):
        code = PythonCode.objects.create(
            code="def main(): return 1", entrypoint="main", global_kwargs={}
        )
        PythonCodeTool.objects.create(name=name, description="", python_code=code, **fields)

    make_tool("shared built-in", built_in=True, org=None)
    make_tool("acme tool", org=acme)
    make_tool("beta tool", org=beta)

    created = {"shared built-in", "acme tool", "beta tool"}
    assert _in_scope("python_tool", acme) & created == {"shared built-in", "acme tool"}


@pytest.mark.django_db
def test_org_scope_of_secrets_leaves_system_secrets_out(acme, beta):
    Secret.all_objects.create(name="ACME_KEY", value="ciphertext", org=acme)
    Secret.all_objects.create(name="system_storage", value="ciphertext", org=acme, system=True)
    Secret.all_objects.create(name="BETA_KEY", value="ciphertext", org=beta)

    assert _in_scope("secret", acme) == {"ACME_KEY"}
