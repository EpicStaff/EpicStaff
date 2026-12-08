"""Members for the export-permission tests: what an exporter may bundle depends on their role.

superadmin_client -> exporter_with_export_client   (flows export; agents and tools: read + export)
superadmin_client -> exporter_read_only_client     (flows export; agents and tools: read, no export)
superadmin_client -> exporter_blind_client         (flows export only; no read on agents or tools)

All three are JWT members of the bootstrap organization. A flow export leaves out a dependency
whose resource the exporter may not export (agents, tools, knowledge collections); surfaces and
LLM configs are always bundled (src/django_app/tables/import_export/permissions.py).
"""

from collections.abc import Iterator

import pytest

from fixtures.accounts import role_jwt_client
from helpers.api import ApiClient

FLOWS_EXPORT = {"resource_type": "flows", "actions": ["read", "export"]}
DEPENDENCY_READS = [
    {"resource_type": "surfaces", "actions": ["read"]},
    {"resource_type": "llm_configs", "actions": ["read"]},
]
EXPORT_EVERYTHING_PERMISSIONS = [
    FLOWS_EXPORT,
    {"resource_type": "agents", "actions": ["read", "export"]},
    {"resource_type": "tools", "actions": ["read", "export"]},
    *DEPENDENCY_READS,
]
READ_ONLY_DEPENDENCIES_PERMISSIONS = [
    FLOWS_EXPORT,
    {"resource_type": "agents", "actions": ["read"]},
    {"resource_type": "tools", "actions": ["read"]},
    *DEPENDENCY_READS,
]
BLIND_PERMISSIONS = [FLOWS_EXPORT]


@pytest.fixture(scope="session")
def exporter_with_export_client(
    superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int
) -> Iterator[ApiClient]:
    yield from role_jwt_client(
        superadmin_client, anonymous_client, org_id, "E2E Exporter", EXPORT_EVERYTHING_PERMISSIONS
    )


@pytest.fixture(scope="session")
def exporter_read_only_client(
    superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int
) -> Iterator[ApiClient]:
    yield from role_jwt_client(
        superadmin_client, anonymous_client, org_id, "E2E Exporter Read", READ_ONLY_DEPENDENCIES_PERMISSIONS
    )


@pytest.fixture(scope="session")
def exporter_blind_client(
    superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int
) -> Iterator[ApiClient]:
    yield from role_jwt_client(superadmin_client, anonymous_client, org_id, "E2E Exporter Blind", BLIND_PERMISSIONS)
