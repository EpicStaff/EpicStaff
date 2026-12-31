from drf_spectacular.utils import OpenApiExample, OpenApiResponse, inline_serializer
from rest_framework import serializers as drf_serializers
from tables.services.machine_file_access.flow_files import FLOW_FILE_ACTIONS
from tables.swagger_schemas.common_schemas import (
    TRIGGER_NODES_REQUIRE_USE_403_RESPONSE,
    UNAUTHORIZED_401_RESPONSE,
)

_id_list_field = drf_serializers.ListField(child=drf_serializers.IntegerField(), required=False)

SAVE_FLOW_SWAGGER = {
    "summary": "Bulk save all flow nodes and edges",
    "description": (
        "Atomically upserts and deletes all nodes/edges for a flow in one request.\n\n"
        "- Entity with `id` → update.\n"
        "- Entity without `id` → create.\n"
        "- IDs in `deleted` → deleted (validated as belonging to this graph).\n\n"
        "FE sends only changed entities. "
        "All entities are validated first. If any fail, the entire request is rejected "
        "and no DB writes happen.\n\n"
        "`save_version` is the flow's version the caller read. If the flow was written since, "
        "the answer is 409 `graph_version_conflict` and nothing is stored. A write of a "
        "single node, edge, note or agent task through its own endpoint raises the version "
        "too, so read it again before saving the flow.\n\n"
        "Requires UPDATE on flows. A non-empty `webhook_trigger_node_list`, "
        "`telegram_trigger_node_list` or `schedule_trigger_node_list` (any create or "
        "update of a trigger node, including a position-only change) also requires USE "
        "on flows; deleting trigger nodes does not.\n\n"
        "`storage_file_permissions` is the flow's whole list of Flow files: the storage "
        "files and folders its nodes may use, each with the permissions the flow has on "
        "it. Left out, the stored list is unchanged; sent, it replaces the stored list. "
        "Ticking or unticking a permission needs that permission on the file, or on the folder "
        "and everything inside it (List and View need View; Edit on a folder needs Edit "
        "and Create); removing a row needs every permission it has ticked. Otherwise the "
        "save is refused with 403 `entity_permission_denied`. A row whose file the "
        "caller cannot view reads with a null `storage_file` and is never changed by the "
        "save: an entry with a null `storage_file` is skipped."
    ),
    "request": inline_serializer(
        name="SaveFlowRequest",
        fields={
            "python_node_list": drf_serializers.ListField(
                child=drf_serializers.DictField(), required=False
            ),
            "file_extractor_node_list": drf_serializers.ListField(
                child=drf_serializers.DictField(), required=False
            ),
            "key_value_node_list": drf_serializers.ListField(
                child=drf_serializers.DictField(), required=False
            ),
            "audio_transcription_node_list": drf_serializers.ListField(
                child=drf_serializers.DictField(), required=False
            ),
            "start_node_list": drf_serializers.ListField(
                child=drf_serializers.DictField(), required=False
            ),
            "end_node_list": drf_serializers.ListField(
                child=drf_serializers.DictField(), required=False
            ),
            "subgraph_node_list": drf_serializers.ListField(
                child=drf_serializers.DictField(), required=False
            ),
            "decision_table_node_list": drf_serializers.ListField(
                child=drf_serializers.DictField(), required=False
            ),
            "graph_note_list": drf_serializers.ListField(
                child=drf_serializers.DictField(), required=False
            ),
            "knowledge_node_list": drf_serializers.ListField(
                child=drf_serializers.DictField(), required=False
            ),
            "webhook_trigger_node_list": drf_serializers.ListField(
                child=drf_serializers.DictField(), required=False
            ),
            "telegram_trigger_node_list": drf_serializers.ListField(
                child=drf_serializers.DictField(), required=False
            ),
            "schedule_trigger_node_list": drf_serializers.ListField(
                child=drf_serializers.DictField(), required=False
            ),
            "human_approval_node_list": drf_serializers.ListField(
                child=drf_serializers.DictField(), required=False
            ),
            "edge_list": drf_serializers.ListField(
                child=drf_serializers.DictField(), required=False
            ),
            "storage_file_permissions": inline_serializer(
                name="SaveFlowStorageFilePermission",
                fields={
                    "storage_file": drf_serializers.IntegerField(
                        allow_null=True, help_text="Id of the storage file or folder."
                    ),
                    "actions": drf_serializers.ListField(
                        child=drf_serializers.CharField(),
                        help_text=f"Any of: {', '.join(FLOW_FILE_ACTIONS)}.",
                    ),
                },
                many=True,
                required=False,
            ),
            "deleted": inline_serializer(
                name="DeletedIds",
                fields={
                    "python_node_ids": _id_list_field,
                    "file_extractor_node_ids": _id_list_field,
                    "key_value_node_ids": _id_list_field,
                    "audio_transcription_node_ids": _id_list_field,
                    "start_node_ids": _id_list_field,
                    "end_node_ids": _id_list_field,
                    "subgraph_node_ids": _id_list_field,
                    "decision_table_node_ids": _id_list_field,
                    "graph_note_ids": _id_list_field,
                    "knowledge_node_ids": _id_list_field,
                    "webhook_trigger_node_ids": _id_list_field,
                    "telegram_trigger_node_ids": _id_list_field,
                    "schedule_trigger_node_ids": _id_list_field,
                    "human_approval_node_ids": _id_list_field,
                    "edge_ids": _id_list_field,
                },
                required=False,
            ),
        },
    ),
    "examples": [
        OpenApiExample(
            name="Typical bulk save",
            value={
                "python_node_list": [
                    {
                        "id": 9,
                        "graph": 12,
                        "node_name": "pythonnode_9",
                        "input_map": {"input": "variables.user_text"},
                        "output_variable_path": "result",
                        "python_code": {
                            "code": "def main(input): return input.upper()",
                            "venv_id": None,
                        },
                        "metadata": {"position": {"x": 700, "y": 200}},
                    }
                ],
                "file_extractor_node_list": [],
                "key_value_node_list": [],
                "audio_transcription_node_list": [],
                "start_node_list": [
                    {
                        "id": 1,
                        "graph": 12,
                        "variables": {"user_text": ""},
                        "metadata": {"position": {"x": -200, "y": 200}},
                    }
                ],
                "end_node_list": [
                    {
                        "id": 2,
                        "graph": 12,
                        "output_map": {"context": "variables"},
                        "metadata": {"position": {"x": 1000, "y": 200}},
                    }
                ],
                "subgraph_node_list": [],
                "decision_table_node_list": [
                    {
                        "graph": 12,
                        "node_name": "decision_1",
                        "default_next_node_id": 5,
                        "next_error_node_id": None,
                        "metadata": {"position": {"x": 250, "y": 400}},
                        "condition_groups": [
                            {
                                "group_name": "group_a",
                                "group_type": "simple",
                                "order": 0,
                                "expression": None,
                                "manipulation": None,
                                "next_node_id": 9,
                            },
                            {
                                "group_name": "group_b",
                                "group_type": "complex",
                                "order": 1,
                                "expression": "score * 0.5",
                                "manipulation": "round_down",
                                "next_node_temp_id": "372b0d79-4cc2-464e-baf8-c4a982e63af3",
                            },
                        ],
                    }
                ],
                "graph_note_list": [
                    {
                        "graph": 12,
                        "content": "This flow processes user text with a Python node.",
                        "metadata": {"position": {"x": 100, "y": -100}},
                    }
                ],
                "webhook_trigger_node_list": [],
                "telegram_trigger_node_list": [],
                "edge_list": [
                    {
                        "graph": 12,
                        "start_node_id": 9,
                        "end_temp_id": "372b0d79-4cc2-464e-baf8-c4a982e63af3",
                        "metadata": {},
                    },
                    {
                        "id": 15,
                        "graph": 12,
                        "start_temp_id": "372b0d79-4cc2-464e-baf8-c4a982e63af3",
                        "end_node_id": 101,
                        "metadata": {},
                    },
                ],
                "storage_file_permissions": [
                    {"storage_file": 12, "actions": ["list", "read"]},
                    {"storage_file": 15, "actions": ["list", "read", "update", "delete"]},
                ],
                "deleted": {
                    "python_node_ids": [8],
                    "edge_ids": [14],
                },
            },
            request_only=True,
        )
    ],
    "responses": {
        200: OpenApiResponse(description="Full updated graph state after save."),
        400: OpenApiResponse(description="Validation errors — no DB changes were made."),
        401: UNAUTHORIZED_401_RESPONSE,
        403: TRIGGER_NODES_REQUIRE_USE_403_RESPONSE,
        404: OpenApiResponse(description="Graph not found."),
    },
}
