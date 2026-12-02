"""A webhook trigger's allowed senders travel in the export file and come back on import.

A file without them imports as `any`. The import judges them by the API's rules, so an
edited file cannot store what the API refuses.
"""

import copy
import time

import pytest
from rest_framework.exceptions import ValidationError

from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.schemas import ImportSettings
from tables.import_export.services.import_service import ImportService
from tables.models import Graph, PythonCode, WebhookTrigger, WebhookTriggerNode
from tables.models.webhook_models import ProviderType
from tests.helpers import UNRESTRICTED_EXPORT_POLICY
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


def _export_graph_with_trigger(export_service, org, **trigger_fields) -> dict:
    graph = Graph.objects.create(name="allowed-senders-graph", org=org)
    trigger = WebhookTrigger.objects.create(path="orders", org=org, **trigger_fields)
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


def _exported_triggers(export_data: dict) -> list[dict]:
    return export_data[EntityType.WEBHOOK_TRIGGER]


@pytest.mark.django_db
class TestAllowedSendersImportExport:
    @pytest.mark.parametrize(
        ("source_mode", "allowed_source_cidrs"),
        [("list", ["preset:telegram", "203.0.113.0/24"]), ("any", [])],
    )
    def test_the_allowed_senders_survive_a_round_trip(
        self, export_service, acme, beta, source_mode, allowed_source_cidrs
    ):
        export_data = _export_graph_with_trigger(
            export_service,
            acme,
            provider_type=ProviderType.DIRECT,
            source_mode=source_mode,
            allowed_source_cidrs=allowed_source_cidrs,
        )

        imported = _import_graph(export_data, beta)

        assert imported.org_id == beta.id
        assert (imported.source_mode, imported.allowed_source_cidrs) == (
            source_mode,
            allowed_source_cidrs,
        )

    def test_a_file_without_the_allowed_senders_imports_as_any(self, export_service, acme, beta):
        export_data = _export_graph_with_trigger(
            export_service, acme, provider_type=ProviderType.DIRECT
        )
        for trigger in _exported_triggers(export_data):
            del trigger["source_mode"]
            del trigger["allowed_source_cidrs"]

        imported = _import_graph(export_data, beta)

        assert (imported.source_mode, imported.allowed_source_cidrs) == ("any", [])

    @pytest.mark.parametrize(
        ("edit", "field", "message"),
        [
            (
                {"source_mode": "local"},
                "source_mode",
                '"local" is not a valid choice.',
            ),
            (
                {"source_mode": "list", "allowed_source_cidrs": ["0.0.0.0/0"]},
                "allowed_source_cidrs",
                "Range covers every address: '0.0.0.0/0'.",
            ),
            (
                {"source_mode": "list", "allowed_source_cidrs": ["10.0.0.1"] * 201},
                "allowed_source_cidrs",
                "Ensure this field has no more than 200 elements.",
            ),
            (
                {"source_mode": "list", "allowed_source_cidrs": ["not-a-network"]},
                "allowed_source_cidrs",
                "Not an IP address or CIDR range: 'not-a-network'.",
            ),
            (
                {"source_mode": "any", "allowed_source_cidrs": ["10.0.0.0/8"]},
                "allowed_source_cidrs",
                "can only be listed when source_mode is 'list'",
            ),
        ],
        ids=[
            "removed-local-mode",
            "every-address",
            "more-than-two-hundred-sent",
            "invalid-entry",
            "entries-with-any",
        ],
    )
    def test_an_edited_file_the_api_would_refuse_is_refused_and_stores_nothing(
        self, export_service, acme, beta, edit, field, message
    ):
        export_data = _export_graph_with_trigger(
            export_service, acme, provider_type=ProviderType.DIRECT
        )
        for trigger in _exported_triggers(export_data):
            trigger.update(edit)

        with pytest.raises(ValidationError) as refusal:
            _import_graph(export_data, beta)

        assert message in str(refusal.value.detail[field])
        assert not WebhookTrigger.objects.filter(org=beta).exists()
        assert not Graph.objects.filter(org=beta).exists()

    def test_a_huge_list_in_a_file_is_refused_by_its_length_quickly(
        self, export_service, acme, beta
    ):
        export_data = _export_graph_with_trigger(
            export_service, acme, provider_type=ProviderType.DIRECT
        )
        for trigger in _exported_triggers(export_data):
            trigger["source_mode"] = "list"
            trigger["allowed_source_cidrs"] = [
                f"10.{index // 65536}.{index // 256 % 256}.{index % 256}"
                for index in range(40_000)
            ]

        started = time.perf_counter()
        with pytest.raises(ValidationError) as refusal:
            _import_graph(export_data, beta)
        elapsed = time.perf_counter() - started

        assert "Ensure this field has no more than 200 elements." in str(
            refusal.value.detail["allowed_source_cidrs"]
        )
        assert elapsed < 3.0
        assert not WebhookTrigger.objects.filter(org=beta).exists()
