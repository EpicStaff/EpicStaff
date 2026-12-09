"""The service-account principal remembers the secrets it confirmed as the plugin's own, never a refusal."""

import pytest
from plugins.identity.service_account_authentication import PluginServiceAccountAuthentication
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory
from tables.models import Secret
from tables.services.secrets import secret_service

from tests.plugins_tests.conftest import GATEWAY_SECRET, service_account_client

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_account_platform")]


@pytest.fixture
def acme_key(weather_backend, service_account_key, acme):
    return service_account_key(weather_backend(), acme)


@pytest.fixture
def client(acme_key, acme):
    return service_account_client(acme_key, acme)


def _principal(raw_key):
    request = Request(
        APIRequestFactory().get(
            "/api/graphs/", HTTP_AUTHORIZATION=f"PluginKey {raw_key}", HTTP_X_PLUGIN_NETWORK_SECRET=GATEWAY_SECRET
        ),
        authenticators=[PluginServiceAccountAuthentication()],
    )
    return request.user


def _own_secret(client, name):
    response = client.post("/api/secrets/", {"name": name, "value": "sk-weather"}, format="json")
    assert response.status_code == 201, response.content
    return Secret.objects.get(pk=response.json()["id"])


def test_a_refused_secret_stays_refused_and_an_own_one_stays_allowed(client, acme_key, acme):
    own = _own_secret(client, "Weather key")
    organization_secret = secret_service.create(text="sk-acme", org=acme, name="Acme key")
    principal = _principal(acme_key)

    assert principal.may_reference_secrets(frozenset({own.pk}))
    assert not principal.may_reference_secrets(frozenset({own.pk, organization_secret.pk}))
    assert not principal.may_reference_secrets(frozenset({organization_secret.pk}))
    assert principal.may_reference_secrets(frozenset({own.pk}))
