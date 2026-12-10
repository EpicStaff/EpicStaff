"""Accounts, roles and logins for the auth and RBAC tests.

Login is throttled (5 per minute per IP + email, 20 per minute per IP) and a refresh token is
single-use, so a test that logs in more than once creates an account of its own with
`create_account`. A login returns the access token and the refresh cookie as `Secret`s.

`ApiClient` never carries cookies (see helpers/api.py), so the refresh cookie is read from the
`Set-Cookie` header of the login response and sent back by `post_with_refresh_cookie`, which
uses a bare httpx request: that is what a browser does on its own.
"""

import logging
from dataclasses import dataclass
from http.cookies import CookieError, SimpleCookie

import httpx

from helpers.api import BASE_URL, REQUEST_TIMEOUT_SECONDS, ApiClient
from helpers.bootstrap import EMAIL_DOMAIN, new_password, unique_suffix
from helpers.redaction import Secret, protect, register_secret

logger = logging.getLogger("e2e.api")

# The cookie is `auth.refresh` over plain http and `__Host-auth.refresh` over https.
REFRESH_COOKIE_NAME_SUFFIX = "auth.refresh"
HTTP_REFRESH_COOKIE_PATH = "/api/auth/"
HTTPS_REFRESH_COOKIE_PATH = "/"
# A session without "remember me" lasts 30 minutes (rbac/identity/refresh_cookie.py).
NON_REMEMBERED_COOKIE_MAX_AGE_SECONDS = 1800


@dataclass(frozen=True)
class Account:
    email: str
    password: Secret
    user_id: int


@dataclass(frozen=True)
class RefreshCookie:
    name: str
    value: Secret
    http_only: bool
    path: str
    max_age: str


@dataclass(frozen=True)
class Login:
    access: Secret
    refresh_cookie: RefreshCookie


def create_role(superadmin_client: ApiClient, org_id: int, name_prefix: str, permissions: list[dict]) -> int:
    """Create a custom role in the organization; return its id."""
    role = superadmin_client.post(
        "/api/admin/roles/",
        json={"org_id": org_id, "name": f"{name_prefix} {unique_suffix()}", "permissions": permissions},
        expect=201,
    ).json()
    return role["id"]


def create_account(
    superadmin_client: ApiClient,
    *,
    org_id: int | None = None,
    role_id: int | None = None,
    prefix: str = "e2e-account",
) -> Account:
    """Create a user as the superadmin: a member of `org_id` with `role_id`, or with no organization."""
    if (org_id is None) != (role_id is None):
        raise ValueError("Give both org_id and role_id, or neither (a user without an organization).")
    email = f"{prefix}-{unique_suffix()}@{EMAIL_DOMAIN}"
    password = new_password()
    body: dict = {"email": email, "password": password}
    if org_id is not None:
        body.update({"organization_id": org_id, "role_id": role_id})
    user = superadmin_client.post("/api/admin/users/", json=body, expect=201).json()
    return Account(email=email, password=password, user_id=user["id"])


def refresh_cookie_of(response: httpx.Response) -> RefreshCookie | None:
    """The refresh cookie a response sets (or clears), read from its `Set-Cookie` headers."""
    for header in response.headers.get_list("set-cookie"):
        jar: SimpleCookie = SimpleCookie()
        try:
            jar.load(header)
        except CookieError:
            continue
        for name, morsel in jar.items():
            if name.endswith(REFRESH_COOKIE_NAME_SUFFIX):
                return RefreshCookie(
                    name=name,
                    value=register_secret(morsel.value),
                    http_only=bool(morsel["httponly"]),
                    path=morsel["path"],
                    max_age=morsel["max-age"],
                )
    return None


def login(anonymous_client: ApiClient, account: Account, *, remember_me: bool = False) -> Login:
    """Log in; return the access token and the refresh cookie (the body never carries the refresh token)."""
    response = anonymous_client.post(
        "/api/auth/login/",
        json={"email": account.email, "password": account.password, "remember_me": remember_me},
    )
    body = protect(response.json())
    cookie = refresh_cookie_of(response)
    assert cookie is not None and cookie.value, "login set no refresh cookie"
    return Login(access=body["access"], refresh_cookie=cookie)


def jwt_client(login_result: Login, org_id: int | None = None) -> ApiClient:
    return ApiClient.with_jwt(BASE_URL, login_result.access, org_id)


def post_with_refresh_cookie(path: str, cookie: RefreshCookie, access: str | None = None) -> httpx.Response:
    """POST with the refresh cookie as a browser sends it (`Cookie` header, no body)."""
    headers = {"Cookie": f"{cookie.name}={cookie.value}"}
    if access is not None:
        headers["Authorization"] = f"Bearer {access}"
    response = httpx.post(f"{BASE_URL}{path}", headers=headers, timeout=REQUEST_TIMEOUT_SECONDS, trust_env=False)
    logger.info("[refresh-cookie] POST %s -> %s", path, response.status_code)
    return response
