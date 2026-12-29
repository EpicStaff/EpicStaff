from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, extend_schema_view
from import_export.models import TransferJob
from import_export.serializers import InspectImportRequestSerializer
from import_export.services.import_export_service import ViewSetImportExportService
from import_export.views.mixins import ExportJobActionMixin, InspectActionMixin
from rbac.access.gates import HasOrgPermission
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.mixins import OrgScopedResolverMixin
from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated
from tables.swagger_schemas.tools_schemas import TOOLS_IMPORT_POST

from tools.import_export.constants import TOOLS_MAIN_ENTITY
from tools.import_export.transfer_job_serializers import ToolsExportJobCreateSerializer
from tools.views.mixins import ToolImportActionMixin


@extend_schema_view(
    export_jobs=extend_schema(request=ToolsExportJobCreateSerializer),
    import_entity=extend_schema(**TOOLS_IMPORT_POST),
    inspect_import=extend_schema(
        description="List what to review in a tools export before importing it.",
        request={"multipart/form-data": InspectImportRequestSerializer},
        responses=OpenApiTypes.OBJECT,
    ),
)
class ToolTransferViewSet(
    OrgScopedResolverMixin,
    ExportJobActionMixin,
    InspectActionMixin,
    ToolImportActionMixin,
    viewsets.GenericViewSet,
):
    """Export of a selection of tools of any type, and import of any tools export file.

    Holds no rows of its own: the export definition scopes each tool type to the
    active organization.
    """

    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.TOOLS
    rbac_action_map = {
        "export_jobs": Permission.EXPORT,
        "import_entity": Permission.CREATE,
        "inspect_import": Permission.CREATE,
    }
    export_job_main_entity = TransferJob.MainEntity.TOOLS
    export_job_request_serializer_class = ToolsExportJobCreateSerializer
    import_export_service = ViewSetImportExportService(TOOLS_MAIN_ENTITY)
