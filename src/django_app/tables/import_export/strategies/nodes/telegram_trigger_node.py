from import_export.enums import EntityType
from import_export.id_mapper import IDMapper
from import_export.utils import exported_nodes
from rbac.authorship import resolve_author

from tables.import_export.linked_secrets import LinkedSecretsStrategy
from tables.import_export.serializers.telegram_trigger_node import (
    TelegramTriggerNodeFieldImportSerializer,
    TelegramTriggerNodeImportSerializer,
)
from tables.models import TelegramTriggerNode, WebhookTrigger
from tables.services.telegram_bot_key_linking import link_imported_bot_key


class TelegramTriggerNodeStrategy(LinkedSecretsStrategy):
    entity_type = EntityType.TELEGRAM_TRIGGER_NODE
    linked_secret_fields = ("telegram_bot_api_key_secret",)
    owner_name_field = "node_name"
    serializer_class = TelegramTriggerNodeImportSerializer

    def get_instance(self, entity_id: int) -> TelegramTriggerNode | None:
        return TelegramTriggerNode.objects.filter(id=entity_id).first()

    def get_preview_data(self, instance: TelegramTriggerNode) -> dict:
        return {"id": instance.id, "graph": instance.graph_id}

    def extract_dependencies_from_instance(self, instance: TelegramTriggerNode) -> dict:
        deps = {EntityType.GRAPH: [instance.graph_id]}
        if instance.webhook_trigger_id:
            deps[EntityType.WEBHOOK_TRIGGER] = [instance.webhook_trigger_id]
        return deps

    def export_entity(self, instance: TelegramTriggerNode) -> dict:
        return {**self.serializer_class(instance).data, **self.exported_secret_names(instance)}

    def file_entries(self, export_data: dict) -> list[dict]:
        return [
            node for node_type, node in exported_nodes(export_data) if node_type == self.entity_type
        ]

    def create_entity(self, data: dict, id_mapper: IDMapper, **kwargs) -> TelegramTriggerNode:
        graph_id = id_mapper.get_or_none(EntityType.GRAPH, data.pop("graph", None))
        fields_data = data.pop("fields", [])
        old_trigger_id = data.pop("webhook_trigger", None)
        new_trigger_id = id_mapper.get_or_none(EntityType.WEBHOOK_TRIGGER, old_trigger_id)
        webhook_trigger = WebhookTrigger.objects.filter(id=new_trigger_id).first()
        bot_key = self.linked_secrets(data, id_mapper)["telegram_bot_api_key_secret"]

        serializer = self.serializer_class(
            data={
                **data,
                "graph": graph_id,
                "webhook_trigger_id": getattr(webhook_trigger, "id", None),
            }
        )
        serializer.is_valid(raise_exception=True)
        node = serializer.save(
            created_by=resolve_author(kwargs.get("user")),
            node_number=kwargs.get("node_number"),
        )

        fields_serializer = TelegramTriggerNodeFieldImportSerializer(data=fields_data, many=True)
        fields_serializer.is_valid(raise_exception=True)
        fields_serializer.save(telegram_trigger_node=node)

        # Linked in a save of its own: created with the key, the node would register its bot
        # with Telegram inside the import's transaction.
        if bot_key is not None:
            link_imported_bot_key(node, bot_key.pk)

        return node
