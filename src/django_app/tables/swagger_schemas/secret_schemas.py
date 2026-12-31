from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiResponse

from tables.serializers.model_serializers.secret_serializers import (
    SecretSerializer,
    SecretValueSerializer,
)
from tables.swagger_schemas.common_schemas import error_example

SECRET_USAGE_GET = {
    "summary": "Secret usage",
    "description": (
        "Every resource in the active organization that references this secret. "
        "A category is present only when it has items, so an unused secret returns "
        "an empty list. Flow entries group their secret-using nodes, one entry per "
        "code block that uses the secret (`code_field`, null for a node that "
        "references the secret by field rather than in code), so a decision table "
        "using it in both blocks appears twice with the same node `id`. A node's `id` is "
        "its identity — names repeat within a flow — and `node_number` is its "
        "display-only badge number, which may be null. `node_type` "
        "values are the frontend node-type identifiers. Items in the other "
        "categories carry a `type` naming which model they are, because a category "
        "can hold several models whose rows may share a name, and an integer `id`: "
        "the resource's own id, or for `webhook_trigger_auth` the webhook trigger's "
        "and for `twilio_channel` the realtime channel's. An item is one (`type`, "
        "`id`), so two same-named resources are two items and two usages. "
        "Only resources the requesting user has READ permission on are listed; "
        "`readable_total` counts those, and `hidden_total` counts the referencing "
        "resources withheld, so a secret that is referenced only by resources the "
        "caller cannot see reports `readable_total: 0` with a non-zero "
        "`hidden_total`."
    ),
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description="Usage grouped by category",
            examples=[
                OpenApiExample(
                    "In use across three categories",
                    value={
                        "readable_total": 4,
                        "hidden_total": 0,
                        "categories": [
                            {
                                "key": "flows",
                                "items": [
                                    {
                                        "id": 12,
                                        "name": "Payments flow",
                                        "nodes": [
                                            {
                                                "id": 101,
                                                "node_number": 1,
                                                "name": "charge_card",
                                                "node_type": "python",
                                                "code_field": "python_code",
                                            },
                                            {
                                                "id": 102,
                                                "node_number": 2,
                                                "name": "classify_tier",
                                                "node_type": ("classification-decision-table"),
                                                "code_field": "post_python_code",
                                            },
                                            {
                                                "id": 102,
                                                "node_number": 2,
                                                "name": "classify_tier",
                                                "node_type": ("classification-decision-table"),
                                                "code_field": "pre_python_code",
                                            },
                                            {
                                                "id": 107,
                                                "node_number": 5,
                                                "name": "stripe_webhook",
                                                "node_type": "webhook-trigger",
                                                "code_field": "python_code",
                                            },
                                        ],
                                    },
                                    {
                                        "id": 31,
                                        "name": "Refunds",
                                        "nodes": [
                                            {
                                                "id": 240,
                                                "node_number": 3,
                                                "name": "notify",
                                                "node_type": "telegram-trigger",
                                                "code_field": None,
                                            }
                                        ],
                                    },
                                ],
                            },
                            {
                                "key": "tools",
                                "items": [{"id": 7, "name": "Stripe refund", "type": "mcp_tool"}],
                            },
                            {
                                "key": "llm_configs",
                                "items": [{"id": 3, "name": "gpt-4o prod", "type": "llm_config"}],
                            },
                        ],
                    },
                    response_only=True,
                ),
                OpenApiExample(
                    "Unused",
                    value={
                        "readable_total": 0,
                        "hidden_total": 0,
                        "categories": [],
                    },
                    response_only=True,
                ),
                OpenApiExample(
                    "Referenced only by resources the caller cannot read",
                    value={
                        "readable_total": 0,
                        "hidden_total": 2,
                        "categories": [],
                    },
                    response_only=True,
                ),
            ],
        ),
        404: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description=(
                "No such secret in the active organization. Another "
                "organization's secret is indistinguishable from a missing one."
            ),
        ),
    },
}


SECRET_VALUE_PUT = {
    "summary": "Change a secret's value",
    "description": (
        "Replaces the secret's value in place. The id and name stay, so every "
        "resource bound to the secret (by reference, by name or by an "
        "`epicstaff_secret(NAME)` header marker) uses the new value from its next "
        "run. The value is write-only: the response is the secret without it, its "
        "`is_placeholder` now false. "
        "Needs `secrets:update`; `secrets:use` is not required. A plugin's service "
        "account may change only a secret it may reference. Replacing a Telegram bot "
        "key with a different bot's token leaves the previous bot's webhook pointing "
        "here; remove it in Telegram if that bot is retired."
    ),
    "request": SecretValueSerializer,
    "responses": {
        200: OpenApiResponse(response=SecretSerializer, description="Value changed."),
        400: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description=(
                "`value` is blank or too large, the caller is a plugin's service account "
                "that may not reference this secret, or a webhook trigger authenticated "
                "by this secret cannot accept the value."
            ),
        ),
        403: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description=(
                "The caller lacks Edit on the secret (`entity_permission_denied`), or "
                "trigger nodes authenticate with it and the caller lacks Run on one of "
                "their flows (`trigger_nodes_require_use_permission`): a new value "
                "re-keys those triggers, so it needs Run on every such flow. "
                "The error's `context` names the flows the caller can view in "
                "`denied_entities`; of the others, `has_hidden_denied_entities` only "
                "says that there are some, never how many; "
                "the value is unchanged."
            ),
            examples=[
                OpenApiExample(
                    "Trigger nodes need Run on their flow",
                    value=error_example(
                        "trigger_nodes_require_use_permission",
                        (
                            "Trigger nodes (webhook, Telegram, schedule) start flow runs, so "
                            "creating or editing them requires the Run permission on their "
                            'flows. You can\'t run the flow "Support bot": your role does not '
                            "have Run on it."
                        ),
                        context={
                            "denied_entities": [
                                {
                                    "entity_type": "flow",
                                    "id": 7,
                                    "name": "Support bot",
                                    "action": "use",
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
        404: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description=(
                "No such secret in the active organization. Another "
                "organization's secret is indistinguishable from a missing one."
            ),
        ),
    },
}
