from rest_framework import serializers
from tables.import_export.serializers.python_code import PythonCodeImportSerializer
from tables.models import PythonCode
from tables.serializers.utils.description_sanitizer import validate_tool_description
from tables.serializers.utils.soft_delete_fields import ExcludeSoftDeleteFieldsMixin

from tools.models import PythonCodeTool


class PythonCodeToolImportSerializer(ExcludeSoftDeleteFieldsMixin, serializers.ModelSerializer):
    python_code = PythonCodeImportSerializer(required=False, read_only=True)
    python_code_id = serializers.PrimaryKeyRelatedField(
        queryset=PythonCode.objects.all(),
        source="python_code",
        write_only=True,
    )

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
