"""Persistent variables end to end: a counter declared persistent survives from one run to the next.

The flow's Start node declares `counter` (default 0) under `persistent_variables.organization`;
Start -> Python (`counter + 1`) -> End. Saving the Start node seeds the stored value and turns
`enable_persistent_variables` on. A session that ends writes the final `counter` back, and the
next run starts from it instead of from the default. The write-back happens after the session
status is stored, so the test waits for the stored value before it starts the next run.
"""

import pytest

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.control_flows import persistent_counter_save_payload, run_flow_to_end, stored_persistent_variables
from helpers.flows import CreatedFlow, create_flow
from helpers.polling import SESSION_POLL_INTERVAL_SECONDS, poll

STORED_TIMEOUT_SECONDS = 30


@pytest.fixture
def counter_flow(user_client: ApiClient) -> CreatedFlow:
    return create_flow(user_client, f"e2e-persistent-{unique_suffix()}", persistent_counter_save_payload)


def wait_for_stored_counter(client: ApiClient, flow: CreatedFlow, expected: int) -> None:
    poll(
        lambda: stored_persistent_variables(client, flow.graph_id),
        lambda stored: stored == {"counter": expected},
        timeout=STORED_TIMEOUT_SECONDS,
        interval=SESSION_POLL_INTERVAL_SECONDS,
        describe=f"the stored persistent counter of flow {flow.graph_id} to be {expected}",
    )


def test_declaring_a_persistent_path_enables_the_feature_and_seeds_it(
    user_client: ApiClient, counter_flow: CreatedFlow
) -> None:
    graph = user_client.get(f"/api/graphs/{counter_flow.graph_id}/").json()

    assert graph["enable_persistent_variables"] is True
    assert stored_persistent_variables(user_client, counter_flow.graph_id) == {"counter": 0}


def test_second_run_starts_from_the_value_the_first_stored(
    user_client: ApiClient, counter_flow: CreatedFlow
) -> None:
    first = run_flow_to_end(user_client, counter_flow.graph_id, {})
    assert first.final_variables["counter"] == 1
    wait_for_stored_counter(user_client, counter_flow, 1)

    second = run_flow_to_end(user_client, counter_flow.graph_id, {})

    assert second.final_variables["counter"] == 2
    wait_for_stored_counter(user_client, counter_flow, 2)
    third = run_flow_to_end(user_client, counter_flow.graph_id, {})
    assert third.final_variables["counter"] == 3
