"""Browser journeys for flows: the flow list, the editor and running a flow from the editor.

Flows that a journey only opens are created through the API (`runnable_python_flow`); the
browser is spent on what the journey checks. Every journey logs in a fresh user.
"""

import re

import pytest
from playwright.sync_api import Locator, Page, expect

from helpers.api import ApiClient, page_results
from helpers.bootstrap import unique_suffix
from helpers.flows import CreatedFlow
from helpers.payloads import PYTHON_NODE_NAME
from helpers.polling import poll, wait_for_session_status

pytestmark = pytest.mark.ui

# A flow A run takes a few seconds; the first python run of a fresh stack may build its venv.
RUN_COMPLETION_TIMEOUT_MILLISECONDS = 180_000
# The session status follows the last message closely; this only covers the update's lag.
SESSION_STATUS_TIMEOUT_SECONDS = 30
# A bulk save answers in well under a second; the budget covers a busy stack.
SAVE_TIMEOUT_SECONDS = 30
FLOW_ID_URL = re.compile(r"/flows/(\d+)$")


def flow_card(page: Page, flow_name: str) -> Locator:
    """The flow's card in the flow list, found by the button that carries its name."""
    return page.locator("app-flow-card").filter(has=page.get_by_role("button", name=flow_name, exact=True))


def open_card_menu_item(page: Page, flow_name: str, item: str) -> None:
    flow_card(page, flow_name).get_by_role("button", name="Options").click()
    page.get_by_role("menuitem", name=item).click()


def open_flow(page: Page, flow: CreatedFlow) -> None:
    page.goto(f"/flows/{flow.graph_id}")
    # The header shows the flow's name once the editor has loaded; absence checks come after it.
    expect(page.locator("app-flow-header").get_by_text(flow.created["name"], exact=True)).to_be_visible()


def editor_header(page: Page) -> Locator:
    return page.locator("app-flow-header")


def canvas_node(page: Page, node_name: str) -> Locator:
    """A node on the canvas (the canvas gives each node the `group` role)."""
    return page.get_by_role("group").filter(has_text=node_name)


def test_flow_is_created_renamed_and_deleted_from_the_list(editor_page: Page, user_client: ApiClient) -> None:
    page = editor_page
    name = f"e2e-ui-created-{unique_suffix()}"
    new_name = f"e2e-ui-renamed-{unique_suffix()}"

    page.goto("/flows")
    page.get_by_role("button", name="Create flow").click()
    page.get_by_label("Flow Name").fill(name)
    page.get_by_role("button", name="Create", exact=True).click()
    expect(page).to_have_url(FLOW_ID_URL)
    graph_id = int(FLOW_ID_URL.search(page.url).group(1))
    assert user_client.get(f"/api/graphs/{graph_id}/").json()["name"] == name

    page.goto("/flows")
    open_card_menu_item(page, name, "Edit")
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Flow Name").fill(new_name)
    dialog.get_by_role("button", name="Save").click()
    expect(flow_card(page, new_name)).to_be_visible()
    expect(flow_card(page, name)).to_have_count(0)
    assert user_client.get(f"/api/graphs/{graph_id}/").json()["name"] == new_name

    open_card_menu_item(page, new_name, "Delete")
    page.get_by_role("dialog").get_by_role("button", name="Delete").click()
    expect(flow_card(page, new_name)).to_have_count(0)
    user_client.get(f"/api/graphs/{graph_id}/", expect=404)


def test_node_renamed_in_the_editor_is_saved(
    editor_page: Page, user_client: ApiClient, runnable_python_flow: CreatedFlow
) -> None:
    page = editor_page
    new_node_name = f"e2e_python_renamed_{unique_suffix()}"

    open_flow(page, runnable_python_flow)
    canvas_node(page, PYTHON_NODE_NAME).click()
    panel = page.get_by_role("complementary", name=re.compile(re.escape(PYTHON_NODE_NAME)))
    panel.get_by_label("Node Name").fill(new_node_name)
    panel.get_by_role("button", name="Save").click()
    editor_header(page).get_by_role("button", name="Save", exact=True).click()

    # The save toast disappears after a few seconds, so the stored flow is the signal.
    poll(
        lambda: user_client.get(f"/api/graphs/{runnable_python_flow.graph_id}/").json(),
        lambda graph: [node["node_name"] for node in graph["python_node_list"]] == [new_node_name],
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"flow {runnable_python_flow.graph_id} to store the renamed node",
    )
    page.reload()
    expect(canvas_node(page, new_node_name)).to_be_visible()


def test_flow_runs_to_completion_from_the_editor(
    editor_page: Page, user_client: ApiClient, runnable_python_flow: CreatedFlow
) -> None:
    page = editor_page

    open_flow(page, runnable_python_flow)
    editor_header(page).get_by_role("button", name="Run").click()
    # The sessions panel lists the run's messages; the End node's `finished` is the last one.
    expect(page.get_by_text(re.compile(r"__end_node__\s*finished")).first).to_be_visible(
        timeout=RUN_COMPLETION_TIMEOUT_MILLISECONDS
    )

    [session] = page_results(
        user_client.get("/api/sessions/", params={"graph_id": runnable_python_flow.graph_id}).json()
    )
    assert wait_for_session_status(user_client, session["id"], SESSION_STATUS_TIMEOUT_SECONDS) == "end"
    # a + b from the Start node's variables: a broken python node that still ends would fail here.
    status_data = user_client.get(f"/api/sessions/{session['id']}/").json()["status_data"]
    assert status_data["variables"]["result"] == {"sum": 5}


def test_viewer_opens_a_flow_read_only(viewer_page: Page, runnable_python_flow: CreatedFlow) -> None:
    page = viewer_page

    open_flow(page, runnable_python_flow)
    expect(canvas_node(page, PYTHON_NODE_NAME)).to_be_visible()
    expect(editor_header(page).get_by_role("button", name="Save", exact=True)).to_have_count(0)
    expect(editor_header(page).get_by_role("button", name="Run")).to_have_count(0)
