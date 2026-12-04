"""Browser (Playwright) resources for the UI journeys.

superadmin_client + other_org + viewer_role_id -> ui_user
superadmin_client -> ui_editor_role_id -> editor_account -> editor_page -> editor_client
superadmin_client -> ui_no_use_role_id -> no_use_page (flows without the Use action)
  + viewer_role_id -> viewer_page
superadmin_client + bootstrap -> superadmin_page
user_client -> runnable_python_flow
browser_context_args: pytest-playwright settings for this stack

The UI journeys log in through the login page as their own users, never as the bootstrap
user: login is throttled per IP + email, and the API tests already use the bootstrap
user's logins. A browser session cannot be saved and reused either: refresh tokens are
single-use (rotated and blacklisted), so every journey logs in a fresh user of its own.
"""

from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from playwright.sync_api import Page, Playwright, expect

from helpers.api import BASE_URL, ApiClient
from helpers.bootstrap import (
    EMAIL_DOMAIN,
    FULL_CRUD,
    RUNNER_ROLE_PERMISSIONS,
    Bootstrap,
    new_password,
    unique_suffix,
)
from helpers.flows import CreatedFlow, create_flow
from helpers.payloads import python_flow_save_payload
from helpers.redaction import Secret, protect
from helpers.ui import log_in, switch_organization

# Controls the journeys use carry `data-test="..."` in the frontend; tests find them by it, not by wording.
TEST_ID_ATTRIBUTE = "data-test"
# A desktop window; journeys must not depend on the sidebar being expanded or collapsed.
VIEWPORT = {"width": 1440, "height": 900}
# How long `expect(...)` waits (Playwright's default is 5 s). Late in a full run the organization
# holds hundreds of test flows and sessions, and the lists take longer than 5 s to load.
UI_EXPECT_TIMEOUT_MS = 15_000
# Auto-starts for a new user who may apply the quickstart; it would cover the page.
QUICK_START_TOUR_KEY = "quick-start"
# The editor's Run starts a session with the Start node's saved variables.
PYTHON_FLOW_START_VARIABLES = {"a": 2, "b": 3}
# Canvas positions, as the editor saves them in each node's metadata. Without them every node
# sits at the same point and the top one covers the others.
NODE_SPACING = 400
# The API tests' runner role, widened for what only the UI journeys do: the tools pages, and
# deleting the LLM configs and secrets the settings journeys create.
UI_EDITOR_WIDER_PERMISSIONS = {
    "tools": FULL_CRUD,
    # Exporting a flow from its card.
    "flows": [*FULL_CRUD, "use", "export"],
    # The webhook trigger node panel and the webhook settings page read triggers.
    "webhooks": ["read"],
    "llm_configs": FULL_CRUD,
    # A secret is replaced, never updated: the API refuses `update` for secrets.
    "secrets": ["create", "read", "delete", "use"],
}
UI_EDITOR_PERMISSIONS = [
    *(
        permission
        for permission in RUNNER_ROLE_PERMISSIONS
        if permission["resource_type"] not in UI_EDITOR_WIDER_PERMISSIONS
    ),
    *(
        {"resource_type": resource_type, "actions": actions}
        for resource_type, actions in UI_EDITOR_WIDER_PERMISSIONS.items()
    ),
]
# The editor role's flows permissions without Use: such a user edits flows but may not add or change
# the trigger nodes (webhook, schedule, Telegram) that start runs on their own.
UI_NO_USE_PERMISSIONS = [
    {"resource_type": "flows", "actions": FULL_CRUD} if permission["resource_type"] == "flows" else permission
    for permission in UI_EDITOR_PERMISSIONS
]


@dataclass(frozen=True)
class UiCredentials:
    email: str
    password: Secret


@dataclass(frozen=True)
class UiUser:
    """A user for the browser journeys, a Viewer in the bootstrap org and in `other_org`."""

    email: str
    password: Secret
    home_org_name: str
    other_org_name: str


def create_ui_user(
    superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int, role_id: int
) -> tuple[UiCredentials, int]:
    """Create a user with `role_id` in the org and finish the auto-start tour; return it and its id.

    Logs in through the API exactly once (to finish the tour), so the journey's own login
    through the page is the second of the five a minute the throttle allows.
    """
    credentials = UiCredentials(email=f"e2e-ui-{unique_suffix()}@{EMAIL_DOMAIN}", password=new_password())
    user = superadmin_client.post(
        "/api/admin/users/",
        json={
            "email": credentials.email,
            "password": credentials.password,
            "organization_id": org_id,
            "role_id": role_id,
        },
        expect=201,
    ).json()
    login = protect(
        anonymous_client.post(
            "/api/auth/login/", json={"email": credentials.email, "password": credentials.password}
        ).json()
    )
    user_with_jwt = ApiClient.with_jwt(BASE_URL, login["access"], org_id)
    del login
    try:
        user_with_jwt.post(f"/api/profile/tours/{QUICK_START_TOUR_KEY}/complete/", expect=200)
    finally:
        user_with_jwt.close()
    return credentials, user["id"]


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args: dict, playwright: Playwright) -> dict:
    """`page.goto("/...")` goes to nginx, the same entry point a user reaches."""
    playwright.selectors.set_test_id_attribute(TEST_ID_ATTRIBUTE)
    expect.set_options(timeout=UI_EXPECT_TIMEOUT_MS)
    return {**browser_context_args, "base_url": BASE_URL, "viewport": VIEWPORT}


@pytest.fixture(scope="session")
def ui_user(
    superadmin_client: ApiClient,
    anonymous_client: ApiClient,
    org_id: int,
    other_org: dict,
    viewer_role_id: int,
) -> UiUser:
    """A Viewer of the bootstrap org who is also a Viewer of `other_org`."""
    credentials, user_id = create_ui_user(superadmin_client, anonymous_client, org_id, viewer_role_id)
    superadmin_client.post(
        "/api/admin/memberships/",
        json={"org_id": other_org["id"], "user_id": user_id, "role_id": viewer_role_id},
        expect=201,
    )
    home_org = superadmin_client.get(f"/api/admin/organizations/{org_id}/").json()
    return UiUser(
        email=credentials.email,
        password=credentials.password,
        home_org_name=home_org["name"],
        other_org_name=other_org["name"],
    )


@pytest.fixture(scope="session")
def ui_editor_role_id(superadmin_client: ApiClient, org_id: int) -> int:
    """A custom role for the editing journeys: UI_EDITOR_PERMISSIONS in the bootstrap org."""
    return superadmin_client.post(
        "/api/admin/roles/",
        json={"org_id": org_id, "name": f"E2E UI Editor {unique_suffix()}", "permissions": UI_EDITOR_PERMISSIONS},
        expect=201,
    ).json()["id"]


@pytest.fixture(scope="session")
def ui_no_use_role_id(superadmin_client: ApiClient, org_id: int) -> int:
    """A custom role like the UI editor's, but with flows: create, read, update, delete (no use)."""
    return superadmin_client.post(
        "/api/admin/roles/",
        json={"org_id": org_id, "name": f"E2E UI No Use {unique_suffix()}", "permissions": UI_NO_USE_PERMISSIONS},
        expect=201,
    ).json()["id"]


@pytest.fixture
def no_use_page(
    page: Page,
    superadmin_client: ApiClient,
    anonymous_client: ApiClient,
    org_id: int,
    ui_no_use_role_id: int,
) -> Page:
    """The page, logged in as a fresh user who may edit flows but not use them."""
    credentials, _ = create_ui_user(superadmin_client, anonymous_client, org_id, ui_no_use_role_id)
    log_in(page, credentials.email, credentials.password)
    return page


@pytest.fixture
def editor_account(
    superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int, ui_editor_role_id: int
) -> tuple[UiCredentials, int]:
    """A fresh user with the UI editor role (not logged in on the page): its credentials and id."""
    return create_ui_user(superadmin_client, anonymous_client, org_id, ui_editor_role_id)


@pytest.fixture
def editor_page(page: Page, editor_account: tuple[UiCredentials, int]) -> Page:
    """The page, logged in as a fresh user with the UI editor role (flows, agents, tools, knowledge)."""
    credentials, _ = editor_account
    log_in(page, credentials.email, credentials.password)
    return page


@pytest.fixture
def editor_client(
    editor_page: Page, editor_account: tuple[UiCredentials, int], anonymous_client: ApiClient, org_id: int
) -> Iterator[ApiClient]:
    """An API client acting as the editor the page is logged in as.

    For what only its author sees (saved filter presets). One more login of that user's email:
    the throttle allows five a minute, and this journey has used two by now.
    """
    credentials, _ = editor_account
    login = protect(
        anonymous_client.post(
            "/api/auth/login/", json={"email": credentials.email, "password": credentials.password}, expect=200
        ).json()
    )
    client = ApiClient.with_jwt(BASE_URL, login["access"], org_id)
    del login
    try:
        yield client
    finally:
        client.close()


@pytest.fixture
def superadmin_page(page: Page, superadmin_client: ApiClient, bootstrap: Bootstrap) -> Page:
    """The page, logged in as the bootstrap superadmin, active in the bootstrap organization.

    Only a superadmin creates users and orgs. The superadmin also works in the other
    organizations the suite creates, and logs back in to the last one used; the admin lists
    filter by the active organization, so the journey switches to the bootstrap one.
    Each such journey is one more login of the superadmin's email (5 a minute allowed), so keep
    them few.
    """
    superadmin_client.post(f"/api/profile/tours/{QUICK_START_TOUR_KEY}/complete/", expect=200)
    home_organization = superadmin_client.get(f"/api/admin/organizations/{bootstrap.org_id}/").json()
    log_in(page, bootstrap.superadmin_email, bootstrap.superadmin_password)
    switch_organization(page, home_organization["name"])
    return page


@pytest.fixture
def viewer_account(
    superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int, viewer_role_id: int
) -> tuple[UiCredentials, int]:
    """A fresh user with the built-in Viewer role (not logged in on the page): its credentials and id."""
    return create_ui_user(superadmin_client, anonymous_client, org_id, viewer_role_id)


@pytest.fixture
def viewer_page(page: Page, viewer_account: tuple[UiCredentials, int]) -> Page:
    """The page, logged in as a fresh user with the built-in Viewer role."""
    credentials, _ = viewer_account
    log_in(page, credentials.email, credentials.password)
    return page


def runnable_python_flow_save_payload(graph_id: int, save_version: int) -> dict:
    """Flow A laid out left to right, with its inputs stored on the Start node so the editor's Run needs no input."""
    payload = python_flow_save_payload(graph_id, save_version)
    payload["start_node_list"][0]["variables"] = dict(PYTHON_FLOW_START_VARIABLES)
    nodes = [*payload["start_node_list"], *payload["python_node_list"], *payload["end_node_list"]]
    for index, node in enumerate(nodes):
        node["metadata"] = {"position": {"x": index * NODE_SPACING, "y": 0}}
    return payload


@pytest.fixture
def runnable_python_flow(user_client: ApiClient) -> CreatedFlow:
    """Flow A (Start -> Python `a + b` -> End) in the bootstrap org, runnable from the editor."""
    return create_flow(user_client, f"e2e-ui-flow-{unique_suffix()}", runnable_python_flow_save_payload)
