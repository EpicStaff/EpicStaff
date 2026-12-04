"""Scheduled trigger: a flow starts on its own at its start time, then switches its schedule off.

The schedule node (the entrypoint, no Start node) is saved active with a start a few seconds
ahead, a 30-second interval and "stop after one run". Django publishes it to the manager on
save; the manager fires at the start time and Django starts the run. After its one run the
node deactivates itself, so it does not keep firing during the rest of the suite.
Created as the superadmin: saving trigger nodes needs `flows:use`.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest

from helpers.api import ApiClient, page_results
from helpers.bootstrap import unique_suffix
from helpers.flows import CreatedFlow, create_flow
from fixtures.ui import NODE_SPACING
from helpers.polling import poll, session_diagnostics, wait_for_session_status

# Far enough ahead that the save and the publish to the manager are done before it.
START_DELAY_SECONDS = 15
INTERVAL_SECONDS = 30
# Start delay + a missed tick at worst + run admission and session start.
FIRST_RUN_TIMEOUT_SECONDS = 120
RUN_TIMEOUT_SECONDS = 120


@dataclass(frozen=True)
class ScheduledRun:
    flow: CreatedFlow
    session: dict


def scheduled_flow_payload(graph_id: int, save_version: int, start: datetime) -> dict:
    schedule_temp_id = str(uuid.uuid4())
    end_temp_id = str(uuid.uuid4())
    return {
        "save_version": save_version,
        "schedule_trigger_node_list": [
            {
                "temp_id": schedule_temp_id,
                "graph": graph_id,
                "node_name": "e2e_schedule",
                "is_active": True,
                "metadata": {"position": {"x": 0, "y": 0}},
                "schedule": {
                    "run_mode": "repeat",
                    "timezone": "UTC",
                    "start_date_time": start.isoformat(),
                    "interval": {"every": INTERVAL_SECONDS, "unit": "seconds"},
                    "end": {"type": "after_n_runs", "max_runs": 1},
                },
            }
        ],
        "end_node_list": [
            {
                "temp_id": end_temp_id,
                "graph": graph_id,
                "output_map": {},
                "metadata": {"position": {"x": NODE_SPACING, "y": 0}},
            }
        ],
        "edge_list": [{"graph": graph_id, "start_temp_id": schedule_temp_id, "end_temp_id": end_temp_id}],
    }


def schedule_sessions(client: ApiClient, flow: CreatedFlow) -> list[dict]:
    return page_results(
        client.get("/api/sessions/", params={"graph_id": flow.graph_id, "trigger_type": "schedule"}).json()
    )


@pytest.fixture(scope="module")
def scheduled_run(superadmin_client: ApiClient) -> ScheduledRun:
    """Save the scheduled flow and wait for the run the schedule starts on its own."""
    start = datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=START_DELAY_SECONDS)
    flow = create_flow(
        superadmin_client,
        f"e2e-schedule-{unique_suffix()}",
        lambda graph_id, save_version: scheduled_flow_payload(graph_id, save_version, start),
    )
    sessions = poll(
        lambda: schedule_sessions(superadmin_client, flow),
        lambda found: len(found) >= 1,
        timeout=FIRST_RUN_TIMEOUT_SECONDS,
        describe=f"the schedule of flow {flow.graph_id} to start a run",
    )
    assert len(sessions) == 1, f"one scheduled run expected, got {len(sessions)}: {sessions}"
    return ScheduledRun(flow=flow, session=sessions[0])


def test_schedule_starts_a_run_on_its_own(superadmin_client: ApiClient, scheduled_run: ScheduledRun) -> None:
    session_id = scheduled_run.session["id"]
    status = wait_for_session_status(superadmin_client, session_id, RUN_TIMEOUT_SECONDS)
    assert status == "end", session_diagnostics(superadmin_client, session_id)


def test_schedule_switches_itself_off_after_its_last_run(
    superadmin_client: ApiClient, scheduled_run: ScheduledRun
) -> None:
    def schedule_node() -> dict:
        graph = superadmin_client.get(f"/api/graphs/{scheduled_run.flow.graph_id}/").json()
        [node] = graph["schedule_trigger_node_list"]
        return node

    node = poll(
        schedule_node,
        lambda current: current["is_active"] is False,
        timeout=RUN_TIMEOUT_SECONDS,
        describe="the schedule to deactivate after its one run",
    )
    assert node["current_runs"] == 1, node
    assert len(schedule_sessions(superadmin_client, scheduled_run.flow)) == 1
