from rest_framework import serializers

from tables.import_export.serializers.python_tools import PythonCodeImportSerializer
from tables.models import Graph, PythonCode, PythonNode
from tables.serializers.utils.soft_delete_fields import ExcludeSoftDeleteFieldsMixin


class PythonNodeImportSerializer(ExcludeSoftDeleteFieldsMixin, serializers.ModelSerializer):
    node_type = serializers.CharField(required=False)
    graph = serializers.PrimaryKeyRelatedField(queryset=Graph.objects.all(), write_only=True)
    python_code = PythonCodeImportSerializer(read_only=True)
    python_code_id = serializers.PrimaryKeyRelatedField(
        queryset=PythonCode.objects.all(),
        source="python_code",
        write_only=True,
    )

    class Meta:
        model = PythonNode
        # File access lists are never exported or imported: an imported node reaches no files.
        exclude = [
            "created_at",
            "updated_at",
            "created_by",
            "storage_access_list",
            "graph_storage_file_permissions",
        ]
