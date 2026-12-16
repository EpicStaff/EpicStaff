import pytest
from django.test import override_settings
from django.urls import reverse
from rest_framework import status


@pytest.mark.django_db
@pytest.mark.parametrize("realtime_enabled", [True, False])
def test_catalog_endpoint_lists_voice_only_when_realtime_is_enabled(auth_client, realtime_enabled):
    with override_settings(REALTIME_ENABLED=realtime_enabled):
        response = auth_client.get(reverse("permissions_catalog"))

    assert response.status_code == status.HTTP_200_OK, response.content
    codes = [item["code"] for item in response.data["resource_types"]]
    assert ("voice" in codes) is realtime_enabled
