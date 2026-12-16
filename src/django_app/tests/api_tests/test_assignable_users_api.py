import pytest
from rest_framework import status

from rbac.models import OrganizationUser

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

URL = "/api/admin/memberships/assignable-users/"


@pytest.mark.django_db
def test_denied_without_memberships_create(client_as, member_only):
    assert client_as(member_only).get(URL).status_code == status.HTTP_403_FORBIDDEN


@pytest.mark.django_db
def test_offers_only_active_non_superadmin_members_of_the_admins_orgs(
    client_as, admin_acme, acme, beta, role_member, django_user_model
):
    def member_of(org, email, **fields):
        user = django_user_model.objects.create_user(email=email, password="StrongPass123!", **fields)
        OrganizationUser.objects.create(user=user, org=org, role=role_member)

    member_of(acme, "offered@x.com")
    member_of(beta, "beta-only@x.com")
    member_of(acme, "api-sa@x.com", is_superadmin=True)
    member_of(acme, "api-off@x.com", is_active=False)

    rows = {row["email"]: row for row in client_as(admin_acme).get(URL).json()["results"]}

    assert rows["offered@x.com"]["org_ids"] == [acme.id]
    assert not set(rows) & {"beta-only@x.com", "api-sa@x.com", "api-off@x.com"}


@pytest.mark.django_db
def test_superadmin_sees_orgless_accounts(client_as, superadmin, django_user_model):
    django_user_model.objects.create_user(email="api-orgless@x.com", password="StrongPass123!")

    emails = [row["email"] for row in client_as(superadmin).get(URL).json()["results"]]

    assert "api-orgless@x.com" in emails


@pytest.mark.django_db
def test_search_filters(client_as, admin_acme, acme, role_member, django_user_model):
    user = django_user_model.objects.create_user(email="needle@x.com", password="StrongPass123!")
    OrganizationUser.objects.create(user=user, org=acme, role=role_member)

    hit = client_as(admin_acme).get(URL, {"search": "needle"}).json()
    miss = client_as(admin_acme).get(URL, {"search": "haystack"}).json()

    assert [row["email"] for row in hit["results"]] == ["needle@x.com"]
    assert miss["results"] == []
