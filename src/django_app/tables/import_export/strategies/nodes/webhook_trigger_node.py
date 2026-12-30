from import_export.enums import EntityType
from import_export.id_mapper import IDMapper
from import_export.strategies.base import EntityImportExportStrategy
from proxies.import_export.python_code_venv import python_code_venv_ids
from rbac.authorship import resolve_author

from tables.import_export.serializers.webhook_trigger_node import (
    WebhookTriggerNodeImportSerializer,
)
from tables.import_export.utils import create_imported_python_code
from tables.models import WebhookTrigger, WebhookTriggerNode
from tables.services.secrets.declaration_binder import SecretBindingOwner


class WebhookTriggerNodeStrategy(EntityImportExportStrategy):
    entity_type = EntityType.WEBHOOK_TRIGGER_NODE
    serializer_class = WebhookTriggerNodeImportSerializer

    def get_instance(self, entity_id: int) -> WebhookTriggerNode | None:
        return WebhookTriggerNode.objects.filter(id=entity_id).first()

    def get_preview_data(self, instance: WebhookTriggerNode) -> dict:
        return {"id": instance.id, "graph": instance.graph_id}

    def extract_dependencies_from_instance(self, instance: WebhookTriggerNode) -> dict:
        return self._dependencies(instance, org_id=None)

    def extract_org_scoped_dependencies(self, instance: WebhookTriggerNode, org_id: int) -> dict:
        return self._dependencies(instance, org_id=org_id)

    @staticmethod
    def _dependencies(instance: WebhookTriggerNode, *, org_id: int | None) -> dict:
        deps = {
            EntityType.GRAPH: [instance.graph_id],
            EntityType.VENV: python_code_venv_ids(instance.python_code, org_id=org_id),
        }
        if instance.webhook_trigger_id:
            deps[EntityType.WEBHOOK_TRIGGER] = [instance.webhook_trigger_id]
        return deps

    def export_entity(self, instance: WebhookTriggerNode) -> dict:
        return self.serializer_class(instance).data

    def create_entity(self, data: dict, id_mapper: IDMapper, **kwargs) -> WebhookTriggerNode:
        graph_id = id_mapper.get_or_none(EntityType.GRAPH, data.pop("graph", None))
        python_code_data = data.pop("python_code", None)
        old_trigger_id = data.pop("webhook_trigger", None)
        new_trigger_id = id_mapper.get_or_none(EntityType.WEBHOOK_TRIGGER, old_trigger_id)
        webhook_trigger = WebhookTrigger.objects.filter(id=new_trigger_id).first()

        python_code = create_imported_python_code(
            python_code_data,
            id_mapper,
            owner=SecretBindingOwner(
                entity_type=self.entity_type.value,
                name=data.get("node_name"),
                field="python_code",
            ),
        )

        serializer = self.serializer_class(
            data={
                **data,
                "graph": graph_id,
                "python_code_id": python_code.id,
                "webhook_trigger_id": getattr(webhook_trigger, "id", None),
            }
        )
        serializer.is_valid(raise_exception=True)
        return serializer.save(
            created_by=resolve_author(kwargs.get("user")),
            node_number=kwargs.get("node_number"),
        )
