from rest_framework import serializers
from tables.import_export.serializers.python_code import PythonCodeImportSerializer
from tables.models import PythonCode
from tables.serializers.utils.description_sanitizer import validate_tool_description
from tables.serializers.utils.soft_delete_fields import ExcludeSoftDeleteFieldsMixin

from tools.models import PythonCodeTool, PythonCodeToolConfig


class PythonCodeToolConfigImportSerializer(
    ExcludeSoftDeleteFieldsMixin, serializers.ModelSerializer
):
    tool_id = serializers.PrimaryKeyRelatedField(
        queryset=PythonCodeTool.objects.all(),
        source="tool",
        write_only=True,
    )

    class Meta:
        model = PythonCodeToolConfig
        exclude = ["id", "tool", "created_by"]
        # The source org means nothing to the importer, which stamps its own.
        # Write-only rather than excluded so the (org, tool, name)
        # unique-together validator still runs on import.
        extra_kwargs = {"org": {"write_only": True}}


class PythonCodeToolImportSerializer(ExcludeSoftDeleteFieldsMixin, serializers.ModelSerializer):
    python_code = PythonCodeImportSerializer(required=False, read_only=True)
    python_code_id = serializers.PrimaryKeyRelatedField(
        queryset=PythonCode.objects.all(),
        source="python_code",
        write_only=True,
    )
    python_code_tool_config = serializers.SerializerMethodField()

    class Meta:
        model = PythonCodeTool
        exclude = [
            "labels",
            # Filled by upload_tools from a built-in tool's own requirements.txt, never
            # by a file: an imported tool is a custom one.
            "libraries",
            "created_by",
            "created_at",
            "updated_at",
        ]

    def validate_description(self, value: str) -> str:
        """See validate_tool_description: this text reaches the LLM tool schema verbatim."""
        return validate_tool_description(value)

    def get_python_code_tool_config(self, instance: PythonCodeTool) -> list[dict]:
        """Serialize only the exporting organization's configs of this tool.

        A built-in tool is one row shared by every organization, and each
        organization stores its own configs (which hold credentials) against it,
        so the reverse relation spans tenants. The org comes from the
        ``org_id`` serializer context; without it no config is emitted.
        """
        org_id = self.context.get("org_id")
        if org_id is None:
            return []
        configs = PythonCodeToolConfig.objects.filter(tool=instance, org_id=org_id).order_by("id")
        return PythonCodeToolConfigImportSerializer(configs, many=True).data
