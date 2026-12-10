"""Sessions of known flows, status and trigger for the list-filter tests.

superadmin_client -> session_dataset (shared by test_session_filters.py and test_ui_session_filters.py)

Created as the superadmin: saving the Telegram trigger node and test-running it need `flows:use`
and `flows:update`. The runs are sequential, so their `created_at` order is the order of the ids.
"""

from dataclasses import dataclass

import pytest

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.flows import CreatedFlow, create_flow, create_python_flow, run_flow_and_wait
from helpers.polling import session_diagnostics, wait_for_session_status
from helpers.sessions import (
    create_selective_failure_flow,
    start_telegram_test_run,
    telegram_flow_save_payload,
)

RUN_TIMEOUT_SECONDS = 180
SUCCESS_INPUTS = {"a": 2, "b": 3}
FAILURE_INPUTS = {"a": -1, "b": 3}


@dataclass(frozen=True)
class SessionDataset:
    """Three flows and the five sessions they ran.

    `mixed_flow` ran two sessions that ended and one that failed, in that order; `plain_flow` one
    that ended; `telegram_flow` one test run started by its Telegram node.
    """

    mixed_flow: CreatedFlow
    plain_flow: CreatedFlow
    telegram_flow: CreatedFlow
    first_ended_id: int
    second_ended_id: int
    failed_id: int
    plain_ended_id: int
    telegram_id: int

    @property
    def flows(self) -> tuple[CreatedFlow, ...]:
        return (self.mixed_flow, self.plain_flow, self.telegram_flow)

    @property
    def flow_names(self) -> list[str]:
        return [flow.created["name"] for flow in self.flows]

    @property
    def mixed_ids(self) -> list[int]:
        return [self.first_ended_id, self.second_ended_id, self.failed_id]

    @property
    def all_ids(self) -> set[int]:
        return {*self.mixed_ids, self.plain_ended_id, self.telegram_id}


@pytest.fixture(scope="session")
def session_dataset(superadmin_client: ApiClient) -> SessionDataset:
    suffix = unique_suffix()
    mixed_flow = create_selective_failure_flow(superadmin_client, f"e2e-sessions-mixed-{suffix}")
    plain_flow = create_python_flow(superadmin_client, f"e2e-sessions-plain-{suffix}")
    telegram_flow = create_flow(superadmin_client, f"e2e-sessions-telegram-{suffix}", telegram_flow_save_payload)

    first_ended = run_flow_and_wait(superadmin_client, mixed_flow.graph_id, SUCCESS_INPUTS, RUN_TIMEOUT_SECONDS)
    second_ended = run_flow_and_wait(superadmin_client, mixed_flow.graph_id, SUCCESS_INPUTS, RUN_TIMEOUT_SECONDS)
    failed = run_flow_and_wait(superadmin_client, mixed_flow.graph_id, FAILURE_INPUTS, RUN_TIMEOUT_SECONDS)
    plain_ended = run_flow_and_wait(superadmin_client, plain_flow.graph_id, SUCCESS_INPUTS, RUN_TIMEOUT_SECONDS)
    telegram_id = start_telegram_test_run(superadmin_client, telegram_flow, "hello")
    telegram_status = wait_for_session_status(superadmin_client, telegram_id, RUN_TIMEOUT_SECONDS)

    expected = {
        first_ended.session_id: (first_ended.status, "end"),
        second_ended.session_id: (second_ended.status, "end"),
        failed.session_id: (failed.status, "error"),
        plain_ended.session_id: (plain_ended.status, "end"),
        telegram_id: (telegram_status, "end"),
    }
    for session_id, (status, wanted) in expected.items():
        assert status == wanted, (
            f"session {session_id} ended with {status!r}, expected {wanted!r}\n"
            f"{session_diagnostics(superadmin_client, session_id)}"
        )
    return SessionDataset(
        mixed_flow=mixed_flow,
        plain_flow=plain_flow,
        telegram_flow=telegram_flow,
        first_ended_id=first_ended.session_id,
        second_ended_id=second_ended.session_id,
        failed_id=failed.session_id,
        plain_ended_id=plain_ended.session_id,
        telegram_id=telegram_id,
    )
