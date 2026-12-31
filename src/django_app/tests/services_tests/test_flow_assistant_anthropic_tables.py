"""Flow Assistant tables on Anthropic models.

Anthropic closes every object in a structured-output schema, so rows that are free-form
objects can only be ``{}``. The assistant therefore asks Anthropic models for ``cells``
arrays and rebuilds flat ``rows`` after parsing.
"""

from __future__ import annotations

import json
from contextlib import nullcontext
from unittest.mock import MagicMock, patch

import pytest
from asgiref.sync import sync_to_async
from litellm.llms.anthropic.chat.transformation import AnthropicConfig

from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import Organization
from tables.models import Graph
from ai_models.models import DefaultModels, LLMConfig, LLMModel, Provider
from tables.models.flow_assistant_models import (
    FlowAssistant,
    FlowAssistantConversation,
    FlowAssistantMessage,
)
from tables.services.flow_assistant import FlowAssistantService
from tables.services.flow_assistant.output_schema import (
    ANTHROPIC_FLOW_ASSISTANT_OUTPUT_SCHEMA,
    FLOW_ASSISTANT_OUTPUT_SCHEMA,
    normalize_table_cells,
    uses_anthropic_structured_output,
)
from tables.services.llm_clients.base import DoneEvent, TokenEvent

# ── normalize_table_cells (domain) ────────────────────────────────────────────

COLUMNS = [{"key": "node_id"}, {"key": "node_type"}, {"key": "node_name"}]


@pytest.mark.parametrize(
    "table, expected_rows",
    [
        (
            {"columns": COLUMNS, "cells": [["4", "start", "__start__"], ["5", "end", "end"]]},
            [
                {"node_id": "4", "node_type": "start", "node_name": "__start__"},
                {"node_id": "5", "node_type": "end", "node_name": "end"},
            ],
        ),
        # Ragged: short row leaves keys out, long row drops the extra cells.
        (
            {"columns": COLUMNS, "cells": [["4"], ["1", "a", "b", "extra"]]},
            [{"node_id": "4"}, {"node_id": "1", "node_type": "a", "node_name": "b"}],
        ),
        # A column without a usable key drops only its own cell; the others stay in place.
        (
            {"columns": [{"title": "x"}, {"key": "name"}], "cells": [["skipped", "Alice"]]},
            [{"name": "Alice"}],
        ),
        # Cells win over rows when a table has both.
        (
            {"columns": COLUMNS, "rows": [{"node_id": "old"}], "cells": [["new", "a", "b"]]},
            [{"node_id": "new", "node_type": "a", "node_name": "b"}],
        ),
    ],
)
def test_cells_become_flat_rows_keyed_by_columns(table, expected_rows):
    [result] = normalize_table_cells([table])

    assert result["rows"] == expected_rows
    assert "cells" not in result


# ── schema (contract with LiteLLM) ────────────────────────────────────────────


def test_anthropic_schema_can_represent_table_data_after_litellm_filtering():
    filtered = AnthropicConfig.filter_anthropic_output_schema(
        ANTHROPIC_FLOW_ASSISTANT_OUTPUT_SCHEMA["schema"]
    )

    table = filtered["properties"]["ef_tables"]["items"]
    row = table["properties"]["cells"]["items"]
    cell = row["items"]
    assert row["type"] == "array"
    assert {option["type"] for option in cell["anyOf"]} == {"string", "number", "boolean", "null"}
    assert "rows" not in table["properties"]
    assert table["required"] == ["columns", "cells"]
    # Columns keep their own properties instead of collapsing to a closed empty object.
    assert "key" in table["properties"]["columns"]["items"]["properties"]


# ── provider selection ────────────────────────────────────────────────────────


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Org")


def _llm_config(org, provider_name, model_name, custom_name=None):
    provider = Provider.objects.get_or_create(name=provider_name)[0] if provider_name else None
    model = LLMModel.objects.create(name=model_name, llm_provider=provider)
    return LLMConfig.objects.create(
        custom_name=custom_name or f"{provider_name}-cfg", model=model, org=org
    )


def _org_defaults(org, *, flow_assistant: LLMConfig) -> DefaultModels:
    """The org's Flow Assistant default, next to an OpenAI agent default it must not use."""
    return DefaultModels.objects.create(
        org=org,
        agent_llm_config=_llm_config(org, "openai", "gpt-4.1", custom_name="agent default"),
        flow_assistant_llm_config=flow_assistant,
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "provider_name, model_name, expected",
    [
        ("anthropic", "claude-opus-4-8", True),
        # An OpenAI-compatible row holding a bare Claude name is routed to Anthropic by LiteLLM.
        ("openai", "claude-sonnet-4-6", True),
        ("openai", "gpt-4o", False),
        (None, "claude-sonnet-4-6", True),
    ],
)
def test_anthropic_detection_follows_the_litellm_route(org, provider_name, model_name, expected):
    config = _llm_config(org, provider_name, model_name)

    assert uses_anthropic_structured_output(config) is expected


@pytest.fixture
def graph(org):
    return Graph.objects.create(name="Flow", description="d", org=org)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "own_llm, expected_format",
    [
        # No LLM of its own: the org's Flow Assistant default (Anthropic) decides the
        # format, not its agent default (OpenAI).
        (None, '"cells": [["Alice", 95], ["Bob", 72]]'),
        # Its own LLM wins over the org default.
        (("openai", "gpt-4o"), '"rows": [{"name": "Alice", "score": 95}'),
    ],
)
def test_system_prompt_follows_the_llm_the_assistant_runs_on(
    org, graph, superadmin_user, own_llm, expected_format
):
    _org_defaults(org, flow_assistant=_llm_config(org, "anthropic", "claude-opus-4-8"))
    assistant = FlowAssistant.objects.create(
        graph=graph, llm_config=_llm_config(org, *own_llm) if own_llm else None
    )

    prompt = FlowAssistantService().build_system_prompt(
        assistant, EntityPermissionResolver.for_user(superadmin_user, org.id)
    )

    assert expected_format in prompt


# ── stream_reply (application) ────────────────────────────────────────────────

CELLS_REPLY = json.dumps(
    {
        "message": "Found 2 nodes:",
        "ef_tables": [
            {
                "id": "nodes",
                "columns": [{"key": "node_id", "title": "ID"}, {"key": "node_name"}],
                "cells": [["4", "__start__"], ["5", "end"]],
            }
        ],
        "action_message": [],
    }
)
FLAT_ROWS = [{"node_id": "4", "node_name": "__start__"}, {"node_id": "5", "node_name": "end"}]


async def _run_reply(graph, org, llm_config, reply, *, fail_after_reply=False, cancel=False):
    from django.contrib.auth import get_user_model

    from rbac.models import OrganizationUser, Role
    from rbac.models.enums import BuiltInRole

    role = await sync_to_async(Role.objects.get)(
        name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True
    )
    user = await sync_to_async(get_user_model().objects.create_user)(
        email="anthropic-tables@test.com", password="Pass1234!"
    )
    await sync_to_async(OrganizationUser.objects.create)(user=user, org=org, role=role)
    assistant = await sync_to_async(FlowAssistant.objects.create)(
        graph=graph, llm_config=llm_config
    )
    conversation = await sync_to_async(FlowAssistantConversation.objects.create)(
        flow_assistant=assistant, user=user
    )
    await sync_to_async(FlowAssistantMessage.objects.create)(
        conversation=conversation, message_index=0, role="system", content="sys"
    )
    await sync_to_async(FlowAssistantMessage.objects.create)(
        conversation=conversation, message_index=1, role="user", content="show nodes"
    )

    async def fake_stream(messages, tools):
        yield TokenEvent(content=reply)
        if fail_after_reply:
            raise RuntimeError("connection dropped")
        yield DoneEvent()

    # Cancel checkpoints in order: before the turn (no), after the first token (yes).
    cancel_patch = (
        patch(
            "tables.services.flow_assistant.service._is_cancel_requested",
            side_effect=[False, True],
        )
        if cancel
        else nullcontext()
    )
    with (
        patch("tables.services.flow_assistant.service.get_llm_client") as mock_get_client,
        cancel_patch,
    ):
        mock_client = MagicMock()
        mock_client.stream_completion = fake_stream
        mock_get_client.return_value = mock_client
        events = []
        try:
            async for event in FlowAssistantService().stream_reply(conversation, "show nodes"):
                events.append(event)
        except RuntimeError:
            if not fail_after_reply:
                raise
    return events, mock_get_client, conversation


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_an_assistant_without_its_own_llm_replies_on_the_org_default(graph, org):
    default_config = await sync_to_async(_llm_config)(org, "anthropic", "claude-opus-4-8")
    await sync_to_async(_org_defaults)(org, flow_assistant=default_config)

    events, get_client, _ = await _run_reply(graph, org, None, CELLS_REPLY)

    assert events[-1].type == "done"
    assert get_client.call_args.args[0] == default_config
    assert get_client.call_args.kwargs["output_schema"] == ANTHROPIC_FLOW_ASSISTANT_OUTPUT_SCHEMA


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_cells_reply_is_emitted_and_persisted_as_flat_rows(graph, org):
    config = await sync_to_async(_llm_config)(org, "anthropic", "claude-opus-4-8")

    events, get_client, conversation = await _run_reply(graph, org, config, CELLS_REPLY)

    [structured] = [e for e in events if e.type == "structured"]
    assert structured.ef_tables == [
        {
            "id": "nodes",
            "columns": [{"key": "node_id", "title": "ID"}, {"key": "node_name"}],
            "rows": FLAT_ROWS,
        }
    ]
    persisted = await sync_to_async(
        lambda: list(
            FlowAssistantMessage.objects.filter(conversation=conversation, role="assistant")
        )
    )()
    assert [m.ef_tables for m in persisted] == [structured.ef_tables]
    assert get_client.call_args.kwargs["output_schema"] is ANTHROPIC_FLOW_ASSISTANT_OUTPUT_SCHEMA


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_openai_reply_keeps_flat_rows_and_the_default_schema(graph, org):
    config = await sync_to_async(_llm_config)(org, "openai", "gpt-4o")
    reply = json.dumps(
        {
            "message": "Found:",
            "ef_tables": [{"columns": [{"key": "node_id"}], "rows": [{"node_id": "4"}]}],
        }
    )

    events, get_client, _ = await _run_reply(graph, org, config, reply)

    [structured] = [e for e in events if e.type == "structured"]
    assert structured.ef_tables == [{"columns": [{"key": "node_id"}], "rows": [{"node_id": "4"}]}]
    assert get_client.call_args.kwargs["output_schema"] is FLOW_ASSISTANT_OUTPUT_SCHEMA


async def _persisted_assistant_tables(conversation):
    persisted = await sync_to_async(
        lambda: list(
            FlowAssistantMessage.objects.filter(conversation=conversation, role="assistant")
        )
    )()
    return [m.ef_tables for m in persisted], [m.interrupted for m in persisted]


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "interruption", [{"cancel": True}, {"fail_after_reply": True}], ids=["cancel", "error"]
)
async def test_interrupted_reply_persists_flat_rows(graph, org, interruption):
    config = await sync_to_async(_llm_config)(org, "anthropic", "claude-opus-4-8")

    _, _, conversation = await _run_reply(graph, org, config, CELLS_REPLY, **interruption)

    tables, interrupted = await _persisted_assistant_tables(conversation)
    assert interrupted == [True]
    assert tables == [
        [
            {
                "id": "nodes",
                "columns": [{"key": "node_id", "title": "ID"}, {"key": "node_name"}],
                "rows": FLAT_ROWS,
            }
        ]
    ]
