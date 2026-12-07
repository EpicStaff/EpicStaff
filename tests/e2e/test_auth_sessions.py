"""Sessions: login, refresh-token rotation, logout, password change, and a user with no organization.

A login answers with an access token in the body and the refresh token in an HttpOnly cookie
(`auth.refresh` over http). Refreshing swaps the cookie for a new refresh token and blacklists
the old one, so a refresh token works once. Setting a password (here the self-service change)
kills everything issued before it: the access token and the refresh tokens are bound to the
password hash. The user's personal API keys keep working.

Login is throttled per IP + email, so every test that logs in more than once has an account of
its own (`account_factory`). Refresh and logout are driven by hand with the cookie, as a
browser does (helpers/accounts.py), because `ApiClient` never carries cookies.
"""

import pytest

from helpers.accounts import (
    HTTP_REFRESH_COOKIE_PATH,
    HTTPS_REFRESH_COOKIE_PATH,
    NON_REMEMBERED_COOKIE_MAX_AGE_SECONDS,
    Account,
    create_account,
    jwt_client,
    login,
    post_with_refresh_cookie,
    refresh_cookie_of,
)
from helpers.api import BASE_URL, ApiClient, assert_error, describe_response
from helpers.bootstrap import new_password
from helpers.redaction import Secret, protect

UNAUTHENTICATED = 401


def profile_status(access: str) -> int:
    """Status of an authenticated read with this access token (200 while it is accepted)."""
    client = ApiClient.with_jwt(BASE_URL, access)
    try:
        return client.get("/api/profile/", expect=None).status_code
    finally:
        client.close()


def test_login_returns_an_access_token_and_an_http_only_refresh_cookie(
    anonymous_client: ApiClient, account_factory
) -> None:
    account: Account = account_factory()
    response = anonymous_client.post(
        "/api/auth/login/", json={"email": account.email, "password": account.password}
    )
    body = protect(response.json())
    assert profile_status(body["access"]) == 200
    # The refresh token travels only in the cookie, never in the body.
    assert "refresh" not in body, "the login body carries the refresh token"

    cookie = refresh_cookie_of(response)
    assert cookie is not None and cookie.value
    assert cookie.http_only, "the refresh cookie is readable from scripts"
    expected_path = HTTPS_REFRESH_COOKIE_PATH if cookie.name.startswith("__Host-") else HTTP_REFRESH_COOKIE_PATH
    assert cookie.path == expected_path
    assert cookie.max_age == str(NON_REMEMBERED_COOKIE_MAX_AGE_SECONDS)


def test_refresh_cookie_gives_a_new_access_token_and_rotates(
    anonymous_client: ApiClient, account_factory
) -> None:
    first = login(anonymous_client, account_factory())

    refreshed = post_with_refresh_cookie("/api/auth/refresh/", first.refresh_cookie)
    assert refreshed.status_code == 200, describe_response(refreshed)
    new_access = protect(refreshed.json())["access"]
    assert profile_status(new_access) == 200
    rotated_cookie = refresh_cookie_of(refreshed)
    assert rotated_cookie is not None and rotated_cookie.value
    assert rotated_cookie.value != first.refresh_cookie.value, "the refresh token was not rotated"
    assert rotated_cookie.http_only

    # The rotated token works, once.
    again = post_with_refresh_cookie("/api/auth/refresh/", rotated_cookie)
    assert again.status_code == 200, describe_response(again)


def test_rotated_refresh_token_is_refused(anonymous_client: ApiClient, account_factory) -> None:
    first = login(anonymous_client, account_factory())
    post_with_refresh_cookie("/api/auth/refresh/", first.refresh_cookie)

    replayed = post_with_refresh_cookie("/api/auth/refresh/", first.refresh_cookie)
    assert replayed.status_code == UNAUTHENTICATED, describe_response(replayed)
    # The refusal clears the dead cookie.
    cleared = refresh_cookie_of(replayed)
    assert cleared is not None and cleared.value == "" and cleared.max_age == "0"


def test_refresh_without_a_cookie_is_refused(anonymous_client: ApiClient) -> None:
    response = anonymous_client.post("/api/auth/refresh/", expect=None)
    assert response.status_code == UNAUTHENTICATED, describe_response(response)


def test_logout_blacklists_the_refresh_token(anonymous_client: ApiClient, account_factory) -> None:
    session = login(anonymous_client, account_factory())

    logged_out = post_with_refresh_cookie("/api/auth/logout/", session.refresh_cookie, access=session.access)
    # 205 Reset Content (rbac/views/auth.py LogoutView).
    assert logged_out.status_code == 205, describe_response(logged_out)

    refused = post_with_refresh_cookie("/api/auth/refresh/", session.refresh_cookie)
    assert refused.status_code == UNAUTHENTICATED, describe_response(refused)


def test_wrong_password_is_a_plain_401(anonymous_client: ApiClient, account_factory) -> None:
    account: Account = account_factory()
    response = anonymous_client.post(
        "/api/auth/login/", json={"email": account.email, "password": new_password()}, expect=None
    )
    assert response.status_code == UNAUTHENTICATED, describe_response(response)
    assert refresh_cookie_of(response) is None


def test_login_takes_json_only(anonymous_client: ApiClient, account_factory) -> None:
    """A form body is refused before it is read: a cross-site form must not log a browser in."""
    account: Account = account_factory()
    response = anonymous_client.post(
        "/api/auth/login/", data={"email": account.email, "password": account.password}, expect=None
    )
    assert response.status_code == 415, describe_response(response)


def test_password_change_ends_earlier_sessions_and_keeps_the_api_key(
    anonymous_client: ApiClient, superadmin_client: ApiClient, org_id: int, viewer_role_id: int
) -> None:
    account = create_account(superadmin_client, org_id=org_id, role_id=viewer_role_id, prefix="e2e-change")
    session = login(anonymous_client, account)
    old_access = session.access
    user = jwt_client(session)
    try:
        key = protect(
            user.post(
                "/api/profile/api-keys/",
                json={"name": "e2e-change", "expires_in_days": 1, "org_id": org_id},
                expect=201,
            ).json()
        )
        key_client = ApiClient.with_api_key(BASE_URL, key["api_key"], org_id)
        try:
            key_client.get("/api/graphs/")

            wrong = user.post(
                "/api/profile/password-change/request/",
                json={"current_password": new_password()},
                expect=None,
            )
            assert_error(wrong, 400, "invalid_current_password")

            ticket = protect(
                user.post(
                    "/api/profile/password-change/request/", json={"current_password": account.password}
                ).json()
            )["ticket"]
            changed_password = new_password()
            confirmed = user.post(
                "/api/profile/password-change/confirm/",
                json={"ticket": ticket, "new_password": changed_password},
            )
            new_access = protect(confirmed.json())["access"]
            new_cookie = refresh_cookie_of(confirmed)
            assert new_cookie is not None and new_cookie.value

            # The ticket is single-use (the old access token is already dead: use the new one).
            after_change = ApiClient.with_jwt(BASE_URL, new_access)
            try:
                replayed = after_change.post(
                    "/api/profile/password-change/confirm/",
                    json={"ticket": ticket, "new_password": new_password()},
                    expect=None,
                )
            finally:
                after_change.close()
            assert_error(replayed, 400, "invalid_password_change_ticket")

            # Every session issued before the change is dead: the access token (bound to the old
            # password hash) and the refresh token. The personal API key is not a session.
            assert profile_status(old_access) == UNAUTHENTICATED
            old_refresh = post_with_refresh_cookie("/api/auth/refresh/", session.refresh_cookie)
            assert old_refresh.status_code == UNAUTHENTICATED, describe_response(old_refresh)
            kept_key = key_client.get("/api/graphs/", expect=None)
            assert kept_key.status_code == 200, describe_response(kept_key)

            # What the change returned works, and so does logging in: only with the new password.
            assert profile_status(new_access) == 200
            new_refresh = post_with_refresh_cookie("/api/auth/refresh/", new_cookie)
            assert new_refresh.status_code == 200, describe_response(new_refresh)
            old_password_login = anonymous_client.post(
                "/api/auth/login/", json={"email": account.email, "password": account.password}, expect=None
            )
            assert old_password_login.status_code == UNAUTHENTICATED, describe_response(old_password_login)
            login(anonymous_client, Account(account.email, changed_password, account.user_id))
        finally:
            key_client.close()
    finally:
        user.close()


# A user with no organization: created by the superadmin without `organization_id`.


@pytest.fixture(scope="module")
def unassigned_login(superadmin_client: ApiClient, anonymous_client: ApiClient):
    """Login of a user that belongs to no organization (one login for the module)."""
    return login(anonymous_client, create_account(superadmin_client, prefix="e2e-unassigned"))


def test_unassigned_user_profile_has_no_memberships(unassigned_login, org_id: int) -> None:
    for header_org_id in (None, org_id):
        client = jwt_client(unassigned_login, header_org_id)
        try:
            profile = client.get("/api/profile/").json()
        finally:
            client.close()
        assert profile["is_superadmin"] is False
        assert profile["memberships"] == []
        # The profile is the boot endpoint: an organization the user is not in soft-fails to nulls.
        assert profile["active_organization_id"] is None
        assert profile["active_permissions"] is None


def test_unassigned_user_has_no_organizations(unassigned_login) -> None:
    client = jwt_client(unassigned_login)
    try:
        permissions = client.get("/api/permissions/me/orgs/").json()
    finally:
        client.close()
    assert permissions == {"is_superadmin": False, "orgs": []}


def test_unassigned_user_needs_an_org_context_for_org_scoped_endpoints(unassigned_login) -> None:
    client = jwt_client(unassigned_login)
    try:
        response = client.get("/api/graphs/", expect=None)
    finally:
        client.close()
    assert_error(response, 400, "org_context_required")


def test_unassigned_user_is_refused_in_an_organization(unassigned_login, org_id: int) -> None:
    client = jwt_client(unassigned_login, org_id)
    try:
        assert_error(client.get("/api/graphs/", expect=None), 403, "org_membership_required")
        assert_error(client.get("/api/permissions/me/", expect=None), 403, "org_membership_required")
        key_request = client.post(
            "/api/profile/api-keys/",
            json={"name": "e2e-unassigned", "expires_in_days": 1, "org_id": org_id},
            expect=None,
        )
        assert_error(key_request, 403, "org_membership_required")
    finally:
        client.close()


def test_unassigned_user_cannot_run_a_flow_of_an_organization(unassigned_login, own_org_graph: dict) -> None:
    client = jwt_client(unassigned_login)
    try:
        response = client.post(
            "/api/run-session/", json={"graph_id": own_org_graph["id"], "variables": {}}, expect=None
        )
    finally:
        client.close()
    assert_error(response, 404, "graph_not_found")


def test_anonymous_caller_cannot_create_an_account(anonymous_client: ApiClient) -> None:
    """There is no public sign-up: accounts come from first-setup (once) or a superadmin."""
    response = anonymous_client.post(
        "/api/admin/users/", json={"email": "e2e-signup@e2e.example.com", "password": Secret("x")}, expect=None
    )
    assert response.status_code == UNAUTHENTICATED, describe_response(response)
