"""A webhook trigger's Online / Offline switch travels in the export file and comes back on
import; a file without it imports the trigger Online."""

import copy

import pytest

from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.schemas import ImportSettings
from tables.import_export.services.import_service import ImportService
from tables.models import Graph, PythonCode, WebhookTrigger, WebhookTriggerNode
from tables.models.webhook_models import ProviderType
from tests.helpers import UNRESTRICTED_EXPORT_POLICY
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


def _export_graph_with_trigger(export_service, org, *, is_enabled: bool) -> dict:
    graph = Graph.objects.create(name="online-switch-graph", org=org)
    trigger = WebhookTrigger.objects.create(
        path="orders", org=org, provider_type=ProviderType.DIRECT, is_enabled=is_enabled
    )
    code = PythonCode.objects.create(code="def main(): ...", entrypoint="main")
    WebhookTriggerNode.objects.create(
        graph=graph, node_name="hook", webhook_trigger=trigger, python_code=code
    )
    return export_service.export_entities(
        EntityType.GRAPH, [graph.id], policy=UNRESTRICTED_EXPORT_POLICY
    ).data


def _import_graph(export_data: dict, org) -> WebhookTrigger:
    id_mapper, _ = ImportService(entity_registry).import_data(
        copy.deepcopy(export_data), EntityType.GRAPH, settings=ImportSettings(), org_id=org.id
    )
    graph_id = id_mapper.get_created_ids(EntityType.GRAPH)[0]
    return WebhookTriggerNode.objects.get(graph_id=graph_id).webhook_trigger


@pytest.mark.django_db
class TestOnlineSwitchImportExport:
    @pytest.mark.parametrize("is_enabled", [False, True], ids=["offline", "online"])
    def test_the_switch_survives_a_round_trip(self, export_service, acme, beta, is_enabled):
        export_data = _export_graph_with_trigger(export_service, acme, is_enabled=is_enabled)

        [exported] = export_data[EntityType.WEBHOOK_TRIGGER]
        imported = _import_graph(export_data, beta)

        assert exported["is_enabled"] is is_enabled
        assert imported.org_id == beta.id
        assert imported.is_enabled is is_enabled

    def test_a_file_without_the_switch_imports_the_trigger_online(
        self, export_service, acme, beta
    ):
        export_data = _export_graph_with_trigger(export_service, acme, is_enabled=False)
        for trigger in export_data[EntityType.WEBHOOK_TRIGGER]:
            del trigger["is_enabled"]

        imported = _import_graph(export_data, beta)

        assert imported.is_enabled is True
