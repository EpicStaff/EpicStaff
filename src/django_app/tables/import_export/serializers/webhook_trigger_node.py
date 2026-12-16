from rest_framework import serializers

from tables.import_export.serializers.python_tools import PythonCodeImportSerializer
from tables.models import Graph, PythonCode, WebhookTrigger, WebhookTriggerNode
from tables.serializers.utils.soft_delete_fields import ExcludeSoftDeleteFieldsMixin
from tables.validators.trigger_payload_validator import validate_trigger_payload


class WebhookTriggerNodeImportSerializer(ExcludeSoftDeleteFieldsMixin, serializers.ModelSerializer):
    node_type = serializers.CharField(required=False)
    graph = serializers.PrimaryKeyRelatedField(queryset=Graph.objects.all(), write_only=True)
    python_code = PythonCodeImportSerializer(required=False)
    python_code_id = serializers.PrimaryKeyRelatedField(
        queryset=PythonCode.objects.all(),
        source="python_code",
        write_only=True,
    )
    webhook_trigger_id = serializers.PrimaryKeyRelatedField(
        queryset=WebhookTrigger.objects.all(),
        source="webhook_trigger",
        write_only=True,
        allow_null=True,
        required=False,
    )

    class Meta:
        model = WebhookTriggerNode
        # File access lists are never exported or imported: an imported node reaches no files.
        exclude = [
            "created_at",
            "updated_at",
            "created_by",
            "storage_access_list",
            "graph_storage_file_permissions",
        ]
        extra_kwargs = {"test_payload": {"validators": [validate_trigger_payload]}}
