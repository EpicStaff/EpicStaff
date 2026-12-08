"""Accounts and roles for the auth and permission tests.

superadmin_client -> reader_client      (role: `read` on every matrix resource)
superadmin_client -> builder_client     (role: `read`, `create`, `update`; never `use`)
superadmin_client -> account_factory    (a fresh Viewer of the bootstrap organization per call)

The two role clients are JWT clients (one login each, for the whole session): the secrets API
refuses API keys, and one login per role keeps clear of the login throttle.
"""

from collections.abc import Callable, Iterator

import pytest

from helpers.accounts import Account, create_account, create_role, jwt_client, login
from helpers.api import ApiClient
from helpers.rbac_matrix import BUILDER_PERMISSIONS, READ_ONLY_PERMISSIONS


def role_jwt_client(
    superadmin_client: ApiClient,
    anonymous_client: ApiClient,
    org_id: int,
    role_name: str,
    permissions: list[dict],
) -> Iterator[ApiClient]:
    """A JWT client of a new member of the organization whose custom role grants `permissions`."""
    role_id = create_role(superadmin_client, org_id, role_name, permissions)
    account = create_account(superadmin_client, org_id=org_id, role_id=role_id, prefix="e2e-role")
    client = jwt_client(login(anonymous_client, account), org_id)
    yield client
    client.close()


@pytest.fixture(scope="session")
def reader_client(superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int) -> Iterator[ApiClient]:
    """A member whose role only reads: every matrix resource."""
    yield from role_jwt_client(superadmin_client, anonymous_client, org_id, "E2E Reader", READ_ONLY_PERMISSIONS)


@pytest.fixture(scope="session")
def builder_client(superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int) -> Iterator[ApiClient]:
    """A member whose role reads, creates and updates every matrix resource, with no `use`."""
    yield from role_jwt_client(superadmin_client, anonymous_client, org_id, "E2E Builder", BUILDER_PERMISSIONS)


@pytest.fixture(scope="session")
def account_factory(superadmin_client: ApiClient, org_id: int, viewer_role_id: int) -> Callable[[], Account]:
    """Create a fresh Viewer member of the bootstrap organization per call."""

    def create() -> Account:
        return create_account(superadmin_client, org_id=org_id, role_id=viewer_role_id, prefix="e2e-member")

    return create
