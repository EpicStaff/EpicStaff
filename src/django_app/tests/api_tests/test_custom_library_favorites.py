"""Marking a custom library as a favorite, through the gateway.

A favorite is personal, as for a venv: it belongs to the user who set it, not to the
organization the library is bound to. The sandbox service is the external boundary and
the only thing replaced here; it never learns about favorites.
"""

from unittest.mock import patch

import pytest
from proxies.sandbox.models import SandboxCustomLibraryBinding
from rbac.models import Organization, OrganizationUser
from rest_framework import status
from rest_framework.test import APIClient

CLIENT_PATH = "proxies.sandbox.services.CustomLibraryService.client_class"


@pytest.fixture
def binding(default_org):
    return SandboxCustomLibraryBinding.objects.create(org_id=default_org.id, resource_id="4711")


@pytest.fixture
def other_org(db):
    return Organization.objects.create(name="Org CustomLibraryFavorite Other")


@pytest.fixture
def teammate_client(db, default_org, org_admin_role, django_user_model):
    """Another member of the same organization, who favorites nothing by themself."""
    user = django_user_model.objects.create_user(
        email="teammate-library-favorite@example.com", password="TeammateStrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=default_org, role=org_admin_role)
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(default_org.id))
    return client


@pytest.fixture
def sandbox_client():
    """The upstream sandbox, replaced so no request leaves this process."""
    with patch(CLIENT_PATH) as client_class:
        yield client_class.return_value.__enter__.return_value


def upstream_library(library_binding: SandboxCustomLibraryBinding) -> dict:
    return {
        "id": int(library_binding.resource_id),
        "name": f"library-{library_binding.resource_id}",
        "status": "completed",
        "error": None,
    }


def favorite(client: APIClient, library_binding: SandboxCustomLibraryBinding):
    return client.post(f"/api/custom-libraries/{library_binding.pk}/favorite/")


def unfavorite(client: APIClient, library_binding: SandboxCustomLibraryBinding):
    return client.delete(f"/api/custom-libraries/{library_binding.pk}/favorite/")


@pytest.mark.django_db
def test_marking_and_unmarking_are_idempotent(auth_client, binding):
    """A double click must not create a second mark, nor fail to take one off."""
    assert favorite(auth_client, binding).status_code == status.HTTP_200_OK
    assert favorite(auth_client, binding).status_code == status.HTTP_200_OK
    assert binding.favorited_by.count() == 1

    assert unfavorite(auth_client, binding).status_code == status.HTTP_200_OK
    assert unfavorite(auth_client, binding).status_code == status.HTTP_200_OK
    assert binding.favorited_by.count() == 0


@pytest.mark.django_db
def test_a_favorite_belongs_to_the_user_who_set_it(
    auth_client, teammate_client, binding, sandbox_client
):
    favorite(auth_client, binding)
    # A fresh page per call: the gateway takes `result` off the page it is handed.
    sandbox_client.list.side_effect = lambda **kwargs: {
        "count": 1,
        "limit": 0,
        "offset": 0,
        "next": None,
        "previous": None,
        "result": [upstream_library(binding)],
    }

    mine = auth_client.get("/api/custom-libraries/")
    theirs = teammate_client.get("/api/custom-libraries/")

    assert [item["is_favorite"] for item in mine.data["result"]] == [True]
    assert [item["is_favorite"] for item in theirs.data["result"]] == [False]


@pytest.mark.django_db
def test_a_single_library_carries_the_mark_too(auth_client, binding, sandbox_client):
    favorite(auth_client, binding)
    sandbox_client.retrieve.return_value = upstream_library(binding)

    response = auth_client.get(f"/api/custom-libraries/{binding.pk}/")

    assert response.data["is_favorite"] is True


@pytest.mark.django_db
def test_a_library_of_another_org_cannot_be_favorited(auth_client, other_org, regular_user):
    """Cross-org is a 404, never a 403, and leaves no mark behind."""
    foreign = SandboxCustomLibraryBinding.objects.create(org_id=other_org.id, resource_id="4714")

    assert favorite(auth_client, foreign).status_code == status.HTTP_404_NOT_FOUND
    assert not regular_user.favorited_custom_libraries.exists()
