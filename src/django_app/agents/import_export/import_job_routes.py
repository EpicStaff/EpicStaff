"""The import-job upload route of the agent definitions.

Registered with `register_import_job_route` from `AgentsConfig.ready()`. The path is
routed by asgi.py, not a URLconf, and nginx's template repeats it.
"""

from import_export.enums import EntityType
from import_export.views.transfer_import_upload_view import register_import_job_route

from agents.import_export.transfer_job_serializers import AgentDefinitionImportJobQuerySerializer

AGENT_DEFINITION_IMPORT_JOBS_PATH = "/api/agent-definitions/import-jobs/"


def register_agents_import_job_routes() -> None:
    """Register the import-job upload route of the agent definitions."""
    register_import_job_route(
        AGENT_DEFINITION_IMPORT_JOBS_PATH,
        AgentDefinitionImportJobQuerySerializer,
        EntityType.AGENT_DEFINITION,
        has_sync_import=True,
    )
