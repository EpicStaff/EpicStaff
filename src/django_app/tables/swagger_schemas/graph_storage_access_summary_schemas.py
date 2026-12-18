from drf_spectacular.utils import OpenApiExample, OpenApiResponse, inline_serializer
from rest_framework import serializers as drf_serializers

from tables.services.machine_file_access.flow_files import FLOW_FILE_ACTIONS

_ACTIONS_HELP = f"Any of: {', '.join(FLOW_FILE_ACTIONS)}."


def _actions(help_text: str) -> drf_serializers.ListField:
    return drf_serializers.ListField(
        child=drf_serializers.CharField(), help_text=f"{help_text} {_ACTIONS_HELP}"
    )


def _node_reference_fields() -> dict:
    return {
        "node_type": drf_serializers.CharField(
            help_text=(
                "The node's type as the flow's save names it: agent_node, task_node, "
                "python_node, webhook_trigger_node, classification_decision_table_node, "
                "file_extractor_node or audio_transcription_node."
            )
        ),
        "id": drf_serializers.IntegerField(),
        "node_name": drf_serializers.CharField(),
    }


def _reference_names(name: str, help_text: str, *, allow_null: bool):
    return inline_serializer(
        name=name,
        fields={
            "storage_file": drf_serializers.CharField(allow_null=allow_null, help_text=help_text)
        },
    )


GRAPH_STORAGE_ACCESS_SUMMARY_SWAGGER = {
    "summary": "What the flow editor cannot know itself about the flow's file access",
    "description": (
        "For the caller, about the saved flow:\n\n"
        "- `storage_file_permissions`: each row of the flow's Flow files, with `actions` "
        "(what the flow gives), `entity_actions_allowed` (the actions the caller may "
        "tick, untick or pick on the row: List and View need View on it, Edit needs Edit, "
        "and Edit and Create on a folder, Delete needs Delete; on a folder, on the folder "
        "and everything inside it) and `used_by` (the code, File Extractor and Audio "
        "nodes that picked the row, and the agent and task nodes whose `surface_file_requests` "
        "name a path covering it or inside it). `reference_names.storage_file` is the path, "
        "a folder's ending with `/`. A row whose file the caller does not have access to "
        "has a null `storage_file`, its name alone in `reference_names`, an empty "
        "`entity_actions_allowed`, and in `used_by` only the nodes that picked it.\n"
        "- `nodes`: each node with file access the caller is told of: a code, File "
        "Extractor or Audio node that picked a row; an agent or task node whose surfaces "
        "ask for a file the caller may view; and every node locked for the caller. "
        "`is_file_access_locked` is true when the caller lacks an action of the file "
        "access the node has: then a save may change only its position and connections, "
        "or delete it. `surface_file_requests` (agent and task nodes; empty for the "
        "others) holds, per file or folder the node's surfaces ask for, "
        "`requested_actions` (denies applied) and `given_actions`: each requested action "
        "the node gets in this flow on the requested path or on something inside it, empty "
        "when the flow gives none of it. What the node gets is judged as its run judges "
        "it, all its surfaces combined and capped by the flow's rows, but only the rows "
        "the caller may view count. Only files the caller may view, and only surfaces the "
        "caller may see: none without Surfaces View, nor one whose owner agent the caller "
        "cannot view.\n\n"
        "Nothing in the answer tells how many items the caller does not have access to. "
        "Needs View on the flow; a flow the caller cannot view answers like a missing one."
    ),
    "responses": {
        200: OpenApiResponse(
            response=inline_serializer(
                name="FlowStorageAccessSummary",
                fields={
                    "storage_file_permissions": inline_serializer(
                        name="FlowStorageAccessSummaryRow",
                        many=True,
                        fields={
                            "storage_file": drf_serializers.IntegerField(
                                allow_null=True,
                                help_text="Null for a file the caller does not have access to.",
                            ),
                            "reference_names": _reference_names(
                                "FlowStorageAccessSummaryRowReferenceNames",
                                "The path; the name for a file the caller does not have access to.",
                                allow_null=True,
                            ),
                            "actions": _actions("What the flow gives on the row."),
                            "entity_actions_allowed": _actions(
                                "What the caller may tick, untick or pick on the row."
                            ),
                            "used_by": inline_serializer(
                                name="FlowStorageAccessSummaryNodeReference",
                                many=True,
                                fields=_node_reference_fields(),
                            ),
                        },
                    ),
                    "nodes": inline_serializer(
                        name="FlowStorageAccessSummaryNode",
                        many=True,
                        fields={
                            **_node_reference_fields(),
                            "is_file_access_locked": drf_serializers.BooleanField(),
                            "surface_file_requests": inline_serializer(
                                name="FlowStorageAccessSummarySurfaceFileRequest",
                                many=True,
                                fields={
                                    "storage_file": drf_serializers.IntegerField(),
                                    "reference_names": _reference_names(
                                        "FlowStorageAccessSummaryRequestReferenceNames",
                                        "The path.",
                                        allow_null=False,
                                    ),
                                    "requested_actions": _actions(
                                        "What the node's surfaces ask on the path."
                                    ),
                                    "given_actions": _actions(
                                        "The requested actions the node gets on the path or on something inside it, judged on the rows the caller may view."
                                    ),
                                },
                            ),
                        },
                    ),
                },
            ),
            examples=[
                OpenApiExample(
                    "A code node and an agent",
                    value={
                        "storage_file_permissions": [
                            {
                                "storage_file": 31,
                                "reference_names": {"storage_file": "finance/"},
                                "actions": ["read"],
                                "entity_actions_allowed": ["list", "read"],
                                "used_by": [
                                    {"node_type": "agent_node", "id": 9, "node_name": "Accountant"}
                                ],
                            },
                            {
                                "storage_file": 12,
                                "reference_names": {"storage_file": "reports/"},
                                "actions": ["list", "read", "update"],
                                "entity_actions_allowed": ["list", "read"],
                                "used_by": [
                                    {
                                        "node_type": "python_node",
                                        "id": 7,
                                        "node_name": "Build report",
                                    }
                                ],
                            },
                            {
                                "storage_file": None,
                                "reference_names": {"storage_file": "salaries.csv"},
                                "actions": ["read"],
                                "entity_actions_allowed": [],
                                "used_by": [],
                            },
                        ],
                        "nodes": [
                            {
                                "node_type": "agent_node",
                                "id": 9,
                                "node_name": "Accountant",
                                "is_file_access_locked": False,
                                "surface_file_requests": [
                                    {
                                        "storage_file": 31,
                                        "reference_names": {"storage_file": "finance/"},
                                        "requested_actions": ["read", "update"],
                                        "given_actions": ["read"],
                                    }
                                ],
                            },
                            {
                                "node_type": "python_node",
                                "id": 7,
                                "node_name": "Build report",
                                "is_file_access_locked": True,
                                "surface_file_requests": [],
                            },
                        ],
                    },
                    response_only=True,
                    status_codes=["200"],
                )
            ],
        ),
        404: OpenApiResponse(
            description="No such flow, or one the caller cannot view, in the active organization."
        ),
    },
}
