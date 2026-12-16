"""A plugin login token is no credential for EpicStaff's own API."""

import pytest
from plugins.identity.plugin_login_tokens import issue_plugin_login_token
from rest_framework.test import APIClient

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled")]


@pytest.mark.parametrize("path", ["/api/graphs/", "/api/profile/"])
def test_a_plugin_login_token_does_not_authenticate_epicstaff_s_api(member_only, acme, path):
    token = issue_plugin_login_token(user=member_only, org_id=acme.pk, grant_id=1, identifier="weather").token
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}", HTTP_X_ORGANIZATION_ID=str(acme.pk))

    assert client.get(path).status_code == 401
