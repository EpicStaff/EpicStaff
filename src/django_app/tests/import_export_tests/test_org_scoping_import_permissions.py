import json
import pytest

from django.urls import reverse
from rest_framework.test import APIClient

from tables.models import Graph
from ai_models.models import LLMConfig
from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.services.import_service import ImportService
from tables.import_export.schemas import ImportSettings
from rbac.access.effective import EffectivePermissions
from rbac.models.enums import Permission, ResourceType
from rbac.models import OrganizationUser, Role
from rbac.models.role import RolePermission
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file


CREATE_AND_READ = int(Permission.CREATE | Permission.READ)


def _ep(by_resource):
    return EffectivePermissions(is_superadmin=False, role=None, by_resource=by_resource)


def _graph_export_forcing_config_create(export_service, graph):
    # Tweaking the embedded LLM config's custom_name makes find_existing miss,
    # so the import must CREATE a new LLMConfig (find_existing is global, not
    # org-scoped, so an untouched config would otherwise be reused).
    export_data = export_service.export_entities(
        EntityType.GRAPH, [graph.id], policy=UNRESTRICTED_EXPORT_POLICY
    ).data
    export_data[EntityType.LLM_CONFIG][0]["custom_name"] = "Unique Import Config ZZZ"
    return export_data


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("forces_config_create", "granted"),
    [
        (
            True,
            # The agent definition points at the newly created LLM config, so its reuse
            # lookup misses too and it is created as well (AGENTS), together with its own
            # copy of the surface it owns (SURFACES).
            {
                ResourceType.FLOWS: CREATE_AND_READ,
                ResourceType.LLM_CONFIGS: CREATE_AND_READ,
                ResourceType.AGENTS: CREATE_AND_READ,
                ResourceType.SURFACES: CREATE_AND_READ,
                # The agent's tool is reused only when the importer can view it.
                ResourceType.TOOLS: int(Permission.READ),
            },
        ),
        # The embedded LLM config is reused, so only the flow itself needs create; the
        # agent and its tool are reused only when the importer can view them.
        (
            False,
            {
                ResourceType.FLOWS: CREATE_AND_READ,
                ResourceType.AGENTS: int(Permission.READ),
                ResourceType.TOOLS: int(Permission.READ),
            },
        ),
    ],
    ids=["create-every-dependency", "reuse-needs-no-create-permission"],
)
def test_import_needs_create_permission_only_for_rows_it_creates(
    exportable_graph_with_agent_node, export_service, default_org, forces_config_create, granted
):
    if forces_config_create:
        export_data = _graph_export_forcing_config_create(
            export_service, exportable_graph_with_agent_node
        )
    else:
        export_data = export_service.export_entities(
            EntityType.GRAPH,
            [exportable_graph_with_agent_node.id],
            policy=UNRESTRICTED_EXPORT_POLICY,
        ).data
    permissions = _ep(granted)
    graphs_before = Graph.objects.count()

    ImportService(entity_registry).import_data(
        export_data,
        export_data["main_entity"],
        settings=ImportSettings(),
        org_id=default_org.id,
        effective_permissions=permissions,
    )

    assert Graph.objects.count() == graphs_before + 1


def _import_client(user, org):
    c = APIClient()
    c.force_authenticate(user=user)
    c.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return c


@pytest.mark.django_db
class TestImportPermissionEndpoint:
    def test_member_with_flows_only_role_is_denied_and_nothing_is_kept(
        self, exportable_graph_with_agent_node, export_service, default_org, django_user_model
    ):
        # Custom role: can create FLOWS (passes the main-entity gate) but has no
        # LLM_CONFIGS permission (fails on the dependency create).
        role = Role.objects.create(
            name="ImporterFlowsOnly", org=default_org, is_built_in=False
        )
        RolePermission.objects.create(
            role=role,
            resource_type=ResourceType.FLOWS,
            permissions=int(Permission.CREATE | Permission.READ),
        )
        user = django_user_model.objects.create_user(
            email="importer@example.com", password="StrongPass123!"
        )
        OrganizationUser.objects.create(user=user, org=default_org, role=role)

        export_data = _graph_export_forcing_config_create(
            export_service, exportable_graph_with_agent_node
        )
        file = data_to_json_file(data=export_data, filename="flow.json")

        graphs_before = Graph.objects.count()
        configs_before = LLMConfig.objects.count()
        client = _import_client(user, default_org)
        resp = client.post(
            reverse("graphs-import-entity"), {"file": file}, format="multipart"
        )

        assert resp.status_code == 403
        assert "llm_configs" in json.dumps(resp.json())
        assert Graph.objects.count() == graphs_before
        assert LLMConfig.objects.count() == configs_before
