"""Browser journeys for workspace admin, as the superadmin: users, roles, organizations.

Only a superadmin creates users and organizations, so these journeys log in as the bootstrap
superadmin. The admin tables have no row roles: a journey narrows a list with its search box
until one row is left, then uses that row's buttons. The user whose account is changed is
created through the API (the Create User dialog's per-organization role pickers have no
accessible names). Every step is checked through the admin API.

Search boxes (`app-search`) carry their placeholder on the wrapper too, so they are found by
role: the input is the only textbox with that name.
"""


import pytest
from playwright.sync_api import Page, expect

from helpers.api import ApiClient, page_results
from helpers.bootstrap import EMAIL_DOMAIN, new_password, unique_suffix
from helpers.polling import poll

pytestmark = pytest.mark.ui

SAVE_TIMEOUT_SECONDS = 30


def admin_user(client: ApiClient, email: str) -> dict:
    users = page_results(client.get("/api/admin/users/", params={"search": email}).json())
    [user] = [user for user in users if user["email"] == email]
    return user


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
    page.get_by_role("textbox", name="Enter name or email...").fill(email)
    expect(page.get_by_text(email, exact=True)).to_be_visible()
    # The search runs on the server after a pause; wait until it has left this one row.
    expect(page.get_by_role("button", name="Deactivate account")).to_have_count(1)

    page.get_by_role("button", name="Deactivate account").click()
    page.get_by_role("dialog", name="Deactivate account?").get_by_role("button", name="Deactivate").click()
    poll(
        lambda: admin_user(superadmin_client, email),
        lambda user: user["is_active"] is False,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"{email} to be deactivated",
    )

    page.get_by_role("button", name="Reactivate account").click()
    page.get_by_role("dialog", name="Reactivate account?").get_by_role("button", name="Reactivate").click()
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
    page.get_by_role("button", name="Create role").click()
    dialog = page.get_by_role("dialog").filter(has=page.get_by_label("Role Name"))
    expect(dialog.get_by_label("Role Name")).to_be_visible()
    # With one organization the dialog preselects it and offers no choice: a run of only these
    # journeys (`-k workspace`) has one; a full run has more. The dialog has rendered (Role Name
    # is visible), so the count is settled.
    organization_choice = dialog.get_by_role("button", name="Select organization...")
    if organization_choice.count():
        organization_choice.click()
        page.get_by_role("button", name=organization_name, exact=True).click()
    dialog.get_by_label("Role Name").fill(name)
    dialog.get_by_role("checkbox", name="Flows: View").check()
    dialog.get_by_role("button", name="Create", exact=True).click()

    [role] = poll(
        lambda: roles_named(superadmin_client, name),
        lambda found: len(found) == 1,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"role {name} to be created",
    )
    assert "read" in role_actions(superadmin_client, role["id"]).get("flows", set())

    page.get_by_role("textbox", name="Search...").fill(name)
    expect(page.get_by_role("button", name="Edit role")).to_have_count(1)
    page.get_by_role("button", name="Edit role").click()
    edit_dialog = page.get_by_role("dialog").filter(has=page.get_by_label("Role Name"))
    edit_dialog.get_by_role("checkbox", name="Agents: View").check()
    edit_dialog.get_by_role("button", name="Save", exact=True).click()
    poll(
        lambda: role_actions(superadmin_client, role["id"]),
        lambda actions: "read" in actions.get("agents", set()),
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"role {role['id']} to gain agents read",
    )

    page.get_by_role("button", name="Delete role").click()
    page.get_by_role("dialog", name="Delete the role?").get_by_role("button", name="Delete").click()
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
    page.get_by_role("button", name="Create organization").click()
    dialog = page.get_by_role("dialog").filter(has=page.get_by_label("Organization Name"))
    dialog.get_by_label("Organization Name").fill(name)
    dialog.get_by_role("button", name="Create", exact=True).click()
    [organization] = poll(
        lambda: organizations_named(superadmin_client, name),
        lambda found: len(found) == 1,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"organization {name} to be created",
    )

    page.get_by_role("textbox", name="Search by name...").fill(name)
    expect(page.get_by_role("button", name="Deactivate organization")).to_have_count(1)
    page.get_by_role("button", name="Deactivate organization").click()
    page.get_by_role("dialog", name="Deactivate the organization?").get_by_role("button", name="Deactivate").click()
    poll(
        lambda: superadmin_client.get(f"/api/admin/organizations/{organization['id']}/").json(),
        lambda stored: stored["is_active"] is False,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"organization {organization['id']} to be deactivated",
    )

    page.get_by_role("button", name="Delete organization").click()
    confirmation = page.get_by_role("dialog", name="Delete the organization?")
    confirmation.get_by_role("textbox").fill(f"delete-{name}")
    confirmation.get_by_role("button", name="Delete permanently").click()
    poll(
        lambda: organizations_named(superadmin_client, name),
        lambda found: not found,
        timeout=SAVE_TIMEOUT_SECONDS,
        describe=f"organization {name} to be deleted",
    )
