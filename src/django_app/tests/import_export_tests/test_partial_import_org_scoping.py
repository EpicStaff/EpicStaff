import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from tables.models import Graph
from ai_models.models import LLMConfig, LLMModel, Provider
from tables.models.graph_models import ClassificationDecisionTableNode
from rbac.models import Organization, OrganizationUser, Role
from rbac.models.enums import BuiltInRole, Permission, ResourceType
from rbac.models.role import RolePermission
from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.services.partial_export_service import (
    GraphPartialExportService,
    NodeRef,
)
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file


def _partial_client(user, org):
    c = APIClient()
    c.force_authenticate(user=user)
    c.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return c


def _cdt_node_export(cdt_node):
    """Partial-export a single ClassificationDecisionTableNode (pulls its default_llm_config as a dep)."""
    result = GraphPartialExportService(entity_registry).export(
        [
            NodeRef(
                entity_type=EntityType.CLASSIFICATION_DECISION_TABLE_NODE,
                node_id=cdt_node.id,
            )
        ],
        org_id=cdt_node.graph.org_id,
        policy=UNRESTRICTED_EXPORT_POLICY,
    )
    assert not result.has_errors, result.errors
    return result.data


def _custom_role(org, resource_perms: dict):
    role = Role.objects.create(name="PartialImporter", org=org, is_built_in=False)
    for resource_type, mask in resource_perms.items():
        RolePermission.objects.create(
            role=role, resource_type=resource_type, permissions=int(mask)
        )
    return role


def _member(django_user_model, org, role, email):
    user = django_user_model.objects.create_user(email=email, password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=org, role=role)
    return user


@pytest.fixture
def org_owning_the_llm_config(db):
    """A different org than the one importing, so `LLMConfigStrategy.find_existing`
    (org-scoped) never matches it — the dependency is deterministically created
    fresh on every import."""
    return Organization.objects.create(name="Org Owns The LLM Config")


@pytest.fixture
def cdt_node(org_owning_the_llm_config, default_org):
    provider, _ = Provider.objects.get_or_create(name="openai")
    model = LLMModel.objects.create(
        name="gpt-4o-partial-import-scoping", llm_provider=provider
    )
    llm_config = LLMConfig.objects.create(
        custom_name="partial-import-scoping-cfg",
        model=model,
        org=org_owning_the_llm_config,
    )
    # The graph itself lives in the org that will run the partial import
    # (view-level org-scoping resolves the graph by the active org); only the
    # node's default_llm_config dependency is scoped to a different org, so
    # `LLMConfigStrategy.find_existing` (org-scoped) never matches it and the
    # dependency is deterministically created fresh on every import.
    graph = Graph.objects.create(name="partial-import-scoping-graph", org=default_org)
    return ClassificationDecisionTableNode.objects.create(
        graph=graph, default_llm_config=llm_config, node_name="cdt_node"
    )


def _org_admin(django_user_model, org):
    role = Role.objects.get(name=BuiltInRole.ORG_ADMIN, is_built_in=True)
    return _member(django_user_model, org, role, "orgadmin@example.com")


def _flows_update_only(django_user_model, org):
    # View and Edit on flows pass the view gate (a flow the role cannot View answers
    # 404), but the LLM config dependency needs LLM_CONFIGS.CREATE.
    role = _custom_role(org, {ResourceType.FLOWS: Permission.READ | Permission.UPDATE})
    return _member(django_user_model, org, role, "flows-only@example.com")


def _flows_read_only(django_user_model, org):
    role = _custom_role(org, {ResourceType.FLOWS: Permission.READ})
    return _member(django_user_model, org, role, "readonly@example.com")


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("make_user", "expected_status", "configs_created"),
    [
        # Regression: partial import used to create the dependency with org=None (500).
        (lambda django_user_model, org, superadmin_user: superadmin_user, 200, 1),
        (lambda django_user_model, org, _: _org_admin(django_user_model, org), 200, 1),
        (lambda django_user_model, org, _: _flows_update_only(django_user_model, org), 403, 0),
        (lambda django_user_model, org, _: _flows_read_only(django_user_model, org), 403, 0),
    ],
    ids=["superadmin", "org-admin", "flows-update-only", "flows-read-only"],
)
def test_partial_import_creates_dependencies_in_the_active_org_only_when_permitted(
    cdt_node,
    default_org,
    django_user_model,
    superadmin_user,
    make_user,
    expected_status,
    configs_created,
):
    user = make_user(django_user_model, default_org, superadmin_user)
    file = data_to_json_file(data=_cdt_node_export(cdt_node), filename="nodes.json")
    llm_configs_before = LLMConfig.objects.count()

    response = _partial_client(user, default_org).post(
        reverse("graphs-partial-import", args=[cdt_node.graph.id]),
        {"file": file},
        format="multipart",
    )

    assert response.status_code == expected_status, response.content
    assert LLMConfig.objects.count() == llm_configs_before + configs_created
    assert (
        LLMConfig.objects.filter(
            org=default_org, custom_name="partial-import-scoping-cfg"
        ).count()
        == configs_created
    )
