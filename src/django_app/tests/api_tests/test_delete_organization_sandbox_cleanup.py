"""DELETE /api/admin/organizations/<id>/: the organization's sandbox venvs and custom libraries go with it."""

import httpx
import pytest
from rest_framework import status

from proxies.sandbox.clients import SandboxClient
from proxies.sandbox.models import SandboxCustomLibraryBinding, SandboxVenvBinding
from rbac.models import Organization
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


class FakeSandbox:
    """The sandbox's HTTP API. Sandbox clients send their requests here instead of on the wire,
    so a recorded request is the request that would leave the process."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.reachable = True

    def send(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if not self.reachable:
            raise httpx.ConnectError("sandbox down", request=request)
        if request.method == "DELETE":
            return httpx.Response(204, request=request)
        resource_id = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json={"id": resource_id, "name": resource_id}, request=request)

    def removed(self) -> list[str]:
        return [request.url.path for request in self.requests if request.method == "DELETE"]


@pytest.fixture
def sandbox(monkeypatch):
    fake = FakeSandbox()
    monkeypatch.setattr(SandboxClient, "send", lambda client, request, **_: fake.send(request))
    return fake


@pytest.fixture(autouse=True)
def _stub_storage(mocker):
    # Object storage is an external boundary; the deletion lists and removes the org's prefix there.
    backend = mocker.MagicMock()
    backend.list_all_objects.return_value = []
    mocker.patch("tables.services.organization_deletion.get_storage_backend", return_value=backend)
    # Removing the org's storage IAM user talks to the MinIO admin API.
    mocker.patch(
        "rbac.governance.organizations.org_storage_provisioning_service.deprovision_for_organization"
    )


@pytest.fixture
def sandbox_resources(acme, beta):
    for org, prefix in ((acme, "acme"), (beta, "beta")):
        SandboxVenvBinding.objects.create(org=org, resource_id=f"{prefix}-venv-1")
        SandboxVenvBinding.objects.create(org=org, resource_id=f"{prefix}-venv-2")
        SandboxCustomLibraryBinding.objects.create(org=org, resource_id=f"{prefix}-library-1")


def _delete(client_as, superadmin, organization):
    return client_as(superadmin).delete(
        f"/api/admin/organizations/{organization.pk}/",
        data={"verification_phrase": f"delete-{organization.name}"},
        format="json",
    )


@pytest.mark.django_db
def test_the_delete_removes_only_the_deleted_orgs_venvs_and_then_its_libraries_from_the_sandbox(
    client_as, superadmin, acme, beta, sandbox, sandbox_resources, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        response = _delete(client_as, superadmin, acme)

    assert response.status_code == status.HTTP_200_OK
    removed = sandbox.removed()
    # Venvs first: the sandbox refuses to remove a library while a venv still names it.
    assert sorted(removed[:2]) == ["/venvs/acme-venv-1", "/venvs/acme-venv-2"]
    assert removed[2:] == ["/custom-libraries/acme-library-1"]
    assert SandboxVenvBinding.objects.filter(org=beta).count() == 2
    assert SandboxCustomLibraryBinding.objects.filter(org=beta).count() == 1


@pytest.mark.django_db
def test_nothing_is_removed_from_the_sandbox_before_the_delete_commits(
    client_as, superadmin, acme, sandbox, sandbox_resources, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        _delete(client_as, superadmin, acme)
    # A rollback must keep the sandbox resources.
    assert sandbox.removed() == []

    for callback in callbacks:
        callback()

    assert "/custom-libraries/acme-library-1" in sandbox.removed()


@pytest.mark.django_db
def test_an_unreachable_sandbox_leaves_the_org_deleted(
    client_as, superadmin, acme, sandbox, sandbox_resources, django_capture_on_commit_callbacks
):
    acme_id = acme.pk
    sandbox.reachable = False

    with django_capture_on_commit_callbacks(execute=True):
        response = _delete(client_as, superadmin, acme)

    assert response.status_code == status.HTTP_200_OK
    assert not Organization.objects.filter(pk=acme_id).exists()
    # The sandbox was asked, and its failure did not escape the committed delete.
    assert sandbox.removed() != []
