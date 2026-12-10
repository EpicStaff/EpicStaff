"""Browser (Playwright) resources for the UI journeys.

superadmin_client + other_org + viewer_role_id -> ui_user
superadmin_client -> ui_editor_role_id -> editor_account -> editor_login -> editor_page
  editor_account -> editor_client
superadmin_client -> ui_no_use_role_id -> no_use_page (flows without the Use action)
  + viewer_role_id -> viewer_account -> viewer_page
superadmin_client + bootstrap -> superadmin_page
user_client -> runnable_python_flow
browser_context_args: pytest-playwright settings for this stack

Login is throttled three ways: 5 a minute per IP + email, 20 a minute per IP and 30 an hour
per email. Every journey runs from the same IP, so a login per journey runs into the per-IP
limit once the journeys are quick. So each role's user is created and logged in on the page
once per session, and its later journeys resume that login (`BrowserLogin`). The UI journeys
never use the bootstrap user, whose logins the API tests use.
"""

import logging
from collections.abc import Iterator
from dataclasses import dataclass, field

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
from helpers.redaction import Secret, protect, register_secret
from helpers.ui import log_in, switch_organization

logger = logging.getLogger(__name__)

# Controls the journeys use carry `data-test="..."` in the frontend; tests find them by it, not by wording.
TEST_ID_ATTRIBUTE = "data-test"
# A desktop window; journeys must not depend on the sidebar being expanded or collapsed.
VIEWPORT = {"width": 1440, "height": 900}
# How long `expect(...)` waits (Playwright's default is 5 s). Late in a full run the organization
# holds hundreds of test flows and sessions, and the lists take longer than 5 s to load.
UI_EXPECT_TIMEOUT_MS = 15_000
# Shown on every page of the signed-in app, never on the login page.
SIGNED_IN_MARKER_TEST_ID = "account-menu-button"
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


@dataclass
class BrowserLogin:
    """A user's login on the page, carried from one journey to the next.

    The app keeps the access token in memory only and gets a new one from the refresh cookie on
    every page load; each refresh replaces the cookie and refuses the old one from then on. So a
    journey resumes from the cookies the previous journey of this user ended with, and hands its
    own on when it ends. Only the first journey, or one after the chain broke (the cookie expired
    after 30 idle minutes, or a refresh was cut off when a journey ended), logs in on the page.
    """

    email: str
    password: Secret
    cookies: list[dict] = field(default_factory=list, repr=False)

    def resume(self, page: Page) -> None:
        """Sign the page in as this user, by the cookies kept from the last journey if they still work."""
        if self.cookies:
            page.context.add_cookies(self.cookies)
            page.goto("/")
            signed_in = page.get_by_test_id(SIGNED_IN_MARKER_TEST_ID).first
            login_form = page.get_by_test_id("login-submit-button")
            expect(signed_in.or_(login_form)).to_be_visible()
            if signed_in.is_visible():
                return
            logger.warning("the kept login of %s no longer works; logging in on the page again", self.email)
        log_in(page, self.email, self.password)

    def keep(self, page: Page) -> None:
        """Remember the page's cookies, the refresh cookie among them, for this user's next journey."""
        cookies = page.context.cookies()
        for cookie in cookies:
            register_secret(cookie["value"])
        self.cookies = cookies


def signed_in_page(page: Page, login: BrowserLogin) -> Iterator[Page]:
    """The page signed in as the login's user for one journey; keeps the login for the next one."""
    login.resume(page)
    try:
        yield page
    finally:
        login.keep(page)


def create_ui_user(
    superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int, role_id: int
) -> tuple[UiCredentials, int]:
    """Create a user with `role_id` in the org and finish the auto-start tour; return it and its id.

    Logs in through the API exactly once, to finish the tour before the page is opened.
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


@pytest.fixture(scope="session")
def no_use_login(
    superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int, ui_no_use_role_id: int
) -> BrowserLogin:
    """The login of a user who may edit flows but not use them."""
    credentials, _ = create_ui_user(superadmin_client, anonymous_client, org_id, ui_no_use_role_id)
    return BrowserLogin(email=credentials.email, password=credentials.password)


@pytest.fixture
def no_use_page(page: Page, no_use_login: BrowserLogin) -> Iterator[Page]:
    """The page, signed in as the user who may edit flows but not use them."""
    yield from signed_in_page(page, no_use_login)


@pytest.fixture(scope="session")
def editor_account(
    superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int, ui_editor_role_id: int
) -> tuple[UiCredentials, int]:
    """The user with the UI editor role, shared by the editing journeys: its credentials and id."""
    return create_ui_user(superadmin_client, anonymous_client, org_id, ui_editor_role_id)


@pytest.fixture(scope="session")
def editor_login(editor_account: tuple[UiCredentials, int]) -> BrowserLogin:
    credentials, _ = editor_account
    return BrowserLogin(email=credentials.email, password=credentials.password)


@pytest.fixture
def editor_page(page: Page, editor_login: BrowserLogin) -> Iterator[Page]:
    """The page, signed in as the user with the UI editor role (flows, agents, tools, knowledge)."""
    yield from signed_in_page(page, editor_login)


@pytest.fixture(scope="session")
def editor_client(
    editor_account: tuple[UiCredentials, int], anonymous_client: ApiClient, org_id: int
) -> Iterator[ApiClient]:
    """An API client acting as the editor `editor_page` is signed in as.

    For what only its author sees (saved filter presets). One login of that user's email per
    session; e2e.env makes the access token outlive the run.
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


@pytest.fixture(scope="session")
def superadmin_login(superadmin_client: ApiClient, bootstrap: Bootstrap) -> BrowserLogin:
    """The bootstrap superadmin's login on the page, with Quick Start already completed."""
    superadmin_client.post(f"/api/profile/tours/{QUICK_START_TOUR_KEY}/complete/", expect=200)
    return BrowserLogin(email=bootstrap.superadmin_email, password=bootstrap.superadmin_password)


@pytest.fixture
def superadmin_page(
    page: Page, superadmin_client: ApiClient, bootstrap: Bootstrap, superadmin_login: BrowserLogin
) -> Iterator[Page]:
    """The page, signed in as the bootstrap superadmin, active in the bootstrap organization.

    Only a superadmin creates users and orgs. The superadmin also works in the other
    organizations the suite creates, and the app opens the last one used; the admin lists
    filter by the active organization, so the journey switches to the bootstrap one.
    """
    home_organization = superadmin_client.get(f"/api/admin/organizations/{bootstrap.org_id}/").json()
    superadmin_login.resume(page)
    try:
        switch_organization(page, home_organization["name"])
        yield page
    finally:
        superadmin_login.keep(page)


@pytest.fixture(scope="session")
def viewer_account(
    superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int, viewer_role_id: int
) -> tuple[UiCredentials, int]:
    """The user with the built-in Viewer role, shared by the viewing journeys: its credentials and id."""
    return create_ui_user(superadmin_client, anonymous_client, org_id, viewer_role_id)


@pytest.fixture(scope="session")
def viewer_login(viewer_account: tuple[UiCredentials, int]) -> BrowserLogin:
    credentials, _ = viewer_account
    return BrowserLogin(email=credentials.email, password=credentials.password)


@pytest.fixture
def viewer_page(page: Page, viewer_login: BrowserLogin) -> Iterator[Page]:
    """The page, signed in as the user with the built-in Viewer role."""
    yield from signed_in_page(page, viewer_login)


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
