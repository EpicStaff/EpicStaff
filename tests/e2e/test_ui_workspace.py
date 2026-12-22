"""Browser journeys for workspace admin, as the superadmin: users, roles, organizations.

Only a superadmin creates users and organizations, so these journeys log in as the bootstrap
superadmin. The admin tables have no row roles: a journey narrows a list with its search box
until one row is left, then uses that row's buttons. The user whose account is changed is
created through the API, except the journey that creates, edits and deletes one in the dialogs.
Every step is checked through the admin API.

Search boxes, buttons and selects carry their test id on the component's tag: the journeys
click or fill the `input` / `button` inside it.
"""


import pytest
from playwright.sync_api import Locator, Page, expect

from helpers.api import ApiClient, page_results
from helpers.bootstrap import EMAIL_DOMAIN, new_password, unique_suffix
from helpers.polling import poll

pytestmark = pytest.mark.ui

SAVE_TIMEOUT_SECONDS = 30


def admin_user(client: ApiClient, email: str) -> dict:
    users = page_results(client.get("/api/admin/users/", params={"search": email}).json())
    [user] = [user for user in users if user["email"] == email]
    return user


def membership_role_names(client: ApiClient, email: str) -> dict[str, str]:
    """Organization name -> role name of the user's memberships, as the admin API stores them.

    Empty while no user has `email` yet, so a poll for a user being created keeps waiting.
    """
    return {
        membership["organization"]["name"]: membership["role"]["name"]
        for user in users_with_email(client, email)
        for membership in user["memberships"]
    }


def users_with_email(client: ApiClient, email: str) -> list[dict]:
    users = page_results(client.get("/api/admin/users/", params={"search": email}).json())
    return [user for user in users if user["email"] == email]


def choose_role_for_organization(page: Page, dialog: Locator, organization_name: str, role_label: str) -> None:
    """Search the user dialog's table down to the organization's row, then pick the role in it.

    Picking a role ticks the row. Options can carry a badge next to the name, so the option is
    matched by the element that holds exactly the role's name.
    """
    dialog.get_by_test_id("user-dialog-organization-search-input").locator("input").fill(organization_name)
    role_select = dialog.get_by_test_id("user-dialog-role-select")
    expect(role_select).to_have_count(1)
    role_select.get_by_test_id("select-trigger").click()
    page.get_by_test_id("select-option").filter(has=page.get_by_text(role_label, exact=True)).click()


def role_actions(client: ApiClient, role_id: int) -> dict[str, set[str]]:
    role = client.get(f"/api/admin/roles/{role_id}/").json()
    return {entry["resource_type"]: set(entry["actions"]) for entry in role["permissions"]}


def roles_named(client: ApiClient, name: str) -> list[dict]:
    roles = page_results(client.get("/api/admin/roles/", params={"search": name}).json())
    return [role for role in roles if role["name"] == name]


def organizations_named(client: ApiClient, name: str) -> list[dict]:
    organizations = page_results(client.get("/api/admin/organizations/", params={"search": name}).json())
    return [organization for organization in organizations if organization["name"] == name]


def test_user_account_is_deactivated_and_reactivated(
    superadmin_page: Page, superadmin_client: ApiClient, org_id: int, viewer_role_id: int
) -> None:
    page = superadmin_page
    email = f"e2e-ui-admin-target-{unique_suffix()}@{EMAIL_DOMAIN}"
    superadmin_client.post(
        "/api/admin/users/",
        json={"email": email, "password": new_password(), "organization_id": org_id, "role_id": viewer_role_id},
        expect=201,
    )

    page.goto("/workspace/users")
    page.get_by_test_id("users-search-input").locator("input").fill(email)
    expect(page.get_by_text(email, exact=True)).to_be_visible()
    # The search runs on the server after a pause; wait until it has left this one row.
    expect(page.get_by_test_id("users-deactivate-button")).to_have_count(1)

    page.get_by_test_id("users-deactivate-button").locator("button").click()
    page.get_by_test_id("confirm-dialog").get_by_test_id("confirm-dialog-confirm-button").locator("button").click()
    poll(
        lambda: admin_user(superadmin_client, email),
        lambda user: user["is_active"] is False,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"{email} to be deactivated",
    )

    page.get_by_test_id("users-reactivate-button").locator("button").click()
    page.get_by_test_id("confirm-dialog").get_by_test_id("confirm-dialog-confirm-button").locator("button").click()
    poll(
        lambda: admin_user(superadmin_client, email),
        lambda user: user["is_active"] is True,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"{email} to be reactivated",
    )


def test_role_is_created_edited_and_deleted(superadmin_page: Page, superadmin_client: ApiClient, org_id: int) -> None:
    page = superadmin_page
    name = f"E2E UI Role {unique_suffix()}"
    organization_name = superadmin_client.get(f"/api/admin/organizations/{org_id}/").json()["name"]

    page.goto("/workspace/roles")
    page.get_by_test_id("roles-create-button").locator("button").click()
    dialog = page.get_by_test_id("role-dialog")
    expect(dialog.get_by_test_id("role-dialog-name-input")).to_be_visible()
    # With one organization the dialog preselects it and offers no choice: a run of only these
    # journeys (`-k workspace`) has one; a full run has more. The dialog has rendered (the name
    # input is visible), so the count is settled.
    organization_choice = dialog.get_by_test_id("role-dialog-organization-select")
    if organization_choice.count():
        organization_choice.get_by_test_id("select-trigger").click()
        page.get_by_test_id("select-option").filter(has_text=organization_name).click()
    dialog.get_by_test_id("role-dialog-name-input").locator("input").fill(name)
    dialog.get_by_test_id("role-permission-flows-read").locator("input").check()
    dialog.get_by_test_id("role-dialog-save-button").locator("button").click()

    [role] = poll(
        lambda: roles_named(superadmin_client, name),
        lambda found: len(found) == 1,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"role {name} to be created",
    )
    assert "read" in role_actions(superadmin_client, role["id"]).get("flows", set())

    page.get_by_test_id("roles-search-input").locator("input").fill(name)
    expect(page.get_by_test_id("roles-edit-button")).to_have_count(1)
    page.get_by_test_id("roles-edit-button").locator("button").click()
    edit_dialog = page.get_by_test_id("role-dialog")
    edit_dialog.get_by_test_id("role-permission-agents-read").locator("input").check()
    edit_dialog.get_by_test_id("role-dialog-save-button").locator("button").click()
    poll(
        lambda: role_actions(superadmin_client, role["id"]),
        lambda actions: "read" in actions.get("agents", set()),
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"role {role['id']} to gain agents read",
    )

    page.get_by_test_id("roles-delete-button").locator("button").click()
    page.get_by_test_id("confirm-dialog").get_by_test_id("confirm-dialog-confirm-button").locator("button").click()
    poll(
        lambda: roles_named(superadmin_client, name),
        lambda found: not found,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"role {name} to be deleted",
    )


def test_organization_is_created_deactivated_and_deleted(superadmin_page: Page, superadmin_client: ApiClient) -> None:
    page = superadmin_page
    name = f"e2e-ui-org-{unique_suffix()}"

    page.goto("/workspace/organizations")
    page.get_by_test_id("organizations-create-button").locator("button").click()
    dialog = page.get_by_test_id("organization-dialog")
    dialog.get_by_test_id("organization-dialog-name-input").locator("input").fill(name)
    dialog.get_by_test_id("organization-dialog-save-button").locator("button").click()
    [organization] = poll(
        lambda: organizations_named(superadmin_client, name),
        lambda found: len(found) == 1,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"organization {name} to be created",
    )

    page.get_by_test_id("organizations-search-input").locator("input").fill(name)
    expect(page.get_by_test_id("organizations-deactivate-button")).to_have_count(1)
    page.get_by_test_id("organizations-deactivate-button").locator("button").click()
    page.get_by_test_id("confirm-dialog").get_by_test_id("confirm-dialog-confirm-button").locator("button").click()
    poll(
        lambda: superadmin_client.get(f"/api/admin/organizations/{organization['id']}/").json(),
        lambda stored: stored["is_active"] is False,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"organization {organization['id']} to be deactivated",
    )

    page.get_by_test_id("organizations-delete-button").locator("button").click()
    confirmation = page.get_by_test_id("confirm-dialog")
    confirmation.get_by_test_id("confirm-dialog-verification-input").fill(f"delete-{name}")
    confirmation.get_by_test_id("confirm-dialog-confirm-button").locator("button").click()
    poll(
        lambda: organizations_named(superadmin_client, name),
        lambda found: not found,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"organization {name} to be deleted",
    )


def test_user_is_created_edited_and_deleted_permanently(
    superadmin_page: Page, superadmin_client: ApiClient, org_id: int
) -> None:
    page = superadmin_page
    email = f"e2e-ui-admin-created-{unique_suffix()}@{EMAIL_DOMAIN}"
    # The Users list opens filtered to the admin's current organization (the bootstrap one,
    # which `superadmin_page` switches to), so the user is made a member of that organization.
    organization_name = superadmin_client.get(f"/api/admin/organizations/{org_id}/").json()["name"]

    page.goto("/workspace/users")
    page.get_by_test_id("users-create-button").locator("button").click()
    dialog = page.get_by_test_id("user-dialog")
    dialog.get_by_test_id("user-dialog-email-input").locator("input").fill(email)
    dialog.get_by_test_id("user-dialog-password-input").locator("input").fill(new_password())
    choose_role_for_organization(page, dialog, organization_name, "Viewer")
    dialog.get_by_test_id("user-dialog-save-button").locator("button").click()
    poll(
        lambda: membership_role_names(superadmin_client, email),
        lambda roles: roles == {organization_name: "Viewer"},
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"{email} to be created as a Viewer of {organization_name}",
    )
    user = admin_user(superadmin_client, email)
    assert user["is_active"] is True
    assert user["is_superadmin"] is False

    page.get_by_test_id("users-search-input").locator("input").fill(email)
    expect(page.get_by_text(email, exact=True)).to_be_visible()
    expect(page.get_by_test_id("users-edit-button")).to_have_count(1)
    page.get_by_test_id("users-edit-button").locator("button").click()
    edit_dialog = page.get_by_test_id("user-dialog")
    # The edit dialog shows the user's existing membership; the built-in Member role is labelled "Editor".
    choose_role_for_organization(page, edit_dialog, organization_name, "Editor")
    edit_dialog.get_by_test_id("user-dialog-save-button").locator("button").click()
    poll(
        lambda: membership_role_names(superadmin_client, email),
        lambda roles: roles == {organization_name: "Member"},
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"{email} to become an Editor (Member) of {organization_name}",
    )

    expect(page.get_by_test_id("users-hard-delete-button")).to_have_count(1)
    page.get_by_test_id("users-hard-delete-button").locator("button").click()
    confirmation = page.get_by_test_id("confirm-dialog")
    confirmation.get_by_test_id("confirm-dialog-verification-input").fill(f"delete-{email}")
    confirmation.get_by_test_id("confirm-dialog-confirm-button").locator("button").click()
    poll(
        lambda: users_with_email(superadmin_client, email),
        lambda found: not found,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"{email} to be deleted permanently",
    )
