"""The admin DELETE endpoints read `?dry_run` strictly: a value they do not recognise never runs the real delete."""

import pytest
from rest_framework import status

from rbac.models import Organization, Role
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


@pytest.fixture(autouse=True)
def _stub_storage(mocker):
    # Object storage is an external boundary; an organization delete lists and removes its prefix there.
    backend = mocker.MagicMock()
    backend.list_all_objects.return_value = []
    mocker.patch("tables.services.organization_deletion.get_storage_backend", return_value=backend)
    # Removing the org's storage IAM user talks to the MinIO admin API.
    mocker.patch(
        "rbac.governance.organizations.org_storage_provisioning_service.deprovision_for_organization"
    )


def _organization(acme, django_user_model):
    # The tests also request `beta`: the last remaining organization cannot be deleted.
    return (
        f"/api/admin/organizations/{acme.pk}/",
        {"verification_phrase": f"delete-{acme.name}"},
        lambda: Organization.objects.filter(pk=acme.pk).exists(),
    )


def _user(acme, django_user_model):
    victim = django_user_model.objects.create_user(email="dry-run-victim@example.com", password="StrongPass123!")
    return (
        f"/api/admin/users/{victim.pk}/",
        {"verification_phrase": f"delete-{victim.email}"},
        lambda: django_user_model.objects.filter(pk=victim.pk).exists(),
    )


def _role(acme, django_user_model):
    role = Role.objects.create(name="Dry-run role", org=acme, is_built_in=False)
    return (
        f"/api/admin/roles/{role.pk}/",
        None,
        lambda: Role.objects.filter(pk=role.pk).exists(),
    )


TARGETS = {"organization": _organization, "user": _user, "role": _role}


def _send(client, url, body, query):
    kwargs = {} if body is None else {"data": body, "format": "json"}
    return client.delete(url + query, **kwargs)


@pytest.mark.django_db
@pytest.mark.parametrize("target", list(TARGETS))
def test_dry_run_yes_previews_and_deletes_nothing(client_as, superadmin, acme, beta, django_user_model, target):
    url, body, exists = TARGETS[target](acme, django_user_model)

    response = _send(client_as(superadmin), url, body, "?dry_run=yes")

    assert response.status_code == status.HTTP_200_OK, response.data
    assert exists()


@pytest.mark.django_db
@pytest.mark.parametrize("target", list(TARGETS))
@pytest.mark.parametrize(
    "query",
    ["?dry_run=maybe", "?dry_run=", "?dry_run=true&dry_run=false"],
    ids=["not-a-boolean", "blank", "repeated"],
)
def test_a_malformed_dry_run_is_rejected_and_deletes_nothing(
    client_as, superadmin, acme, beta, django_user_model, target, query
):
    url, body, exists = TARGETS[target](acme, django_user_model)

    response = _send(client_as(superadmin), url, body, query)

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.data
    assert [error["attr"] for error in response.data["errors"]] == ["dry_run"]
    assert exists()
