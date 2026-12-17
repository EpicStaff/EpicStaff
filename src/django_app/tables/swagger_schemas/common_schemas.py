from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiResponse
from foundation.schemas import INTERNAL_ERROR_DETAIL, UNKNOWN_ERROR_CODE, ErrorDetailSchema
from utils.exception_handler import render_error

from tables.exceptions import (
    CodeWithSecretsRequiresSecretsUsePermissionError,
    FlowWithTriggerNodesRequiresUsePermissionError,
    TriggerNodesRequireUsePermissionError,
)


def error_example(
    code: str,
    detail: str,
    attr: str | None = None,
    *,
    context: dict | None = None,
    status_code: int = 400,
) -> dict:
    """Return the body of an error answer naming one problem, for an `OpenApiExample` value."""
    return render_error(
        status_code, [ErrorDetailSchema(code=code, detail=detail, attr=attr, context=context)]
    )


def errors_example(*items: tuple[str, str, str | None], status_code: int = 400) -> dict:
    """Return the body of an error answer naming several problems, each `(code, detail, attr)`."""
    return render_error(
        status_code,
        [ErrorDetailSchema(code=code, detail=detail, attr=attr) for code, detail, attr in items],
    )


UNAUTHORIZED_401_RESPONSE = OpenApiResponse(
    response=OpenApiTypes.STR,
    description="Request is not authenticated — credentials are missing or invalid.",
    examples=[
        OpenApiExample(
            "Not authenticated",
            value=error_example(
                "not_authenticated",
                "Authentication credentials were not provided.",
                status_code=401,
            ),
            response_only=True,
            status_codes=["401"],
        ),
    ],
)

# What `custom_exception_handler` renders for an exception it does not
# recognise. The exception's text is never part of it -- it is logged instead.
INTERNAL_SERVER_ERROR_500_RESPONSE = OpenApiResponse(
    response=OpenApiTypes.OBJECT,
    description="Unexpected server error. The cause is logged server-side, never returned.",
    examples=[
        OpenApiExample(
            "Server error",
            value=error_example(UNKNOWN_ERROR_CODE, INTERNAL_ERROR_DETAIL, status_code=500),
            response_only=True,
            status_codes=["500"],
        ),
    ],
)

TRIGGER_NODES_REQUIRE_USE_403_RESPONSE = OpenApiResponse(
    response=OpenApiTypes.OBJECT,
    description=(
        "The request would create or edit a trigger node (webhook, Telegram, schedule) "
        "and the caller lacks Run (USE) on its flow; nothing was written. "
        "The error's `context` names the flow in `denied_entities`; for flows the caller "
        "cannot view, `has_hidden_denied_entities` only says that there are some, never how "
        "many. Also returned as the standard `permission_denied` 403 when the caller lacks "
        "the endpoint's own permission."
    ),
    examples=[
        OpenApiExample(
            "Trigger nodes require Run on the flow",
            value=error_example(
                TriggerNodesRequireUsePermissionError.default_code,
                (
                    f"{TriggerNodesRequireUsePermissionError.default_detail} You can't run "
                    'the flow "Support bot": your role does not have Run on it.'
                ),
                context={
                    "denied_entities": [
                        {"entity_type": "flow", "id": 7, "name": "Support bot", "action": "use"}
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
)

FLOW_WITH_TRIGGER_NODES_403_RESPONSE = OpenApiResponse(
    response=OpenApiTypes.OBJECT,
    description=(
        "The flow, file or snapshot holds a trigger node (webhook, Telegram, schedule) and "
        "the caller lacks Run (USE) on the existing flow it lands in, or, for a new flow, "
        "in the Default Actions for flows; nothing was written. "
        "Also returned as the standard `permission_denied` 403 when the caller lacks the "
        "endpoint's own permission."
    ),
    examples=[
        OpenApiExample(
            "Flow with trigger nodes requires Use",
            value=error_example(
                FlowWithTriggerNodesRequiresUsePermissionError.default_code,
                FlowWithTriggerNodesRequiresUsePermissionError.default_detail,
                status_code=403,
            ),
            response_only=True,
            status_codes=["403"],
        ),
    ],
)

_CODE_WITH_SECRETS_403_EXAMPLE = OpenApiExample(
    "Code with secrets requires Use on secrets",
    value=error_example(
        CodeWithSecretsRequiresSecretsUsePermissionError.default_code,
        CodeWithSecretsRequiresSecretsUsePermissionError.default_detail,
        status_code=403,
    ),
    response_only=True,
    status_codes=["403"],
)

CODE_WITH_SECRETS_403_RESPONSE = OpenApiResponse(
    response=OpenApiTypes.OBJECT,
    description=(
        "The tool's code declares a secret and the caller lacks USE on secrets; nothing was "
        "written. Also returned as the standard `permission_denied` 403 when the caller "
        "lacks the endpoint's own permission."
    ),
    examples=[_CODE_WITH_SECRETS_403_EXAMPLE],
)

FLOW_WITH_TRIGGER_NODES_OR_SECRET_CODE_403_RESPONSE = OpenApiResponse(
    response=OpenApiTypes.OBJECT,
    description=(
        "The flow or snapshot holds a trigger node (webhook, Telegram, schedule) and the "
        "caller lacks USE on flows, or its code declares a secret (existing or not) and the "
        "caller lacks USE on secrets; nothing was written. Also returned as the standard "
        "`permission_denied` 403 when the caller lacks the endpoint's own permission."
    ),
    examples=[*FLOW_WITH_TRIGGER_NODES_403_RESPONSE.examples, _CODE_WITH_SECRETS_403_EXAMPLE],
)
