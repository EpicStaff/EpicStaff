"""Importing a webhook trigger whose path is already used.

A path is unique among an organization's live triggers, and the URL carries the
trigger's own public id. A path another organization holds is kept: the import never
touches that organization's trigger. A path the importing organization holds
reuses its trigger, or, when the trigger itself is imported, gets a free `path-N`.
An imported trigger is a new trigger: it gets a new public id and never answers on
the old one-segment URL.
"""

import copy

import pytest

from tables.import_export.enums import EntityType
from tables.import_export.id_mapper import IDMapper
from tables.import_export.registry import entity_registry
from tables.import_export.schemas import ImportSettings
from tables.import_export.services.import_service import ImportService
from tables.import_export.services.partial_export_service import (
    GraphPartialExportService,
    NodeRef,
)
from tables.import_export.services.partial_import_service import PartialImportService
from tables.models import Graph, PythonCode, WebhookTrigger, WebhookTriggerNode
from tables.services.webhook_trigger_service import (
    WEBHOOK_TRIGGER_PATH_MAX_LENGTH,
    find_available_path,
)
from tests.helpers import UNRESTRICTED_EXPORT_POLICY
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


def _build_source_graph(org, path, **trigger_fields):
    graph = Graph.objects.create(name="src-webhook-graph", org=org)
    trigger = WebhookTrigger.objects.create(path=path, org=org, **trigger_fields)
    code = PythonCode.objects.create(code="def main(): ...", entrypoint="main")
    node = WebhookTriggerNode.objects.create(
        graph=graph, node_name="wt", webhook_trigger=trigger, python_code=code
    )
    return graph, node


def _export_graph(export_service, graph):
    return export_service.export_entities(
        EntityType.GRAPH, [graph.id], policy=UNRESTRICTED_EXPORT_POLICY
    ).data


def _import_graph(export_data, org):
    # The import consumes its payload in place, so each import gets its own copy.
    id_mapper, _ = ImportService(entity_registry).import_data(
        copy.deepcopy(export_data),
        EntityType.GRAPH,
        settings=ImportSettings(),
        org_id=org.id,
    )
    graph_id = id_mapper.get_created_ids(EntityType.GRAPH)[0]
    return WebhookTriggerNode.objects.select_related("webhook_trigger").get(graph_id=graph_id)


@pytest.mark.django_db
class TestWebhookTriggerImportPathCollision:
    def test_a_path_another_org_holds_is_kept(self, acme, beta, export_service):
        source_graph, source_node = _build_source_graph(
            acme, path="collision-path", legacy_path_route=True
        )

        imported_node = _import_graph(_export_graph(export_service, source_graph), beta)

        imported_trigger = imported_node.webhook_trigger
        assert imported_trigger.org_id == beta.id
        assert imported_trigger.path == "collision-path"
        assert imported_trigger.id != source_node.webhook_trigger_id
        assert imported_trigger.legacy_path_route is False
        # The owner's trigger is untouched.
        owner_trigger = WebhookTrigger.objects.get(pk=source_node.webhook_trigger_id)
        assert imported_trigger.public_id != owner_trigger.public_id
        assert (owner_trigger.org_id, owner_trigger.path, owner_trigger.legacy_path_route) == (
            acme.id,
            "collision-path",
            True,
        )

    def test_a_flow_imported_into_its_own_org_reuses_the_trigger(self, acme, export_service):
        source_graph, source_node = _build_source_graph(acme, path="own-path")
        triggers_before = WebhookTrigger.objects.count()

        imported_node = _import_graph(_export_graph(export_service, source_graph), acme)

        assert imported_node.webhook_trigger_id == source_node.webhook_trigger_id
        assert WebhookTrigger.objects.count() == triggers_before

    def test_reimporting_into_another_org_reuses_the_trigger_the_first_import_made(
        self, acme, beta, export_service
    ):
        source_graph, _ = _build_source_graph(acme, path="popular-path")
        export_data = _export_graph(export_service, source_graph)

        first_trigger = _import_graph(export_data, beta).webhook_trigger
        second_trigger = _import_graph(export_data, beta).webhook_trigger

        assert second_trigger.id == first_trigger.id
        assert WebhookTrigger.objects.filter(org=beta).count() == 1

    def test_a_trigger_imported_on_its_own_into_an_org_holding_its_path_gets_a_free_one(
        self, acme, export_service
    ):
        own_trigger = WebhookTrigger.objects.create(path="taken-in-org", org=acme)
        export_data = export_service.export_entities(
            EntityType.WEBHOOK_TRIGGER, [own_trigger.id], policy=UNRESTRICTED_EXPORT_POLICY
        ).data

        id_mapper, _ = ImportService(entity_registry).import_data(
            copy.deepcopy(export_data),
            EntityType.WEBHOOK_TRIGGER,
            settings=ImportSettings(),
            org_id=acme.id,
        )

        [imported_id] = id_mapper.get_created_ids(EntityType.WEBHOOK_TRIGGER)
        imported_trigger = WebhookTrigger.objects.get(pk=imported_id)
        assert (imported_trigger.org_id, imported_trigger.path) == (acme.id, "taken-in-org-2")
        assert imported_trigger.public_id != own_trigger.public_id
        own_public_id = own_trigger.public_id
        own_trigger.refresh_from_db()
        assert (own_trigger.path, own_trigger.public_id) == ("taken-in-org", own_public_id)

    def test_a_pasted_node_keeps_a_path_another_org_holds(self, acme, beta):
        _, source_node = _build_source_graph(acme, path="pasted-path")
        export_result = GraphPartialExportService(entity_registry).export(
            [NodeRef(entity_type=EntityType.WEBHOOK_TRIGGER_NODE, node_id=source_node.id)],
            org_id=acme.id,
            policy=UNRESTRICTED_EXPORT_POLICY,
        )
        assert not export_result.has_errors, export_result.errors
        target_graph = Graph.objects.create(name="paste-target", org=beta)

        result = PartialImportService(entity_registry).import_data(
            export_data=export_result.data, graph=target_graph, org_id=beta.id
        )

        [pasted_node] = result.content["webhook_trigger_node_list"]
        pasted_trigger = WebhookTrigger.objects.get(pk=pasted_node["webhook_trigger"])
        assert (pasted_trigger.org_id, pasted_trigger.path) == (beta.id, "pasted-path")
        assert WebhookTrigger.objects.get(pk=source_node.webhook_trigger_id).org_id == acme.id

    def test_the_export_carries_neither_the_old_url_flag_nor_the_public_id(
        self, acme, export_service
    ):
        source_graph, _ = _build_source_graph(acme, path="exported-path", legacy_path_route=True)

        export_data = _export_graph(export_service, source_graph)

        [exported_trigger] = export_data[EntityType.WEBHOOK_TRIGGER]
        assert set(exported_trigger) == {
            "id",
            "path",
            "provider_type",
            "source_mode",
            "allowed_source_cidrs",
            "is_enabled",
        }


@pytest.mark.django_db
class TestFindAvailablePath:
    def test_a_path_only_another_org_holds_is_returned_unchanged(self, acme, beta):
        WebhookTrigger.objects.create(path="busy-elsewhere", org=acme)

        assert find_available_path("busy-elsewhere", beta.id) == "busy-elsewhere"

    def test_a_path_the_org_holds_moves_to_the_next_free_number(self, beta):
        WebhookTrigger.objects.create(path="busy", org=beta)
        WebhookTrigger.objects.create(path="busy-2", org=beta)

        assert find_available_path("busy", beta.id) == "busy-3"

    def test_a_binned_trigger_does_not_hold_its_path(self, beta):
        WebhookTrigger.objects.create(path="binned", org=beta).delete()

        assert find_available_path("binned", beta.id) == "binned"

    def test_a_long_path_is_shortened_so_the_number_fits(self, beta):
        long_path = "b" * WEBHOOK_TRIGGER_PATH_MAX_LENGTH
        WebhookTrigger.objects.create(path=long_path, org=beta)

        result = find_available_path(long_path, beta.id)

        assert result == "b" * (WEBHOOK_TRIGGER_PATH_MAX_LENGTH - 2) + "-2"


@pytest.mark.django_db
class TestWebhookTriggerFindExisting:
    def _find_existing(self, path, org_id):
        strategy = entity_registry.get_strategy(EntityType.WEBHOOK_TRIGGER)
        return strategy.find_existing({"path": path}, IDMapper(), org_id=org_id)

    def test_the_orgs_trigger_with_the_path_is_found(self, acme, beta):
        WebhookTrigger.objects.create(path="both", org=acme)
        own = WebhookTrigger.objects.create(path="both", org=beta)

        assert self._find_existing("both", beta.id) == own

    def test_other_orgs_triggers_are_never_returned(self, acme, beta):
        WebhookTrigger.objects.create(path="foreign", org=acme)

        assert self._find_existing("foreign", beta.id) is None

    def test_an_earlier_org_suffixed_rename_is_not_taken_for_the_path(self, beta):
        WebhookTrigger.objects.create(path=f"renamed-org{beta.id}", org=beta)

        assert self._find_existing("renamed", beta.id) is None
