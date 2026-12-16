"""/api/permissions/catalog/: the permission matrix the role editor renders."""

import pytest

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


@pytest.mark.django_db
def test_catalog_invariants_the_role_editor_relies_on(client_as, admin_acme):
    catalog = client_as(admin_acme).get("/api/permissions/catalog/").json()

    assert catalog["resource_types"]
    for resource in catalog["resource_types"]:
        # Every grantable action is a key (empty list included) so the client indexes without
        # nil-checks; platform-only actions are never recommended.
        assert set(resource["recommended_with"]) == set(resource["applicable_actions"])
        assert not set(resource["platform_actions"]) & set(resource["recommended_with"])
