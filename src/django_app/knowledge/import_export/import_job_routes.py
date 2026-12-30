"""The import-job upload route of the knowledge collections.

Registered with `register_import_job_route` from `KnowledgeConfig.ready()`. The path is
routed by asgi.py, not a URLconf, and nginx's template repeats it.
"""

from import_export.enums import EntityType
from import_export.views.transfer_import_upload_view import register_import_job_route

from knowledge.import_export.transfer_job_serializers import CollectionImportJobQuerySerializer

COLLECTION_IMPORT_JOBS_PATH = "/api/source-collections/import-jobs/"


def register_knowledge_import_job_routes() -> None:
    """Register the import-job upload route of the collections.

    A collection archive has no synchronous `import/` endpoint: it is imported only as a job.
    """
    register_import_job_route(
        COLLECTION_IMPORT_JOBS_PATH,
        CollectionImportJobQuerySerializer,
        EntityType.SOURCE_COLLECTION,
        has_sync_import=False,
    )
