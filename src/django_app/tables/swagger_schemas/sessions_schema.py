from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    OpenApiExample,
    OpenApiParameter,
    OpenApiResponse,
)

from tables.serializers.serializers import (
    BulkIdsSerializer,
    RunSessionSerializer,
    SessionTestRunSerializer,
)
from tables.serializers.storage_serializers import SessionOutputFileSerializer
from tables.serializers.utils.bulk_ids import BULK_DELETE_MAX_IDS
from tables.swagger_schemas.common_schemas import UNAUTHORIZED_401_RESPONSE, error_example

RUN_SESSION_POST = {
    "summary": "Start a new session",
    "description": (
        "Starts a new session for the given flow (`graph_id` or `graph_uuid`). "
        "Caller and organization are derived from the authenticated request. "
        "Requires USE on flows. Uploaded `files` are base64-encoded into "
        "`variables` under the `files` key."
    ),
    "request": RunSessionSerializer,
    "examples": [
        OpenApiExample(
            "Run session",
            value={
                "graph_id": 0,
                "variables": {
                    "variables": {"context": {}},
                    "persistent_variables": {},
                },
                "files": {},
            },
            request_only=True,
        ),
    ],
    "responses": {
        201: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Session successfully started.",
            examples=[
                OpenApiExample(
                    "Session started",
                    value={"session_id": "a1b2c3d4-e5f6-7890-abcd-ef1234567890"},
                    response_only=True,
                    status_codes=["201"],
                ),
            ],
        ),
        400: OpenApiResponse(
            response=OpenApiTypes.STR,
            description=(
                "Total file size exceeds the limit, validation failed, or the "
                "session failed to start."
            ),
            examples=[
                OpenApiExample(
                    "File size exceeded",
                    value=error_example(
                        "invalid", "Total files size exceeds 10.00 MB (got 15.32 MB)", "files"
                    ),
                    response_only=True,
                    status_codes=["400"],
                ),
                OpenApiExample(
                    "Validation error",
                    value=error_example("invalid", "A valid integer is required.", "graph_id"),
                    response_only=True,
                    status_codes=["400"],
                ),
                OpenApiExample(
                    "Flow cannot start",
                    value=error_example("error", "No node connected to start node"),
                    response_only=True,
                    status_codes=["400"],
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        403: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Caller lacks USE on flows in the flow's organization.",
            examples=[
                OpenApiExample(
                    "Permission denied",
                    value=error_example(
                        "permission_denied",
                        "You do not have permission to perform this action.",
                        status_code=403,
                    ),
                    response_only=True,
                    status_codes=["403"],
                ),
            ],
        ),
        404: OpenApiResponse(
            response=OpenApiTypes.STR,
            description=(
                "No flow exists for the provided `graph_id` or `graph_uuid`, or it belongs "
                "to an organization the caller is not a member of."
            ),
            examples=[
                OpenApiExample(
                    "Graph not found",
                    value=error_example(
                        "graph_not_found", "Provided graph does not exist", status_code=404
                    ),
                    response_only=True,
                    status_codes=["404"],
                ),
            ],
        ),
    },
}

RUN_SESSION_TEST_POST = {
    "summary": "Test-run a flow from a trigger node",
    "description": (
        "Starts a session at the given trigger node as if `payload` had been delivered "
        "to it, without the HTTP ingress or webhook authentication. The node "
        "must belong to `graph_id` in the active organization. The session is recorded "
        "with the node's trigger type and `is_test_run: true`. Requires both UPDATE and "
        "USE on flows. "
        "Webhook payloads are passed to the flow as `trigger_payload`; Telegram payloads "
        "as `telegram_payload` and may only use the field parents and fields selected "
        "on the node, plus the update envelope key `update_id`, which is accepted with "
        "any value and passed through unchanged."
    ),
    "request": SessionTestRunSerializer,
    "examples": [
        OpenApiExample(
            "Webhook trigger",
            value={
                "graph_id": 12,
                "node_type": "webhook-trigger",
                "node_id": 345,
                "payload": {"order_id": 42, "status": "paid"},
            },
            request_only=True,
        ),
        OpenApiExample(
            "Telegram trigger",
            value={
                "graph_id": 12,
                "node_type": "telegram-trigger",
                "node_id": 346,
                "payload": {
                    "update_id": 900001,
                    "message": {"text": "hello", "chat": {"id": 1001}},
                },
            },
            request_only=True,
        ),
    ],
    "responses": {
        201: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description="Session successfully started.",
            examples=[
                OpenApiExample(
                    "Session started",
                    value={"session_id": 981},
                    response_only=True,
                    status_codes=["201"],
                ),
            ],
        ),
        400: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description=(
                "Validation failed, the payload does not fit the node, the "
                "`X-Organization-Id` header is missing, or the session failed to start."
            ),
            examples=[
                OpenApiExample(
                    "Payload is not an object",
                    value=error_example(
                        "invalid", "Test payload must be a JSON object.", "payload"
                    ),
                    response_only=True,
                    status_codes=["400"],
                ),
                OpenApiExample(
                    "Payload does not fit the Telegram node",
                    value=error_example(
                        "test_run_payload_invalid",
                        "'message.photo': field not selected on this node",
                        "payload",
                    ),
                    response_only=True,
                    status_codes=["400"],
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        403: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description="Requires both UPDATE and USE on flows in the active organization.",
            examples=[
                OpenApiExample(
                    "Permission denied",
                    value=error_example(
                        "permission_denied",
                        "You do not have permission to perform this action.",
                        status_code=403,
                    ),
                    response_only=True,
                    status_codes=["403"],
                ),
            ],
        ),
        404: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description=(
                "No trigger node of `node_type` with `node_id` exists in `graph_id` "
                "within the active organization."
            ),
            examples=[
                OpenApiExample(
                    "Node not found",
                    value=error_example("not_found", "Not found.", status_code=404),
                    response_only=True,
                    status_codes=["404"],
                ),
            ],
        ),
    },
}

RUN_SESSION_SSE_GET = {
    "summary": "Subscribe to real-time updates via SSE",
    "description": (
        "Starts a **Server-Sent Events (SSE)** stream for a given run session. "
        "Continuously pushes the following event types:\n"
        "- **messages**: New or historical graph session messages\n"
        "- **status**: Session status updates\n"
        "- **done**: The session has finished and the stream is closing; do not reconnect\n"
        "- **fatal-error**: If the view crashes, so the frontend can close the connection\n\n"
        "Note: This is a streaming endpoint and won't produce a visible response in Swagger UI. "
        "Use `?test=true` to receive a few finite sample events."
    ),
    "parameters": [
        OpenApiParameter(
            name="test",
            location=OpenApiParameter.QUERY,
            type=OpenApiTypes.BOOL,
            description="If true, returns 3 sample events and closes the stream. Useful for Swagger.",
            required=False,
        ),
    ],
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="SSE stream of real-time events (text/event-stream).",
            examples=[
                OpenApiExample(
                    "messages event",
                    value={
                        "event": "messages",
                        "data": {
                            "uuid": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
                            "session_id": 42,
                            "message_data": {
                                "message_type": "finish",
                                "content": "Task completed successfully.",
                            },
                        },
                    },
                    response_only=True,
                    status_codes=["200"],
                ),
                OpenApiExample(
                    "status event",
                    value={
                        "event": "status",
                        "data": {
                            "session_id": 42,
                            "status": "running",
                            "status_data": {},
                        },
                    },
                    response_only=True,
                    status_codes=["200"],
                ),
                OpenApiExample(
                    "done event",
                    value={"event": "done", "data": {"session_id": 42}},
                    response_only=True,
                    status_codes=["200"],
                ),
                OpenApiExample(
                    "fatal-error event",
                    value={
                        "event": "fatal-error",
                        "data": {"detail": "Unexpected server error."},
                    },
                    response_only=True,
                    status_codes=["200"],
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
    },
}

SESSION_LIST_GET = {
    "summary": "List sessions",
    "description": (
        "Returns a paginated, filterable, orderable list of sessions. "
        "Pass `detailed=false` to get lightweight records (minimal fields + `has_output_files`). "
        "Defaults to full session detail (`detailed=true`). "
        "The `detailed=true` behaviour is deprecated and will be removed in a future version."
    ),
    "parameters": [
        OpenApiParameter(
            name="detailed",
            location=OpenApiParameter.QUERY,
            type=OpenApiTypes.BOOL,
            description="Whether to include all session details. Set to `false` to return only minimal fields. The `true` value is deprecated and will be removed in a future version.",
            required=False,
        ),
        OpenApiParameter(
            name="is_test_run",
            location=OpenApiParameter.QUERY,
            type=OpenApiTypes.BOOL,
            description=(
                "`true` returns only editor test runs (sessions started from a webhook or "
                "Telegram trigger node). `false` returns every other session, including "
                "sessions without a trigger record. Omit to return both. Any other value is a 400."
            ),
            required=False,
        ),
        OpenApiParameter(
            name="id_search",
            location=OpenApiParameter.QUERY,
            type=OpenApiTypes.STR,
            description=(
                "Partial match on the session id: `12` returns sessions 12, 112, 1203, … "
                "Surrounding whitespace is ignored and an empty value does not filter. "
                "A value containing non-digits matches no session."
            ),
            required=False,
        ),
    ],
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="List of sessions. Shape depends on the `detailed` query param.",
            examples=[
                OpenApiExample(
                    "Full session (detailed=true)",
                    value={
                        "count": 0,
                        "next": "string",
                        "previous": "string",
                        "results": [
                            {
                                "id": 0,
                                "status": "string",
                                "status_updated_at": "2024-01-01T00:00:00Z",
                                "time_to_live": 0,
                                "finished_at": "2024-01-01T00:00:00Z",
                                "status_data": {},
                                "variables": {},
                                "created_at": "2024-01-01T00:00:00Z",
                                "entrypoint": None,
                                "token_usage": {
                                    "total_tokens": 0,
                                    "prompt_tokens": 0,
                                    "completion_tokens": 0,
                                    "successful_requests": 0,
                                    "cached_prompt_tokens": 0,
                                    "total_cost_usd": 0.0,
                                },
                                "graph": 0,
                                "parent_session": None,
                                "graph_user": None,
                                "trigger": {
                                    "trigger_type": "manual",
                                    "trigger_id": None,
                                    "is_test_run": False,
                                    "triggered_by_session_graph_id": None,
                                    "triggered_by_session_graph_name": None,
                                },
                                "principal": {
                                    "kind": "user",
                                    "user": 7,
                                    "api_key": None,
                                    "email": "a@b.com",
                                },
                            }
                        ],
                    },
                    response_only=True,
                    status_codes=["200"],
                ),
                OpenApiExample(
                    "Light session (detailed=false)",
                    value={
                        "count": 0,
                        "next": "string",
                        "previous": "string",
                        "results": [
                            {
                                "id": 0,
                                "graph_id": 0,
                                "graph_name": "string",
                                "status": "string",
                                "status_updated_at": "2024-01-01T00:00:00Z",
                                "created_at": "2024-01-01T00:00:00Z",
                                "finished_at": "2024-01-01T00:00:00Z",
                                "parent_session": None,
                                "has_output_files": True,
                                "trigger": {
                                    "trigger_type": "manual",
                                    "trigger_id": None,
                                    "is_test_run": False,
                                    "triggered_by_session_graph_id": None,
                                    "triggered_by_session_graph_name": None,
                                },
                            }
                        ],
                    },
                    response_only=True,
                    status_codes=["200"],
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
    },
}

SESSION_RETRIEVE_GET = {
    "summary": "Retrieve a session",
    "description": "Returns full details of a single session by its ID.",
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Session details.",
            examples=[
                OpenApiExample(
                    "Session details",
                    value={
                        "id": 0,
                        "status": "string",
                        "status_updated_at": "2024-01-01T00:00:00Z",
                        "time_to_live": 0,
                        "finished_at": "2024-01-01T00:00:00Z",
                        "status_data": {},
                        "variables": {},
                        "created_at": "2024-01-01T00:00:00Z",
                        "entrypoint": None,
                        "token_usage": {
                            "total_tokens": 0,
                            "prompt_tokens": 0,
                            "completion_tokens": 0,
                            "successful_requests": 0,
                            "cached_prompt_tokens": 0,
                            "total_cost_usd": 0.0,
                        },
                        "graph": 0,
                        "parent_session": None,
                        "graph_user": None,
                    },
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        404: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Session not found.",
            examples=[
                OpenApiExample(
                    "Not found",
                    value=error_example("not_found", "Not found.", status_code=404),
                    response_only=True,
                    status_codes=["404"],
                ),
            ],
        ),
    },
}

SESSION_DESTROY_DELETE = {
    "summary": "Delete a session",
    "description": "Permanently deletes a single session by its ID.",
    "responses": {
        204: OpenApiResponse(description="Session deleted — no content returned."),
        401: UNAUTHORIZED_401_RESPONSE,
        404: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Session not found.",
            examples=[
                OpenApiExample(
                    "Not found",
                    value=error_example("not_found", "Not found.", status_code=404),
                    response_only=True,
                    status_codes=["404"],
                ),
            ],
        ),
    },
}

SESSION_STATUSES_GET = {
    "summary": "Get session status counts grouped by graph",
    "description": (
        "Returns a mapping of `graph_id` to an object of status → count pairs "
        "for all sessions matching the current filter parameters."
    ),
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Mapping of graph_id to status counts.",
            examples=[
                OpenApiExample(
                    "Status counts",
                    value={
                        "7": {"end": 5, "error": 1, "run": 2},
                        "12": {"end": 3, "pending": 1},
                    },
                    response_only=True,
                    status_codes=["200"],
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
    },
}

SESSION_BULK_DELETE_POST = {
    "summary": "Bulk delete sessions",
    "description": (
        "Deletes the requested sessions that belong to the active organization in a single atomic transaction. "
        "`ids` echoes the requested IDs verbatim, while `deleted` counts the requested IDs that were deleted — "
        "IDs that don't exist, belong to another organization or belong to a flow the caller cannot view are silently skipped, so `deleted` may be less than `len(ids)`. "
        "Deleting a session needs `delete` on its flow: when the caller can view a requested session's flow but lacks `delete` on it, nothing is deleted (403). "
        "Sub-sessions of a deleted session are deleted with it; they count toward `deleted` only when their own ID was requested."
    ),
    "request": BulkIdsSerializer,
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Sessions successfully deleted.",
            examples=[
                OpenApiExample(
                    "Deleted",
                    value={"deleted": 3, "ids": [1, 2, 3]},
                    response_only=True,
                    status_codes=["200"],
                ),
                OpenApiExample(
                    "Partially deleted",
                    value={"deleted": 2, "ids": [1, 2, 99]},
                    response_only=True,
                    status_codes=["200"],
                ),
            ],
        ),
        400: OpenApiResponse(
            response=OpenApiTypes.STR,
            description=(
                f"`ids` is missing, empty, longer than {BULK_DELETE_MAX_IDS}, or holds something other "
                "than positive integers (booleans, strings and floats are rejected)."
            ),
            examples=[
                OpenApiExample(
                    "Invalid ids",
                    value=error_example(
                        "invalid_item", "Must be a list of positive integers.", "ids"
                    ),
                    response_only=True,
                    status_codes=["400"],
                ),
                OpenApiExample(
                    "Too many ids",
                    value=error_example(
                        "max_length", f"Must have at most {BULK_DELETE_MAX_IDS} items.", "ids"
                    ),
                    response_only=True,
                    status_codes=["400"],
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        403: OpenApiResponse(
            response=OpenApiTypes.STR,
            description=(
                "The caller lacks `delete` on the `flows` resource type in the active org, or can view "
                "the flow of a requested session but lacks `delete` on it. In the second case nothing is "
                "deleted; the error's `context` names such flows in `denied_entities` (at most "
                "20) and counts the rest in `more_denied_count`."
            ),
            examples=[
                OpenApiExample(
                    "Delete refused on a flow",
                    value=error_example(
                        "entity_permission_denied",
                        (
                            'You can\'t delete the flow "Support bot": your role does not '
                            "have Delete on it."
                        ),
                        context={
                            "denied_entities": [
                                {
                                    "entity_type": "flow",
                                    "id": 7,
                                    "name": "Support bot",
                                    "action": "delete",
                                }
                            ],
                            "has_hidden_denied_entities": False,
                            "more_denied_count": 0,
                        },
                        status_code=403,
                    ),
                    response_only=True,
                    status_codes=["403"],
                ),
            ],
        ),
    },
}

SESSION_WARNINGS_GET = {
    "summary": "Get session warnings",
    "description": (
        "Returns the warnings recorded for a session when it started. When none were "
        "recorded the response has an empty body; a session can also have an empty object "
        "as `messages`.\n\n"
        "`messages` is a list. A knowledge warning is an object with a `type` and a "
        "human-readable `reason` to show the user; the other keys depend on the type:\n"
        "- `knowledge_collection_without_search_config`: a node of the flow uses a knowledge "
        "collection with no search configuration set, so the agent cannot search it. Keys: "
        "`node_id`, `node_name`, `node_type`, `collection_id`, `collection_name`.\n"
        "- `knowledge_rag_outdated`: a node of the flow or of one of its subflows searches a "
        "RAG whose index is outdated. Keys: `node_id`, `node_name`, `node_type`, `flow_id`, "
        "`flow_name` (the flow the node is in), `collection_id`, `collection_name`, "
        "`rag_type` (`naive` or `graph`), `rag_id`, `outdated_reasons` (reason code to "
        "detail).\n"
        "- `knowledge_rag_not_searched`: a node of the flow or of one of its subflows has a "
        "knowledge collection it does not search in this run, because no RAG of the "
        "collection of a searched type has an index to search. A naive RAG has one once any "
        "of its documents is embedded, whatever its status; a graph RAG once a build of it "
        "has finished. So a RAG is not searched while it has no index at all (never indexed, "
        "or its first indexing is running, failed or was cancelled before it indexed "
        "anything); a graph RAG that has an index is also not searched while it is being "
        "indexed again, or once all its indexed documents were removed. A RAG that has an "
        "index and whose indexing failed, was cancelled or (naive only) is running is "
        "searched, with `knowledge_rag_searched_with_previous_index`. Keys: `node_id`, "
        "`node_name`, `node_type`, `flow_id`, `flow_name`, `collection_id`, "
        "`collection_name`, `rag_type`, `rag_id` and "
        "`rag_status` (the status of the RAG the run skips).\n"
        "- `knowledge_rag_searched_with_previous_index`: a node of the flow or of one of its "
        "subflows searches a RAG whose last indexing did not finish (`rag_status` is "
        "`failed`, `cancelled` or `processing`), so it is searched in the index it has so "
        "far: the one an earlier indexing built or, for a naive RAG, the documents already "
        "embedded, even by the unfinished indexing itself. Results may be incomplete or out "
        "of date. Same keys as "
        "`knowledge_rag_not_searched`.\n"
        "A RAG gets at most one of `knowledge_rag_outdated`, `knowledge_rag_not_searched` and "
        "`knowledge_rag_searched_with_previous_index` per node.\n\n"
        "`collection_name` and `flow_name` are null when the name could not be looked up. "
        "An entry may also be a plain string: a warning about the run's variables or that the "
        "agents' Python tools run without file storage, as "
        "earlier versions recorded them. Show a string as it is."
    ),
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description="Session warnings retrieved successfully.",
            examples=[
                OpenApiExample(
                    "Warnings present",
                    value={
                        "messages": [
                            {
                                "type": "knowledge_collection_without_search_config",
                                "node_id": 12,
                                "node_name": "Answer question",
                                "node_type": "TaskNode",
                                "collection_id": 4,
                                "collection_name": "Handbook",
                                "reason": (
                                    "Knowledge collection 'Handbook', used by 'Answer "
                                    "question', has no search configuration set and will "
                                    "not be available to the agent."
                                ),
                            },
                            {
                                "type": "knowledge_rag_outdated",
                                "node_id": 31,
                                "node_name": "Look up policy",
                                "node_type": "KnowledgeNode",
                                "flow_id": 9,
                                "flow_name": "Lookup subflow",
                                "collection_id": 4,
                                "collection_name": "Handbook",
                                "rag_type": "naive",
                                "rag_id": 7,
                                "outdated_reasons": {
                                    "indexed_document_deleted": "Indexed document was deleted."
                                },
                                "reason": (
                                    "The Naive RAG of knowledge collection 'Handbook', used "
                                    "by 'Look up policy' in flow 'Lookup subflow', is "
                                    "outdated (Indexed document was deleted). Re-index it so "
                                    "that searches use the current documents."
                                ),
                            },
                            {
                                "type": "knowledge_rag_not_searched",
                                "node_id": 12,
                                "node_name": "Answer question",
                                "node_type": "TaskNode",
                                "flow_id": 8,
                                "flow_name": "Support flow",
                                "collection_id": 5,
                                "collection_name": "Release notes",
                                "rag_type": "naive",
                                "rag_id": 11,
                                "rag_status": "failed",
                                "reason": (
                                    "The Naive RAG of knowledge collection 'Release notes', "
                                    "used by 'Answer question', is not searched in this run: "
                                    "its indexing failed. Index it again so that the run "
                                    "can search it."
                                ),
                            },
                            {
                                "type": "knowledge_rag_searched_with_previous_index",
                                "node_id": 14,
                                "node_name": "Summarize",
                                "node_type": "AgentNode",
                                "flow_id": 8,
                                "flow_name": "Support flow",
                                "collection_id": 6,
                                "collection_name": "Product guide",
                                "rag_type": "naive",
                                "rag_id": 12,
                                "rag_status": "cancelled",
                                "reason": (
                                    "The Naive RAG of knowledge collection 'Product guide', "
                                    "used by 'Summarize', is searched in the index it has so "
                                    "far, as its last indexing was cancelled. Results may "
                                    "be incomplete or out of date. Index it again so that "
                                    "searches use the current documents."
                                ),
                            },
                        ]
                    },
                    response_only=True,
                    status_codes=["200"],
                ),
                OpenApiExample(
                    "Warning recorded as text",
                    description="A session recorded by an earlier version.",
                    value={
                        "messages": [
                            "Current flow have user-persistent variables, but no user were provided"
                        ]
                    },
                    response_only=True,
                    status_codes=["200"],
                ),
                OpenApiExample(
                    "No warnings",
                    value=None,
                    response_only=True,
                    status_codes=["200"],
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        404: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Session not found.",
            examples=[
                OpenApiExample(
                    "Not found",
                    value=error_example("not_found", "Not found.", status_code=404),
                    response_only=True,
                    status_codes=["404"],
                ),
            ],
        ),
    },
}

STOP_SESSION_POST = {
    "summary": "Stop a running session",
    "description": "Sends a stop signal to the session identified by its session ID. Requires USE on flows in the organization that owns the session's flow. The signal must be received by all required listeners (manager and crew); if fewer than expected acknowledge, the session is marked as errored.",
    "responses": {
        204: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Session stopped — no content returned.",
            examples=[
                OpenApiExample(
                    "Session stopped",
                    value=None,
                    response_only=True,
                    status_codes=["204"],
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        403: OpenApiResponse(
            response=OpenApiTypes.STR,
            description=(
                "Caller is a member of the session's organization but lacks USE on flows."
            ),
            examples=[
                OpenApiExample(
                    "Permission denied",
                    value=error_example(
                        "permission_denied",
                        "You do not have permission to perform this action.",
                        status_code=403,
                    ),
                    response_only=True,
                    status_codes=["403"],
                ),
            ],
        ),
        404: OpenApiResponse(
            response=OpenApiTypes.STR,
            description=(
                "No session with this ID, or it belongs to an organization the caller "
                "is not a member of."
            ),
            examples=[
                OpenApiExample(
                    "Session not found",
                    value=error_example("session_not_found", "Session not found.", status_code=404),
                    response_only=True,
                    status_codes=["404"],
                ),
            ],
        ),
    },
}

GET_UPDATES_GET = {
    "summary": "Get session status update",
    "description": "Returns the current status of a session identified by its session ID.",
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Session details retrieved successfully.",
            examples=[
                OpenApiExample(
                    "Session status",
                    value={"status": "running"},
                    response_only=True,
                    status_codes=["200"],
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        404: OpenApiResponse(
            response=OpenApiTypes.STR,
            description=(
                "No session with this ID, or it belongs to an organization the caller "
                "is not a member of."
            ),
            examples=[
                OpenApiExample(
                    "Session not found",
                    value=error_example("session_not_found", "Session not found.", status_code=404),
                    response_only=True,
                    status_codes=["404"],
                ),
            ],
        ),
    },
}

SESSION_OUTPUT_FILES_GET = {
    "summary": "List session output files",
    "description": (
        "Returns all storage files recorded as output during the given session, "
        "ordered by the time they were added."
    ),
    "responses": {
        200: SessionOutputFileSerializer(many=True),
        401: UNAUTHORIZED_401_RESPONSE,
        404: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Session not found.",
            examples=[
                OpenApiExample(
                    "Not found",
                    value=error_example("not_found", "Not found.", status_code=404),
                    response_only=True,
                    status_codes=["404"],
                ),
            ],
        ),
    },
}
