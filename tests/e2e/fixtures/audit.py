"""Members with audit rights, for the audit preset and audit token tests.

superadmin_client -> audit_reader_client, audit_peer_client   (role: audit read)
superadmin_client -> audit_exporter_client                    (role: audit read + export)
superadmin_client -> no_audit_client                          (role: flows read only)

All are JWT members of the bootstrap organization. Audit presets are saved searches stored in
Django, so most tests need no audit stack; `audit_enabled` skips the ones that call the auditor.
"""

from collections.abc import Iterator

import pytest

from fixtures.accounts import role_jwt_client
from helpers.api import ApiClient

AUDIT_READ_PERMISSIONS = [{"resource_type": "audit", "actions": ["read"]}]
AUDIT_EXPORT_PERMISSIONS = [{"resource_type": "audit", "actions": ["read", "export"]}]
NO_AUDIT_PERMISSIONS = [{"resource_type": "flows", "actions": ["read"]}]


@pytest.fixture(scope="session")
def audit_reader_client(
    superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int
) -> Iterator[ApiClient]:
    yield from role_jwt_client(superadmin_client, anonymous_client, org_id, "E2E Audit Reader", AUDIT_READ_PERMISSIONS)


@pytest.fixture(scope="session")
def audit_peer_client(
    superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int
) -> Iterator[ApiClient]:
    yield from role_jwt_client(superadmin_client, anonymous_client, org_id, "E2E Audit Peer", AUDIT_READ_PERMISSIONS)


@pytest.fixture(scope="session")
def audit_exporter_client(
    superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int
) -> Iterator[ApiClient]:
    yield from role_jwt_client(
        superadmin_client, anonymous_client, org_id, "E2E Audit Exporter", AUDIT_EXPORT_PERMISSIONS
    )


@pytest.fixture(scope="session")
def no_audit_client(
    superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int
) -> Iterator[ApiClient]:
    yield from role_jwt_client(superadmin_client, anonymous_client, org_id, "E2E No Audit", NO_AUDIT_PERMISSIONS)


@pytest.fixture(scope="session")
def audit_enabled(superadmin_client: ApiClient) -> None:
    features = superadmin_client.get("/api/system-info/").json()["features"]
    if not features.get("session_audit"):
        pytest.skip("the session audit trail is off on this stack: run with `run_e2e.py --with-audit`")
