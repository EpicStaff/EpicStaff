"""Browser journey in the flow editor: add a node and connect it, save, reload.

The flow starts as Start and End with no connection (made through the API, laid out far
apart). The journey adds a Python node from the canvas's right-click menu, drags Start's output
to its input and its output to End's input, saves, and checks the two connections on the
server and on the canvas after a reload.

Ports have no accessible names. The canvas library writes each port's id into
`data-f-output-id` / `data-f-input-id` as "<node id>_<port role>", so a port is found by its
role suffix. Connections need real pointer moves (the library tracks mousedown/move/up);
`drag_to` is not enough.
"""

import uuid

import pytest
from playwright.sync_api import Locator, Page, expect

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.flows import CreatedFlow, create_flow
from helpers.polling import poll

pytestmark = pytest.mark.ui

SAVE_TIMEOUT_SECONDS = 30
NODE_SPACING = 900
# Pointer moves between press and release: the canvas needs intermediate moves to see a drag.
DRAG_STEPS = 15
# Below the two nodes: empty canvas, away from where the new connections will run.
ADD_NODE_OFFSET_Y = 250


def unconnected_start_end_payload(graph_id: int, save_version: int) -> dict:
    return {
        "save_version": save_version,
        "start_node_list": [
            {
                "temp_id": str(uuid.uuid4()),
                "graph": graph_id,
                "variables": {},
                "metadata": {"position": {"x": 0, "y": 0}},
            }
        ],
        "end_node_list": [
            {
                "temp_id": str(uuid.uuid4()),
                "graph": graph_id,
                "output_map": {},
                "metadata": {"position": {"x": NODE_SPACING, "y": 0}},
            }
        ],
        "edge_list": [],
    }


def output_port(page: Page, role: str) -> Locator:
    return page.locator(f'[data-f-output-id$="_{role}"]')


def input_port(page: Page, role: str) -> Locator:
    return page.locator(f'[data-f-input-id$="_{role}"]')


def center(locator: Locator) -> tuple[float, float]:
    box = locator.bounding_box()
    assert box is not None, f"{locator} has no box on screen"
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def drag_connection(page: Page, source: Locator, target: Locator) -> None:
    source_x, source_y = center(source)
    target_x, target_y = center(target)
    page.mouse.move(source_x, source_y)
    page.mouse.down()
    page.mouse.move(target_x, target_y, steps=DRAG_STEPS)
    page.mouse.up()


def stored_edges(client: ApiClient, flow: CreatedFlow) -> tuple[set[tuple[int, int]], dict]:
    graph = client.get(f"/api/graphs/{flow.graph_id}/").json()
    return {(edge["start_node_id"], edge["end_node_id"]) for edge in graph["edge_list"]}, graph


def test_node_is_added_connected_and_saved(editor_page: Page, user_client: ApiClient) -> None:
    page = editor_page
    flow = create_flow(user_client, f"e2e-ui-editor-{unique_suffix()}", unconnected_start_end_payload)

    page.goto(f"/flows/{flow.graph_id}")
    expect(page.locator("app-flow-header").get_by_text(flow.created["name"], exact=True)).to_be_visible()
    start_output = output_port(page, "start-start")
    end_input = input_port(page, "end-in")
    expect(start_output).to_be_visible()
    expect(end_input).to_be_visible()

    start_x, start_y = center(start_output)
    end_x, _ = center(end_input)
    page.mouse.click((start_x + end_x) / 2, start_y + ADD_NODE_OFFSET_Y, button="right")
    page.get_by_role("dialog", name="Add node").get_by_role("button", name="Python Code Node").click()
    python_input = input_port(page, "python-in")
    python_output = output_port(page, "python-out")
    expect(python_input).to_be_visible()

    drag_connection(page, start_output, python_input)
    drag_connection(page, python_output, end_input)
    expect(page.locator("f-connection")).to_have_count(2)

    page.locator("app-flow-header").get_by_role("button", name="Save", exact=True).click()
    edges, graph = poll(
        lambda: stored_edges(user_client, flow),
        lambda stored: len(stored[0]) == 2,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"flow {flow.graph_id} to store two connections",
    )
    [start] = graph["start_node_list"]
    [python] = graph["python_node_list"]
    [end] = graph["end_node_list"]
    assert edges == {(start["id"], python["id"]), (python["id"], end["id"])}

    page.reload()
    expect(input_port(page, "python-in")).to_be_visible()
    expect(page.locator("f-connection")).to_have_count(2)
