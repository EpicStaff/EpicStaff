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
        "(what the flow gives), `entity_actions_allowed` (the permissions the caller may "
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
        "`is_file_access_locked` is true when the caller lacks a permission of the file "
        "access the node has: then a save may change only its position and connections, "
        "or delete it. `surface_file_requests` (agent and task nodes; empty for the "
        "others) holds, per file or folder the node's surfaces ask for, and per file or "
        "folder inside a requested folder where the node gets less than the surfaces ask "
        "because a row there closes what the folder around it gives, "
        "`requested_actions` (what the surfaces allow there, each surface resolved by its "
        "nearest row, then merged), `given_actions` (each requested permission the node gets "
        "in this flow: on a requested path or on something inside it; on a path inside a "
        "requested folder, on that path alone; empty when the flow gives none of it) and "
        "`affected_by_hidden`. What the node gets is judged as "
        "its run's credential gives it: all its surfaces and every row of the flow. "
        "`affected_by_hidden` is true when rows or surfaces the caller cannot see change "
        "what is given where `given_actions` are read: on a requested path or inside it; "
        "on a path inside a requested folder, on that path alone. Only files the caller may view, and "
        "only surfaces the caller may see: none without Surfaces View, nor one whose "
        "owner agent the caller cannot view.\n"
        "- `access_notes`: per node, what storage cannot give as the rows resolve, on "
        "paths the caller may view: `closed_inside_open` (a permission allowed inside a "
        "folder closed for it inside a folder open for it stays closed) and "
        "`names_visible_in_listing` (List closed on a folder inside a listed folder: a "
        "full listing of the outer folder still shows the names inside). "
        "`agent_definition_id` is the node's agent, null for a code node or an agent the "
        "caller cannot view.\n\n"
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
                                        "The requested permissions the node gets on the path or on something inside it; "
                                        "on a path inside a requested folder, on that path alone."
                                    ),
                                    "affected_by_hidden": drf_serializers.BooleanField(
                                        help_text="Rows or surfaces the caller cannot see change what is given where `given_actions` are read."
                                    ),
                                },
                            ),
                        },
                    ),
                    "access_notes": inline_serializer(
                        name="FlowStorageAccessSummaryAccessNote",
                        many=True,
                        fields={
                            **_node_reference_fields(),
                            "storage_file": drf_serializers.IntegerField(),
                            "reference_names": _reference_names(
                                "FlowStorageAccessSummaryNoteReferenceNames",
                                "The path.",
                                allow_null=False,
                            ),
                            "action": drf_serializers.CharField(
                                help_text=f"The permission storage cannot give as resolved. {_ACTIONS_HELP}"
                            ),
                            "kind": drf_serializers.ChoiceField(
                                choices=["closed_inside_open", "names_visible_in_listing"]
                            ),
                            "agent_definition_id": drf_serializers.IntegerField(
                                allow_null=True,
                                help_text="The node's agent; null for a code node or an agent the caller cannot view.",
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
                                        "affected_by_hidden": False,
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
                        "access_notes": [
                            {
                                "node_type": "agent_node",
                                "id": 9,
                                "node_name": "Accountant",
                                "storage_file": 40,
                                "reference_names": {"storage_file": "finance/private/"},
                                "action": "list",
                                "kind": "names_visible_in_listing",
                                "agent_definition_id": 3,
                            }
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


def _changes(name: str, help_text: str):
    return inline_serializer(
        name=name,
        many=True,
        fields={
            "storage_file": drf_serializers.IntegerField(),
            "reference_names": _reference_names(
                f"{name}ReferenceNames", "The path.", allow_null=False
            ),
            "actions": _actions(help_text),
        },
    )


GRAPH_STORAGE_ACCESS_PREVIEW_SWAGGER = {
    "summary": "What storing an unsaved Flow files list would change for each node",
    "description": (
        "Reads `storage_file_permissions`, the flow's whole Flow files list in the shape the "
        "flow's save takes it (`[{storage_file, actions}]`), and writes nothing. The list "
        "is validated as the save validates it; rows of files the caller does not have "
        "access to stay as stored.\n\n"
        "- `nodes`: each node whose file access the list would change as the caller may be "
        "told of it, with `gained` and `lost`: per file or folder, the permissions the node "
        "would newly get or no longer get, as its run's credential gives them (all its "
        "surfaces, every row and pick; a pick of a dropped row goes with it). Only files "
        "the caller may view, and only changes the surfaces the caller may see and the "
        "rows they may view make too. A node with no such change is left out.\n"
        "- `has_hidden_changes`: true when, for some node, the true change (on everything) "
        "and the change as the caller sees it (the surfaces they may see and the rows they "
        "may view) allow different permissions on a file or folder the caller may view, each "
        "read with what folders above it give; or when the true change allows a permission on "
        "a file or folder the caller does not have access to. A hidden row that only "
        "repeats a change told on a folder above it sets nothing. Nothing tells which or "
        "how many.\n\n"
        "Needs Edit on the flow, as its save does; a flow the caller cannot view answers "
        "like a missing one."
    ),
    "request": inline_serializer(
        name="FlowStorageAccessPreviewRequest",
        fields={
            "storage_file_permissions": inline_serializer(
                name="FlowStorageAccessPreviewRow",
                many=True,
                fields={
                    "storage_file": drf_serializers.IntegerField(),
                    "actions": _actions("What the row would give."),
                },
            )
        },
    ),
    "responses": {
        200: OpenApiResponse(
            response=inline_serializer(
                name="FlowStorageAccessPreview",
                fields={
                    "nodes": inline_serializer(
                        name="FlowStorageAccessPreviewNode",
                        many=True,
                        fields={
                            **_node_reference_fields(),
                            "gained": _changes(
                                "FlowStorageAccessPreviewGained", "What the node would newly get."
                            ),
                            "lost": _changes(
                                "FlowStorageAccessPreviewLost", "What the node would no longer get."
                            ),
                        },
                    ),
                    "has_hidden_changes": drf_serializers.BooleanField(),
                },
            ),
            examples=[
                OpenApiExample(
                    "Removing a row that closed a file",
                    value={
                        "nodes": [
                            {
                                "node_type": "agent_node",
                                "id": 9,
                                "node_name": "Accountant",
                                "gained": [
                                    {
                                        "storage_file": 12,
                                        "reference_names": {"storage_file": "finance/salaries.csv"},
                                        "actions": ["read"],
                                    }
                                ],
                                "lost": [],
                            }
                        ],
                        "has_hidden_changes": False,
                    },
                    response_only=True,
                    status_codes=["200"],
                )
            ],
        ),
        400: OpenApiResponse(
            description=(
                "A problem the flow's save would refuse, by the row's position; a file the "
                "caller does not have access to reads as one that does not exist."
            )
        ),
        403: OpenApiResponse(description="The caller can view the flow and lacks Edit on it."),
        404: OpenApiResponse(
            description="No such flow, or one the caller cannot view, in the active organization."
        ),
    },
}
