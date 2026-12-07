"""Decision table node end to end: a table with two condition groups routes to one of three Python nodes.

Start -> Decision table -> (`e2e_route_high` | `e2e_route_negative` | `e2e_route_between`) -> End.
Group `high` is a simple group (`score >= 10`), group `negative` a complex one (`score < 0`),
checked in that order; no match takes the table's default node. Each Python node writes its own
name to `variables.route`, so the final variables and the `python` messages show which branch
ran. The table stops at the first matching group, so a later group leaves no message.
"""

import pytest

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.control_flows import (
    DECISION_TABLE_NAME,
    FinishedRun,
    decision_table_save_payload,
    executed_python_node_names,
    messages_of_type,
    run_flow_to_end,
    runtime_names,
)
from helpers.flows import CreatedFlow, create_flow


@pytest.fixture(scope="module")
def decision_table_flow(user_client: ApiClient) -> CreatedFlow:
    return create_flow(user_client, f"e2e-decision-table-{unique_suffix()}", decision_table_save_payload)


def group_results(run: FinishedRun, table_runtime_name: str) -> list[tuple[str, bool]]:
    """(group name, matched) of every condition group the table evaluated, in order."""
    messages = sorted(messages_of_type(run.messages, "condition_group", table_runtime_name), key=lambda m: m["id"])
    return [(message["message_data"]["group_name"], message["message_data"]["result"]) for message in messages]


def assert_only_branch_ran(flow: CreatedFlow, run: FinishedRun, branch: str, expected_groups: list) -> None:
    python_names = runtime_names(flow, "python_node_list")
    table_name = runtime_names(flow, "decision_table_node_list")[DECISION_TABLE_NAME]
    assert executed_python_node_names(run.messages) == {python_names[branch]}
    assert run.final_variables["route"] == branch
    assert group_results(run, table_name) == expected_groups
    [finish] = messages_of_type(run.messages, "finish", table_name)
    assert finish["message_data"]["output"] == python_names[branch]


def test_table_is_saved_with_its_routing(decision_table_flow: CreatedFlow) -> None:
    [table] = decision_table_flow.saved["decision_table_node_list"]
    python_ids = {node["node_name"]: node["id"] for node in decision_table_flow.saved["python_node_list"]}
    assert table["default_next_node_id"] == python_ids["e2e_route_between"]
    groups = {group["group_name"]: group for group in table["condition_groups"]}
    assert groups["high"]["next_node_id"] == python_ids["e2e_route_high"]
    assert groups["negative"]["next_node_id"] == python_ids["e2e_route_negative"]
    assert groups["high"]["group_type"] == "simple"
    assert [condition["condition"] for condition in groups["high"]["conditions"]] == ['variables["score"] >= 10']
    assert groups["negative"]["expression"] == 'variables["score"] < 0'


def test_first_group_routes_to_its_node(user_client: ApiClient, decision_table_flow: CreatedFlow) -> None:
    run = run_flow_to_end(user_client, decision_table_flow.graph_id, {"score": 15})
    assert_only_branch_ran(decision_table_flow, run, "e2e_route_high", [("high", True)])


def test_second_group_routes_when_the_first_does_not_match(
    user_client: ApiClient, decision_table_flow: CreatedFlow
) -> None:
    run = run_flow_to_end(user_client, decision_table_flow.graph_id, {"score": -3})
    assert_only_branch_ran(decision_table_flow, run, "e2e_route_negative", [("high", False), ("negative", True)])


def test_no_match_takes_the_default_route(user_client: ApiClient, decision_table_flow: CreatedFlow) -> None:
    run = run_flow_to_end(user_client, decision_table_flow.graph_id, {"score": 5})
    assert_only_branch_ran(decision_table_flow, run, "e2e_route_between", [("high", False), ("negative", False)])
