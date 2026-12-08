"""The import boundary applies the same `test_payload` rule as the node API.

`test_payload` is written straight into a `jsonb` column, so a crafted export
file must not be able to skip the checks `validate_trigger_payload` enforces on
the trigger node endpoints. Each kind of refusal is pinned at the node API; here
only that every trigger node's import path applies it.
"""

import copy

import pytest
from django.urls import reverse
from rest_framework import status

from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.services.export_service import ExportService
from tables.models import Graph, PythonCode, TelegramTriggerNode, WebhookTriggerNode
from tests.error_envelope import error_text
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file

VALID_TEST_PAYLOAD = {"order_id": 42, "text": "привіт 🙂", "items": [{"sku": "A-1"}]}
TRIGGER_NODE_TYPES = [EntityType.WEBHOOK_TRIGGER_NODE, EntityType.TELEGRAM_TRIGGER_NODE]


@pytest.fixture
def source_graph(default_org, mock_telegram_service):
    graph = Graph.objects.create(name="test-payload-import-flow", org=default_org)
    WebhookTriggerNode.objects.create(
        graph=graph,
        node_name="Incoming order",
        python_code=PythonCode.objects.create(code="def main(trigger_payload, **kwargs): ..."),
        test_payload=VALID_TEST_PAYLOAD,
    )
    TelegramTriggerNode.objects.create(
        graph=graph, node_name="Bot message", test_payload=VALID_TEST_PAYLOAD
    )
    return graph


@pytest.fixture
def export_data(source_graph):
    return (
        ExportService(entity_registry)
        .export_entities(EntityType.GRAPH, [source_graph.id], policy=UNRESTRICTED_EXPORT_POLICY)
        .data
    )


def _exported_nodes(export_data, node_type):
    return [
        node for node in export_data[EntityType.GRAPH][0]["nodes"] if node["node_type"] == node_type
    ]


def _imported_graph(import_service, export_data):
    id_mapper, _ = import_service.import_data(copy.deepcopy(export_data), EntityType.GRAPH)
    return Graph.objects.get(pk=id_mapper.get_created_ids(EntityType.GRAPH)[0])


@pytest.mark.django_db
class TestTriggerNodeTestPayloadGraphImport:
    def test_valid_payload_round_trips(self, import_service, export_data):
        imported_graph = _imported_graph(import_service, export_data)

        assert imported_graph.webhook_trigger_node_list.get().test_payload == VALID_TEST_PAYLOAD
        assert imported_graph.telegram_trigger_node_list.get().test_payload == VALID_TEST_PAYLOAD

    def test_export_without_the_field_imports_as_empty_object(self, import_service, export_data):
        legacy_export = copy.deepcopy(export_data)
        for node_type in TRIGGER_NODE_TYPES:
            for node in _exported_nodes(legacy_export, node_type):
                del node["test_payload"]

        imported_graph = _imported_graph(import_service, legacy_export)

        assert imported_graph.webhook_trigger_node_list.get().test_payload == {}
        assert imported_graph.telegram_trigger_node_list.get().test_payload == {}


@pytest.mark.django_db
class TestTriggerNodeTestPayloadImportEndpoint:
    @pytest.mark.parametrize(
        ("node_type", "test_payload"),
        [
            pytest.param(EntityType.WEBHOOK_TRIGGER_NODE, {"text": "a\x00b"}, id="webhook-nul"),
            pytest.param(EntityType.TELEGRAM_TRIGGER_NODE, [1, 2], id="telegram-non-object"),
        ],
    )
    def test_invalid_payload_is_a_400_and_writes_nothing(
        self, auth_client, export_data, node_type, test_payload
    ):
        tampered = copy.deepcopy(export_data)
        for node in _exported_nodes(tampered, node_type):
            node["test_payload"] = test_payload
        graph_count_before = Graph.objects.count()

        response = auth_client.post(
            reverse("graphs-import-entity"),
            {"file": data_to_json_file(data=tampered, filename="tampered.json")},
            format="multipart",
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
        assert error_text(response.data).startswith("test_payload")
        assert Graph.objects.count() == graph_count_before
