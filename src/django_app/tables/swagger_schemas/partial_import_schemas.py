from drf_spectacular.utils import OpenApiResponse

from tables.swagger_schemas.common_schemas import FLOW_WITH_TRIGGER_NODES_403_RESPONSE

PARTIAL_IMPORT_SWAGGER = {
    "description": (
        "Read nodes from the `.zip` a `partial-export-jobs` (or classification decision "
        "table JSON) export produced, or from the `.json` of an older partial export."
    ),
    "request": {
        "multipart/form-data": {
            "type": "object",
            "properties": {
                "file": {"type": "string", "format": "binary"},
            },
            "required": ["file"],
        }
    },
    "responses": {
        200: OpenApiResponse(
            description=(
                "`content`: the file's nodes and edges in the `GET /graphs/{id}/` shape, NOT written "
                "to the flow (the client adds them and the flow save persists them). "
                "`summary`: dependencies keyed by entity type. "
                "`skipped`: the file's entries left out, each `{entity_type, entity_id, name, "
                "reason}`; `reason` is `unsupported` (a CrewAI-era entity or node), "
                "`disabled` (its feature is switched off) or `provider_unavailable` (a model "
                "whose provider this server does not have, or a config on such a model; the "
                "entry also has `provider_name`)."
            )
        ),
        400: OpenApiResponse(
            description="Unreadable file, or `use_import_job`: a `.zip` carrying knowledge "
            "collections."
        ),
        403: FLOW_WITH_TRIGGER_NODES_403_RESPONSE,
    },
}
