"""`GET /api/system-info/`: the build identity, the installation timezone and the feature switches the frontend shows.

The endpoint describes the whole installation, so it needs a sign-in (JWT or API key) but no role and no
organization scope, and it is never cached. Which build the stack runs is unknown to the test (a release
tag, a branch build or neither), so the values are checked for shape, not for content.
"""

import re

import pytest

from helpers.api import ApiClient

FEATURE_KEYS = {"chats", "dashboard", "plugins", "realtime", "session_audit", "user_audit"}
BUILD_KEYS = {"version", "git_ref", "git_sha", "commit_date"}


@pytest.fixture(scope="module")
def system_info(user_client: ApiClient) -> dict:
    return user_client.get("/api/system-info/").json()


def test_system_info_needs_a_sign_in(anonymous_client: ApiClient) -> None:
    anonymous_client.get("/api/system-info/", expect=401)


def test_system_info_has_the_documented_keys_only(system_info: dict) -> None:
    assert set(system_info) == {*BUILD_KEYS, "import_version", "timezone", "features"}
    assert set(system_info["features"]) == FEATURE_KEYS


def test_system_info_values_have_the_documented_types(system_info: dict) -> None:
    for key in BUILD_KEYS:
        assert system_info[key] is None or (isinstance(system_info[key], str) and system_info[key]), key
    git_sha = system_info["git_sha"]
    assert git_sha is None or re.fullmatch(r"[0-9a-f]{7,40}", git_sha), git_sha
    assert isinstance(system_info["timezone"], str) and system_info["timezone"]
    assert isinstance(system_info["import_version"], int) and system_info["import_version"] >= 1
    assert all(isinstance(enabled, bool) for enabled in system_info["features"].values())


def test_system_info_is_the_same_for_a_superadmin_and_is_not_cached(
    user_client: ApiClient, superadmin_client: ApiClient
) -> None:
    response = superadmin_client.get("/api/system-info/")
    assert response.json() == user_client.get("/api/system-info/").json()
    cache_directives = {directive.strip() for directive in response.headers["Cache-Control"].split(",")}
    assert {"private", "no-store"} <= cache_directives
