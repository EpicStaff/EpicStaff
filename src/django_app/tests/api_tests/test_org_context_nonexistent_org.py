"""A nonexistent X-Organization-Id.

Superadmin bypasses membership, but the org must still exist: a bogus id is a clean 404,
not an uncaught DoesNotExist (500). A non-member keeps getting 403, never 404 — a 404 would
tell a non-member whether the org id exists.
"""

import pytest

from tests.error_envelope import error_codes
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

NONEXISTENT_ORG_ID = 999_999


def _client_in_bogus_org(client_as, user):
    client = client_as(user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(NONEXISTENT_ORG_ID))
    return client


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("method", "url", "payload"),
    [
        ("get", "/api/agent-definitions/", None),
        ("post", "/api/surfaces/", {"name": "ghost-org-surface"}),
    ],
    ids=["list", "create"],
)
def test_superadmin_in_nonexistent_org_gets_404(client_as, superadmin, method, url, payload):
    client = _client_in_bogus_org(client_as, superadmin)

    response = getattr(client, method)(url, payload, format="json")

    assert response.status_code == 404
    assert error_codes(response.json()) == ["organization_not_found"]


@pytest.mark.django_db
def test_member_in_nonexistent_org_still_gets_403_not_404(client_as, member_only):
    client = _client_in_bogus_org(client_as, member_only)

    response = client.get("/api/agent-definitions/")

    assert response.status_code == 403
    assert error_codes(response.json()) == ["org_membership_required"]
