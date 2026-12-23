from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response
from tables.import_export.schemas import ImportSettings
from tables.serializers.serializers import ImportRequestSerializer


class ToolImportActionMixin:
    """Adds an ``import_entity`` action that imports an uploaded export within the request.

    Set `import_export_service`; map `import_entity` in `rbac_action_map`.
    """

    @action(detail=False, methods=["post"], url_path="import")
    def import_entity(self, request):
        file_serializer = ImportRequestSerializer(data=request.data)
        file_serializer.is_valid(raise_exception=True)
        validated_data = file_serializer.validated_data
        summary = self.import_export_service.import_entity(
            validated_data["file"],
            user=request.user,
            settings=ImportSettings(import_labels=validated_data["import_labels"]),
            org_id=self.get_active_org_id(),
        )
        return Response(summary, status=status.HTTP_200_OK)
