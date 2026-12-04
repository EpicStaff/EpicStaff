"""Key-value node end to end: a flow writes to a key-value table, the next run reads it back.

A table is created through the API (superadmin: the test user's role holds no
`key_value_tables` permission, which saving a Key-Value node needs). The write flow stores
`variables.message` under the key `greeting`; the read flow reads that key into
`variables.stored`. After the write run the table holds the entry, written by the session;
a second write overwrites it, and a later read run sees the newest value. A key that was never
written reads as null and is reported as not found.
"""

import functools
from collections.abc import Callable

import pytest

from helpers.api import ApiClient, page_results
from helpers.bootstrap import unique_suffix
from helpers.control_flows import (
    KEY_VALUE_NODE_NAME,
    FinishedRun,
    key_value_save_payload,
    messages_of_type,
    run_flow_to_end,
    runtime_names,
)
from helpers.flows import CreatedFlow, create_flow

ENTRY_KEY = "greeting"
MISSING_KEY = "never_written"


def create_key_value_flow(
    client: ApiClient, table: dict, mode: str, entries: list[dict], output_map: dict
) -> CreatedFlow:
    return create_flow(
        client,
        f"e2e-key-value-{mode}-{unique_suffix()}",
        functools.partial(
            key_value_save_payload, table_id=table["id"], mode=mode, entries=entries, output_map=output_map
        ),
    )


@pytest.fixture
def table(key_value_table: Callable[[], dict]) -> dict:
    return key_value_table()


@pytest.fixture
def write_flow(superadmin_client: ApiClient, table: dict) -> CreatedFlow:
    return create_key_value_flow(
        superadmin_client,
        table,
        "write",
        [{"key": ENTRY_KEY, "value": "variables.message"}],
        {"message": "variables.message"},
    )


@pytest.fixture
def read_flow(superadmin_client: ApiClient, table: dict) -> CreatedFlow:
    return create_key_value_flow(
        superadmin_client,
        table,
        "read",
        [
            {"key": ENTRY_KEY, "value": "variables.stored"},
            {"key": MISSING_KEY, "value": "variables.absent"},
        ],
        {"stored": "variables.stored", "absent": "variables.absent"},
    )


def table_entries(client: ApiClient, table: dict) -> dict[str, object]:
    """Key -> full value of every entry of the table."""
    rows = page_results(client.get("/api/key-value-table-entries/", params={"table": table["id"]}).json())
    return {row["key"]: client.get(f"/api/key-value-table-entries/{row['id']}/").json()["value"] for row in rows}


def key_value_message(flow: CreatedFlow, run: FinishedRun) -> dict:
    node_name = runtime_names(flow, "key_value_node_list")[KEY_VALUE_NODE_NAME]
    [message] = messages_of_type(run.messages, "key_value", node_name)
    return message["message_data"]


def test_write_run_stores_the_value_in_the_table(
    superadmin_client: ApiClient, table: dict, write_flow: CreatedFlow
) -> None:
    assert table_entries(superadmin_client, table) == {}

    run = run_flow_to_end(superadmin_client, write_flow.graph_id, {"message": "hello"})

    assert run.final_variables["message"] == "hello"
    assert table_entries(superadmin_client, table) == {ENTRY_KEY: "hello"}
    message = key_value_message(write_flow, run)
    assert message["mode"] == "write"
    assert message["table_id"] == table["id"]
    [entry] = message["entries"]
    assert (entry["key"], entry["path"], entry["created"], entry["value"]) == (
        ENTRY_KEY,
        "variables.message",
        True,
        "hello",
    )


def test_next_run_reads_the_stored_value(
    superadmin_client: ApiClient, table: dict, write_flow: CreatedFlow, read_flow: CreatedFlow
) -> None:
    run_flow_to_end(superadmin_client, write_flow.graph_id, {"message": "hello"})

    run = run_flow_to_end(superadmin_client, read_flow.graph_id, {})

    assert run.final_variables["stored"] == "hello"
    assert run.final_variables["absent"] is None
    message = key_value_message(read_flow, run)
    assert message["mode"] == "read"
    found = {entry["key"]: entry["found"] for entry in message["entries"]}
    assert found == {ENTRY_KEY: True, MISSING_KEY: False}


def test_second_write_overwrites_and_the_next_read_sees_it(
    superadmin_client: ApiClient, table: dict, write_flow: CreatedFlow, read_flow: CreatedFlow
) -> None:
    run_flow_to_end(superadmin_client, write_flow.graph_id, {"message": "first"})

    second = run_flow_to_end(superadmin_client, write_flow.graph_id, {"message": "second"})

    [entry] = key_value_message(write_flow, second)["entries"]
    assert entry["created"] is False
    assert table_entries(superadmin_client, table) == {ENTRY_KEY: "second"}
    read = run_flow_to_end(superadmin_client, read_flow.graph_id, {})
    assert read.final_variables["stored"] == "second"
