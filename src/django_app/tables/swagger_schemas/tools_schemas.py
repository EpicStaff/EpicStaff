from agents.serializers.agent_definition_serializers import (
    AgentDefinitionCopyRequestSerializer,
    AgentDefinitionReadSerializer,
)
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    OpenApiExample,
    OpenApiParameter,
    OpenApiResponse,
    inline_serializer,
)
from rest_framework import serializers as drf_serializers

from tables.exceptions import BuiltInToolCopyRequiresVenvCreateError
from tables.serializers.model_serializers import (
    McpToolSerializer,
    PythonCodeToolSerializer,
)
from tables.serializers.serializers import BulkIdsSerializer
from tables.serializers.utils.bulk_ids import BULK_DELETE_MAX_IDS
from tables.swagger_schemas.common_schemas import (
    CODE_WITH_SECRETS_403_RESPONSE,
    FLOW_WITH_TRIGGER_NODES_OR_SECRET_CODE_403_RESPONSE,
    UNAUTHORIZED_401_RESPONSE,
    error_example,
)

TOOL_ORDERING_PARAMETER = OpenApiParameter(
    name="ordering",
    type=OpenApiTypes.STR,
    location=OpenApiParameter.QUERY,
    required=False,
    enum=["favorite"],
    description=(
        "Set to `favorite` to sort the current user's favorited tools "
        "first. Omit for default ordering (unchanged)."
    ),
)


PYTHON_CODE_TOOL_BULK_DELETE_POST = {
    "summary": "Bulk delete Python-code tools",
    "description": (
        "Deletes multiple `PythonCodeTool` rows (scoped to the active org) in a "
        "single atomic transaction. Built-in tools (`built_in=True`) are always "
        "excluded from deletion — silently skipped, not rejected — so the "
        "response `deleted` count only reflects rows actually removed. `ids` "
        "in the response always echoes the full requested list, regardless of "
        "which ids were actually found/deleted/skipped."
    ),
    "request": BulkIdsSerializer,
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Deletion completed (built-in ids silently skipped).",
            examples=[
                OpenApiExample(
                    "Deleted",
                    value={"deleted": 2, "ids": [1, 2, 3]},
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
    },
}

_COPY_REQUEST = inline_serializer(
    name="ToolCopyRequest",
    fields={
        "name": drf_serializers.CharField(
            required=False,
            help_text=(
                "Optional name for the copied tool. If omitted, the original "
                "tool's name is reused with an auto-generated suffix on "
                'collision (e.g. "My Tool (1)").'
            ),
        ),
    },
)


def _copy_post_schema(
    *,
    model_name: str,
    response_serializer,
    built_in_note: str,
    error_400_description: str,
    error_400_example: dict | None,
    error_403: OpenApiResponse | None = None,
    error_404: OpenApiResponse | None = None,
) -> dict:
    responses = {
        201: OpenApiResponse(
            response=response_serializer,
            description=f"The newly created {model_name} copy.",
        ),
        401: UNAUTHORIZED_401_RESPONSE,
    }
    if error_403 is not None:
        responses[403] = error_403
    if error_404 is not None:
        responses[404] = error_404
    if error_400_example is not None:
        responses[400] = OpenApiResponse(
            response=OpenApiTypes.STR,
            description=error_400_description,
            examples=[
                OpenApiExample(
                    "Copy error",
                    value=error_400_example,
                    response_only=True,
                    status_codes=["400"],
                ),
            ],
        )
    return {
        "summary": f"Copy a {model_name}",
        "description": (
            f"Creates a duplicate of the `{model_name}` identified by the id "
            "in the URL, scoped to the active org. Accepts an optional "
            "`name` to override the name of the copy; if omitted, the "
            "original's name is reused with an auto-generated suffix on "
            f'collision (e.g. "My Tool (1)"). {built_in_note}'
        ),
        "request": _COPY_REQUEST,
        "responses": responses,
    }


_BUILT_IN_TOOL_COPY_VENV_403_EXAMPLE = OpenApiExample(
    "Copy of a built-in tool requires Create on venvs",
    value=error_example(
        BuiltInToolCopyRequiresVenvCreateError.default_code,
        BuiltInToolCopyRequiresVenvCreateError.default_detail,
        status_code=403,
    ),
    response_only=True,
    status_codes=["403"],
)

PYTHON_CODE_TOOL_COPY_403_RESPONSE = OpenApiResponse(
    response=OpenApiTypes.OBJECT,
    description=(
        "The tool's code declares a secret and the caller lacks USE on secrets, or the tool "
        "is a built-in one with libraries and the caller lacks CREATE on venvs; nothing was "
        "written. Also returned as the standard `permission_denied` 403 when the caller "
        "lacks the endpoint's own permission."
    ),
    examples=[*CODE_WITH_SECRETS_403_RESPONSE.examples, _BUILT_IN_TOOL_COPY_VENV_403_EXAMPLE],
)

PYTHON_CODE_TOOL_COPY_POST = _copy_post_schema(
    model_name="PythonCodeTool",
    response_serializer=PythonCodeToolSerializer,
    built_in_note=(
        "A copy is always a custom tool (`built_in=False`), and a built-in tool can be "
        "copied too. A built-in tool runs in the sandbox's own venv, which a custom tool "
        "cannot use, so the copy of a built-in tool that declares libraries gets a new venv "
        "with them in the active org, named after the copy; that needs CREATE on venvs, and "
        "without it the response is 403 `built_in_tool_copy_requires_venv_create_permission`. "
        "A copy of a custom tool keeps the original's venv. A tool whose code declares a "
        "secret requires USE on secrets: the copied code is the caller's own. Without it the "
        "response is 403 `code_with_secrets_requires_secrets_use_permission`. Nothing is "
        "written on a 403."
    ),
    error_400_description=(
        "A copy of the same name was created at the same moment (retry), or every name the "
        "copy's venv may take is taken."
    ),
    error_400_example={"message": "A copy with that name was just created; please retry."},
    error_403=PYTHON_CODE_TOOL_COPY_403_RESPONSE,
)
MCP_TOOL_COPY_POST = _copy_post_schema(
    model_name="McpTool",
    response_serializer=McpToolSerializer,
    built_in_note="`McpTool` has no built-in concept, so any visible MCP tool can be copied.",
    error_400_description="Copy failed (e.g. unexpected server-side error).",
    error_400_example=None,
)


def _favorite_post_schema(*, model_name: str) -> dict:
    return {
        "summary": f"Favorite a {model_name}",
        "description": (
            f"Marks the `{model_name}` identified by the id in the URL as a "
            "favorite for the current user. This is a personal preference — "
            "it is per-user, not shared across the org — and does not affect "
            "other users' favorites. Idempotent: calling this again on a "
            "tool that is already favorited succeeds without error."
        ),
        "request": None,
        "responses": {
            200: OpenApiResponse(description="Tool favorited (or already was)."),
            401: UNAUTHORIZED_401_RESPONSE,
        },
    }


def _favorite_delete_schema(*, model_name: str) -> dict:
    return {
        "summary": f"Unfavorite a {model_name}",
        "description": (
            f"Removes the `{model_name}` identified by the id in the URL from "
            "the current user's favorites. This is a personal preference — "
            "it is per-user, not shared across the org — and does not affect "
            "other users' favorites. Idempotent: calling this again on a "
            "tool that is not currently favorited succeeds without error."
        ),
        "request": None,
        "responses": {
            200: OpenApiResponse(description="Tool unfavorited (or already wasn't)."),
            401: UNAUTHORIZED_401_RESPONSE,
        },
    }


PYTHON_CODE_TOOL_FAVORITE_POST = _favorite_post_schema(model_name="PythonCodeTool")
PYTHON_CODE_TOOL_FAVORITE_DELETE = _favorite_delete_schema(model_name="PythonCodeTool")
MCP_TOOL_FAVORITE_POST = _favorite_post_schema(model_name="McpTool")
MCP_TOOL_FAVORITE_DELETE = _favorite_delete_schema(model_name="McpTool")

MCP_TOOL_BULK_DELETE_POST = {
    "summary": "Bulk delete MCP tools",
    "description": (
        "Deletes multiple `McpTool` rows (scoped to the active org) in a "
        "single atomic transaction. `McpTool` has no built-in concept, so "
        "every matching requested id is deleted."
    ),
    "request": BulkIdsSerializer,
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="MCP tools successfully deleted.",
            examples=[
                OpenApiExample(
                    "Deleted",
                    value={"deleted": 3, "ids": [1, 2, 3]},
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
    },
}


def _import_post_schema(*, model_name: str) -> dict:
    return {
        "summary": f"Import {model_name}(s)",
        "description": (
            f"Imports one or more `{model_name}` rows from an export file "
            "(multipart form upload), scoped to the active org: the `.zip` an "
            "export job produced, or the plain `.json` of an older export. "
            "`import_labels` controls whether labels included in the bundle "
            "are also created/attached (defaults to `true`). The response is "
            "an import summary — a dict keyed by entity type name, each with "
            "`total`/`created`/`reused` counts and previews (secrets the code was "
            "bound to under `Secret`), plus `missing_secrets` — not a "
            f"`{model_name}` representation."
        ),
        "request": {
            "multipart/form-data": {
                "type": "object",
                "properties": {
                    "file": {"type": "string", "format": "binary"},
                    "import_labels": {"type": "boolean", "default": True},
                },
                "required": ["file"],
            }
        },
        "responses": {
            200: OpenApiResponse(
                description=(
                    "Import summary: a dict keyed by entity type name, each "
                    "with `total`, `created` (`count` + `items`), and "
                    "`reused` (`count` + `items`). The `Secret` entry, in the same shape "
                    "with items `{id, name}`, lists the placeholder secrets created for "
                    "secret names the organization lacked (`created`) and the existing "
                    "secrets the imported code was bound to (`reused`); it is absent when "
                    "neither happened. Also `skipped`, not an entity type: the file's "
                    "entries left out, each `{entity_type, entity_id, name, reason}` with "
                    "`reason` `unsupported` or `disabled`. Beside the entity types, "
                    "`missing_secrets` (`{entity_type, name, field, "
                    "secret_name, reason}` per name left unbound; reason `not_found`, "
                    "`in_recycle_bin`, `invalid_name` or `not_referenceable`; without "
                    "secrets:READ, `in_recycle_bin` and `not_referenceable` are reported as "
                    "`not_found`; an empty list when every name was bound)."
                ),
            ),
            401: UNAUTHORIZED_401_RESPONSE,
            # Refused when the file carries a flow with trigger nodes and the caller lacks
            # USE on flows, or code naming secrets and the caller lacks USE on secrets.
            403: FLOW_WITH_TRIGGER_NODES_OR_SECRET_CODE_403_RESPONSE,
        },
    }


PYTHON_CODE_TOOL_IMPORT_POST = _import_post_schema(model_name="PythonCodeTool")

MCP_TOOL_IMPORT_POST = _import_post_schema(model_name="McpTool")

VENV_IMPORT_POST = _import_post_schema(model_name="Venv")

CUSTOM_LIBRARY_IMPORT_POST = _import_post_schema(model_name="CustomLibrary")

AGENT_DEFINITION_IMPORT_POST = _import_post_schema(model_name="AgentDefinition")

AGENT_DEFINITION_COPY_POST = {
    **_copy_post_schema(
        model_name="AgentDefinition",
        response_serializer=AgentDefinitionReadSerializer,
        built_in_note=(
            "Requires CREATE on agents, and also CREATE on surfaces when the agent owns "
            "surfaces. Settings, LLM configs, the group and the realtime settings are "
            "copied. Shared default surfaces are linked to the copy as they are; every "
            "surface the agent owns is cloned for the copy with its tools, storage items "
            "and knowledge, and gets its own numbered name. The realtime wake word is "
            "copied unchanged."
        ),
        error_400_description=(
            "`name` is not a string, blank, or longer than the agent name column "
            "(`name` errors); or a concurrent copy took the picked name: retry the "
            "request (`message`)."
        ),
        error_400_example={"message": "A copy with that name was just created; please retry."},
        error_403=OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description=(
                "The caller lacks CREATE on agents (`permission_denied`), or the agent owns "
                "surfaces and the caller lacks CREATE on surfaces "
                "(`agent_with_owned_surfaces_requires_surfaces_create_permission`). Nothing "
                "is written."
            ),
        ),
        error_404=OpenApiResponse(
            description=(
                "No such agent in the active organization: missing, in the recycle bin, or "
                "another organization's."
            )
        ),
    ),
    "request": AgentDefinitionCopyRequestSerializer,
}
