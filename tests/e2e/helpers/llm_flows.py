"""A Start -> Task (agent) -> End flow on an LLM config, run to its end.

The task is the cheapest node that calls an LLM: one chat completion, no tools and no
sandbox, so a run is a few seconds. mock-llm answers `OK: <last user message>`.
"""

import functools
import uuid

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.flows import assert_session_ended, create_flow, run_flow_and_wait, wait_for_graph_end
from helpers.polling import SESSION_POLL_INTERVAL_SECONDS, poll

RUN_TIMEOUT_SECONDS = 180
MESSAGES_TIMEOUT_SECONDS = 30
USAGE_TIMEOUT_SECONDS = 30
AGENT_INSTRUCTION = "Reply briefly."


def task_flow_save_payload(graph_id: int, save_version: int, *, agent_definition_id: int) -> dict:
    """Bulk-save body: Start -> Task node on the agent -> End."""
    start_temp_id = str(uuid.uuid4())
    task_temp_id = str(uuid.uuid4())
    end_temp_id = str(uuid.uuid4())
    return {
        "save_version": save_version,
        "start_node_list": [{"temp_id": start_temp_id, "graph": graph_id, "variables": {}}],
        "task_node_list": [
            {
                "temp_id": task_temp_id,
                "graph": graph_id,
                "node_name": "e2e_llm_task",
                "agent_definition": agent_definition_id,
                "instructions": "Say hello.",
                "input_map": {},
                "output_variable_path": "variables.answer",
            }
        ],
        "end_node_list": [
            {"temp_id": end_temp_id, "graph": graph_id, "output_map": {"answer": "variables.answer"}}
        ],
        "edge_list": [
            {"graph": graph_id, "start_temp_id": start_temp_id, "end_temp_id": task_temp_id},
            {"graph": graph_id, "start_temp_id": task_temp_id, "end_temp_id": end_temp_id},
        ],
    }


def run_llm_task_flow(client: ApiClient, llm_config_id: int) -> dict:
    """Create an agent on the config and a task flow on it, run it to `end`; return the session.

    The session is read once its token usage is stored: Django flushes buffered messages (which
    carry the usage) after the run ends.
    """
    suffix = unique_suffix()
    agent = client.post(
        "/api/agent-definitions/",
        json={
            "name": f"e2e-llm-agent-{suffix}",
            "instruction_list": [{"name": "main", "content": AGENT_INSTRUCTION}],
            "llm_config": llm_config_id,
            "max_execution_time": 120,
        },
        expect=201,
    ).json()
    flow = create_flow(
        client,
        f"e2e-llm-task-flow-{suffix}",
        functools.partial(task_flow_save_payload, agent_definition_id=agent["id"]),
    )
    run = run_flow_and_wait(client, flow.graph_id, {}, RUN_TIMEOUT_SECONDS)
    session = client.get(f"/api/sessions/{run.session_id}/").json()
    assert_session_ended(client, run.session_id, session["status"])
    wait_for_graph_end(client, run.session_id, MESSAGES_TIMEOUT_SECONDS)

    def read_session() -> dict:
        return client.get(f"/api/sessions/{run.session_id}/").json()

    return poll(
        read_session,
        # `successful_requests` stays 0 even after an LLM call, so the token count is the signal.
        lambda body: (body["status_data"].get("total_token_usage") or {}).get("total_tokens", 0) > 0,
        timeout=USAGE_TIMEOUT_SECONDS,
        interval=SESSION_POLL_INTERVAL_SECONDS,
        describe=f"the token usage of session {run.session_id}",
    )


def calls_for_model(calls: list[dict], model_name: str) -> list[dict]:
    """Chat completion calls whose request `model` is `model_name` (bare or provider-prefixed)."""
    return [
        call
        for call in calls
        if isinstance(call["body"], dict) and str(call["body"].get("model", "")).endswith(model_name)
    ]
