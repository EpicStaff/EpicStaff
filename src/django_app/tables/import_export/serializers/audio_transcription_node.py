from rest_framework import serializers

from tables.models import AudioTranscriptionNode, Graph
from tables.serializers.utils.soft_delete_fields import ExcludeSoftDeleteFieldsMixin


class AudioTranscriptionNodeImportSerializer(
    ExcludeSoftDeleteFieldsMixin, serializers.ModelSerializer
):
    node_type = serializers.CharField(required=False)
    graph = serializers.PrimaryKeyRelatedField(queryset=Graph.objects.all(), write_only=True)

    class Meta:
        model = AudioTranscriptionNode
        # File access lists are never exported or imported: an imported node reaches no files.
        exclude = [
            "created_at",
            "updated_at",
            "created_by",
            "storage_access_list",
            "graph_storage_file_permissions",
        ]
