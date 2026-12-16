"""The request actor only carries an org the user is a member of, so secret Use is resolved there.

The mixin's check-before-save and the cross-org 404 before the secret check are pinned
through the API in tests/api_tests/test_secret_use_*.py.
"""

import pytest
from rest_framework.test import APIRequestFactory
from tables.services.secrets.request_actor import actor_from_request


@pytest.mark.django_db
def test_actor_in_org_the_user_is_not_a_member_of_has_no_org(regular_user, default_org):
    request = APIRequestFactory().post("/", HTTP_X_ORGANIZATION_ID=str(default_org.id + 1000))
    request.user = regular_user

    assert actor_from_request(request).org_id is None
