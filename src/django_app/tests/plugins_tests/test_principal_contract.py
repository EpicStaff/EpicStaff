"""The service-account principal is pinned to one organization and never passes for a user."""

import pytest
from plugins.identity.service_account_authentication import PluginServiceAccountAuthentication
from rbac.access.principals import acting_person, is_plugin_credential
from rbac.authorship.policy import resolve_author
from rbac.exceptions import OrgMembershipRequiredError
from rbac.models.enums import Permission
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from tests.plugins_tests.conftest import GATEWAY_SECRET

pytestmark = [pytest.mark.django_db]


def _authenticated(raw_key, **extra):
    request = Request(
        APIRequestFactory().get(
            "/api/graphs/",
            HTTP_AUTHORIZATION=f"PluginKey {raw_key}",
            HTTP_X_PLUGIN_NETWORK_SECRET=GATEWAY_SECRET,
            **extra,
        ),
        authenticators=[PluginServiceAccountAuthentication()],
    )
    return request, request.user


@pytest.fixture
def principal_request(weather_backend, service_account_key, acme):
    plugin = weather_backend()
    return _authenticated(service_account_key(plugin, acme))


def test_the_request_is_marked_as_a_plugin_credential(principal_request):
    request, _ = principal_request

    assert is_plugin_credential(request)


@pytest.mark.parametrize("on_behalf_of", [False, True])
def test_the_principal_is_never_an_author_and_acts_only_for_the_person_it_was_given(
    weather_backend, service_account_key, acme, member_only, on_behalf_of
):
    extra = {"HTTP_X_EPICSTAFF_ON_BEHALF_OF": str(member_only.pk)} if on_behalf_of else {}

    _, principal = _authenticated(service_account_key(weather_backend(), acme), **extra)

    assert acting_person(principal) == (member_only if on_behalf_of else None)
    assert resolve_author(principal) is None


def test_the_principal_holds_the_declared_access_in_its_organization_only(principal_request, acme, beta):
    _, principal = principal_request

    permissions = principal.resolve_effective_permissions(acme.pk)

    assert permissions.is_superadmin is False
    assert permissions.role is None
    assert permissions.to_action_codes()["flows"] == ["create", "read", "update", "use"]
    assert permissions.to_action_codes()["files"] == ["create", "read"]
    assert permissions.to_action_codes()["secrets"] == ["create", "read", "use"]
    assert permissions.to_action_codes()["agents"] == []
    with pytest.raises(OrgMembershipRequiredError):
        principal.resolve_effective_permissions(beta.pk)


def test_plugin_principal_allowed_equals_declared(principal_request, acme):
    _, principal = principal_request

    permissions = principal.resolve_effective_permissions(acme.pk)

    assert permissions.has_entity_rules is False
    assert permissions.allowed_by_resource == permissions.by_resource
    assert permissions.can("flows", Permission.UPDATE) is True
    assert permissions.can_by_default("flows", Permission.UPDATE) is True
    assert permissions.can("flows", Permission.DELETE) is False
    assert permissions.can("agents", Permission.READ) is False
