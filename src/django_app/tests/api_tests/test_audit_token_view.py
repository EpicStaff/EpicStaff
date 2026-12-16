from datetime import UTC, datetime

import jwt
import pytest
from django.conf import settings
from django.urls import reverse
from rbac.models import Organization, OrganizationUser
from rbac.models.enums import Permission, ResourceType

from tables.views.audit_token_views import AUDIT_TOKEN_ISSUER, AuditTokenView
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


def _decode(token: str) -> dict:
    return jwt.decode(token, settings.AUDIT_JWT_SECRET, algorithms=["HS256"])


@pytest.mark.django_db
def test_audit_token_carries_issuer_and_active_org(client_as, admin_acme, acme):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = client.post(reverse("audit_token"))

    assert response.status_code == 200, response.data
    claims = _decode(response.data["token"])
    assert claims["iss"] == AUDIT_TOKEN_ISSUER
    assert claims["org_id"] == acme.id
    assert claims["user_id"] == admin_acme.id
    assert "aud" not in claims
    assert claims["AUDIT"] == ["read", "export"]
    assert claims["USER_AUDIT"] == ["read", "export"]
    assert "actions" not in claims


@pytest.mark.django_db
def test_audit_token_carries_the_active_orgs_creation_time(
    client_as, admin_acme, acme, beta, role_org_admin
):
    """The auditor reads no event older than it, so a reused org id never shows the
    deleted organization's audit trail. A member of two orgs gets the active one's."""
    Organization.objects.filter(pk=acme.pk).update(
        created_at=datetime(2025, 1, 2, 3, 4, 5, 678901, tzinfo=UTC)
    )
    Organization.objects.filter(pk=beta.pk).update(created_at=datetime(2025, 6, 1, tzinfo=UTC))
    OrganizationUser.objects.create(user=admin_acme, org=beta, role=role_org_admin)
    client = client_as(admin_acme)

    org_created_at_by_org = {}
    for org in (acme, beta):
        client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
        response = client.post(reverse("audit_token"))
        assert response.status_code == 200, response.data
        org_created_at_by_org[org.name] = _decode(response.data["token"])["org_created_at"]

    assert org_created_at_by_org == {"Acme-xorg": 1735787045.678901, "Beta-xorg": 1748736000.0}


@pytest.mark.django_db
def test_no_audit_token_when_the_org_is_deleted_while_minting(
    client_as, admin_acme, acme, monkeypatch
):
    """The org is deleted after the caller's access was resolved, before the token is built."""
    resolver = AuditTokenView._resolver

    class DeletingResolver:
        def resolve(self, *, user, org_id):
            effective = resolver.resolve(user=user, org_id=org_id)
            Organization.objects.filter(pk=org_id).delete()
            return effective

    monkeypatch.setattr(AuditTokenView, "_resolver", DeletingResolver())
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = client.post(reverse("audit_token"))

    assert response.status_code == 404
    assert "token" not in response.data


@pytest.mark.django_db
def test_audit_token_is_not_minted_for_an_org_the_caller_does_not_belong_to(
    client_as, admin_acme, beta
):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(beta.id))

    response = client.post(reverse("audit_token"))

    assert response.status_code == 403
    assert "token" not in response.data


@pytest.mark.django_db
def test_token_with_only_user_audit_permission_is_issued(client_as, custom_role_user, acme):
    user = custom_role_user(acme, "user-audit-only@example.com", {ResourceType.USER_AUDIT: Permission.READ})
    client = client_as(user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = client.post(reverse("audit_token"))

    assert response.status_code == 200, response.data
    claims = _decode(response.data["token"])
    assert claims["AUDIT"] == []
    assert claims["USER_AUDIT"] == ["read"]


@pytest.mark.django_db
def test_token_refused_without_either_permission(client_as, member_only, acme):
    client = client_as(member_only)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = client.post(reverse("audit_token"))

    assert response.status_code == 403
