import pytest
from django.db import IntegrityError, transaction

from rbac.models import (
    Role,
    RoleAgentEntityPermission,
    RoleEntityPermissionBase,
    RoleFileEntityPermission,
    RoleFlowEntityPermission,
    RoleKnowledgeSourceEntityPermission,
    RoleMcpToolEntityPermission,
    RolePermission,
    RolePythonToolEntityPermission,
    RoleSecretEntityPermission,
)
from rbac.models.enums import ResourceType
from tables.models import Graph, StorageFile
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tables.services.recycle_bin.restore_service import RestoreService
from tables.services.soft_delete import is_kept_link
from tables.services.storage_service.manager import StorageManager
from tables.services.storage_service.recycle_bin import StorageRecycleBinService
from tests.storage_tests.in_memory_backend import InMemoryStorageBackend, seed_file


@pytest.fixture
def custom_role(graph):
    # In the flow's organization: a purge refuses to cascade into another organization's rows.
    return Role.objects.create(name="Flow editors", org=graph.org, is_built_in=False)


@pytest.mark.django_db
def test_rule_is_unique_per_role_and_item(custom_role, graph):
    RoleFlowEntityPermission.objects.create(role=custom_role, graph=graph, permissions=2)
    with pytest.raises(IntegrityError), transaction.atomic():
        RoleFlowEntityPermission.objects.create(role=custom_role, graph=graph, permissions=6)


@pytest.mark.django_db
def test_rules_go_with_the_role(custom_role, graph):
    RoleFlowEntityPermission.objects.create(role=custom_role, graph=graph, permissions=2)

    custom_role.delete()

    assert RoleFlowEntityPermission.objects.count() == 0


@pytest.mark.django_db
def test_rules_go_with_a_purged_item(custom_role, graph):
    RoleFlowEntityPermission.objects.create(role=custom_role, graph=graph, permissions=2)
    move_to_recycle_bin(graph, None)

    Graph.all_objects.get(pk=graph.pk).purge()

    assert RoleFlowEntityPermission.objects.count() == 0


@pytest.mark.django_db
def test_rules_stay_when_the_item_is_binned(custom_role, graph):
    rule = RoleFlowEntityPermission.objects.create(role=custom_role, graph=graph, permissions=2)

    move_to_recycle_bin(graph, None)

    assert not Graph.objects.filter(pk=graph.pk).exists()
    rule.refresh_from_db()
    assert rule.graph_id == graph.pk
    assert rule.permissions == 2

    RestoreService.restore(Graph.all_objects.get(pk=graph.pk))

    assert Graph.objects.filter(pk=graph.pk).exists()
    assert RoleFlowEntityPermission.objects.get(pk=rule.pk).permissions == 2


@pytest.mark.django_db
def test_a_file_rule_stays_while_the_file_is_binned_and_goes_on_purge(default_org):
    # In the file's organization: a purge refuses to cascade into another organization's rows.
    file_readers = Role.objects.create(name="File readers", org=default_org, is_built_in=False)
    storage_manager = StorageManager(InMemoryStorageBackend(organization_prefix=""))
    seed_file(storage_manager._backend, default_org.id, "a.txt", b"a")
    storage_file = StorageFile.objects.get(org=default_org, path="a.txt")
    rule = RoleFileEntityPermission.objects.create(
        role=file_readers, storage_file=storage_file, permissions=2
    )

    storage_manager.delete(default_org.id, "a.txt", user=None)

    assert not StorageFile.objects.filter(pk=storage_file.pk).exists()
    assert RoleFileEntityPermission.objects.filter(pk=rule.pk).exists()

    StorageRecycleBinService(storage_manager).purge(default_org.id, storage_file.pk, actor="test")

    assert not RoleFileEntityPermission.objects.filter(pk=rule.pk).exists()


@pytest.mark.django_db
def test_new_columns_default(custom_role):
    role_permission = RolePermission.objects.create(role=custom_role, resource_type=ResourceType.FLOWS)

    role_permission.refresh_from_db()
    assert role_permission.auto_grant_new_entities is True
    assert role_permission.allowed_permissions == 0


@pytest.mark.parametrize(
    "model, table",
    [
        (RoleFlowEntityPermission, "rbac_role_flow_entity_permission"),
        (RoleAgentEntityPermission, "rbac_role_agent_entity_permission"),
        (RolePythonToolEntityPermission, "rbac_role_python_tool_entity_permission"),
        (RoleMcpToolEntityPermission, "rbac_role_mcp_tool_entity_permission"),
        (RoleKnowledgeSourceEntityPermission, "rbac_role_knowledge_source_entity_permission"),
        (RoleSecretEntityPermission, "rbac_role_secret_entity_permission"),
        (RoleFileEntityPermission, "rbac_role_file_entity_permission"),
    ],
)
def test_table_names(model, table):
    assert model._meta.db_table == table


@pytest.mark.parametrize(
    "model", RoleEntityPermissionBase.__subclasses__(), ids=lambda model: model.__name__
)
def test_every_rule_kind_keeps_its_item_link_while_the_item_is_binned(model):
    # Without the declaration, binning the item hard-deletes its rules.
    (item_field,) = [
        field
        for field in model._meta.concrete_fields
        if field.is_relation and field.name != "role"
    ]

    assert is_kept_link(item_field.remote_field)
