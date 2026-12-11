"""POST /api/auth/reset-user/: a superadmin replaces every user with a new superadmin."""

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.urls import reverse

from rbac.models import Organization, OrganizationUser

from tests.error_envelope import details_by_attr


def _reset_user(client, body):
    return client.post(reverse("reset_user"), data=body, format="json")


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("body", "expected_display_name"),
    [
        ({"email": "jane.doe@example.com"}, "Jane Doe"),
        ({"email": "new-root@example.com", "display_name": "  Jane Doe  "}, "Jane Doe"),
    ],
    ids=["derived-from-email", "trimmed"],
)
def test_reset_user_replaces_every_user_with_a_superadmin_of_the_default_org(
    superadmin_client, body, expected_display_name
):
    r = _reset_user(superadmin_client, {"password": "AnotherPass456!", **body})

    assert r.status_code == 201, r.content
    assert "access" in r.json()
    assert "api_key" not in r.json()
    (user,) = get_user_model().objects.all()
    assert (user.email, user.display_name) == (body["email"], expected_display_name)
    membership = OrganizationUser.objects.get(
        user=user, org__name__iexact=settings.DEFAULT_ORGANIZATION_NAME
    )
    assert (membership.role.name, membership.role.is_built_in) == ("Superadmin", True)


@pytest.mark.django_db
def test_reset_user_recreates_a_missing_default_org(superadmin_client):
    Organization.objects.filter(name__iexact=settings.DEFAULT_ORGANIZATION_NAME).delete()

    r = _reset_user(superadmin_client, {"email": "new-admin@example.com", "password": "StrongPass123!"})

    assert r.status_code == 201, r.content
    assert OrganizationUser.objects.filter(
        user__email="new-admin@example.com", org__name__iexact=settings.DEFAULT_ORGANIZATION_NAME
    ).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("body", "rejected_field"),
    [({"display_name": "   "}, "display_name"), ({"password": "12345"}, "password")],
    ids=["blank-display-name", "weak-password"],
)
def test_invalid_reset_user_is_rejected_and_keeps_every_user(superadmin_client, superadmin_user, body, rejected_field):
    r = _reset_user(superadmin_client, {"email": "new-root@example.com", "password": "AnotherPass456!", **body})

    assert r.status_code == 400
    assert rejected_field in details_by_attr(r.json())
    assert list(get_user_model().objects.values_list("email", flat=True)) == [superadmin_user.email]
