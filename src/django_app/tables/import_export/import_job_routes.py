"""The import-job upload route of the flows.

Registered with `register_import_job_route` from `TablesConfig.ready()`. The path is
routed by asgi.py, not a URLconf, and nginx's template repeats it.
"""

from import_export.enums import EntityType
from import_export.views.transfer_import_upload_view import register_import_job_route

from tables.serializers.transfer_job_serializers import FlowImportJobQuerySerializer

FLOW_IMPORT_JOBS_PATH = "/api/graphs/import-jobs/"


def register_tables_import_job_routes() -> None:
    """Register the import-job upload route of the flows."""
    register_import_job_route(
        FLOW_IMPORT_JOBS_PATH,
        FlowImportJobQuerySerializer,
        EntityType.GRAPH,
        has_sync_import=True,
    )
