from import_export.serializers import ImportJobQuerySerializer
from rest_framework import serializers


class AgentDefinitionImportJobQuerySerializer(ImportJobQuerySerializer):
    """Query of `POST /api/agent-definitions/import-jobs/`: the setting the `import/` form has."""

    import_labels = serializers.BooleanField(default=True)
