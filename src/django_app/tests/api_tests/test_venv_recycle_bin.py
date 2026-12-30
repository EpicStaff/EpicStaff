"""The recycle bin of virtual environments.

A binned venv stays in the sandbox, so its name and libraries are read from there. The
sandbox is the external boundary and the only thing replaced: a small in-memory stand-in
answers the calls the gateway makes.
"""

from unittest.mock import patch

import httpx
import pytest
from foundation.transport.http.errors import ClientConnectionError, ClientNotFoundError
from proxies.sandbox.models import SandboxCustomLibraryBinding, SandboxVenvBinding
from django.db import IntegrityError
from rest_framework import status

from tables.exceptions import NotInRecycleBinError
from tables.models import PythonCode
from tables.services.recycle_bin.purge_service import PurgeService
from tables.services.recycle_bin.restore_service import RestoreService
from tests.sandbox_fake import patched_sandbox
from tools.models import PythonCodeTool

VENVS_URL = "/api/venvs/"


@pytest.fixture
def sandbox():
    with patched_sandbox() as fake:
        yield fake


def _venv(sandbox, org, name, *, libs=None) -> SandboxVenvBinding:
    return sandbox.add_venv(org, name, libs=libs)


def _library(sandbox, org, name) -> SandboxCustomLibraryBinding:
    return sandbox.add_library(org, name)


def _bin_entries(client, **params):
    response = client.get(f"{VENVS_URL}recycle-bin/", params)
    assert response.status_code == status.HTTP_200_OK
    return response.data["results"]


@pytest.mark.django_db
def test_a_deleted_venv_is_listed_in_the_bin_under_its_sandbox_name(auth_client, default_org, sandbox):
    binding = _venv(sandbox, default_org, "data")

    assert auth_client.delete(f"{VENVS_URL}{binding.pk}/").status_code == status.HTTP_204_NO_CONTENT

    assert binding.pk not in [venv["id"] for venv in auth_client.get(VENVS_URL).data["result"]]
    entries = _bin_entries(auth_client)
    assert [(entry["id"], entry["name"]) for entry in entries] == [(binding.pk, "data")]
    assert sandbox.venvs[binding.resource_id]["scope"] == f"recycle-bin:{binding.pk}"


@pytest.mark.django_db
def test_a_binned_venv_frees_its_name(auth_client, default_org, sandbox):
    binding = _venv(sandbox, default_org, "data")
    auth_client.delete(f"{VENVS_URL}{binding.pk}/")
    sandbox.venv_client.create.return_value = {"id": 1, "name": "data", "libs": []}

    response = auth_client.post(VENVS_URL, {"name": "data", "libs": []}, format="json")

    assert response.status_code == status.HTTP_201_CREATED


@pytest.mark.django_db
def test_restore_brings_the_venv_back_into_its_organization(auth_client, default_org, sandbox):
    binding = _venv(sandbox, default_org, "data")
    auth_client.delete(f"{VENVS_URL}{binding.pk}/")

    response = auth_client.post(f"{VENVS_URL}{binding.pk}/restore/")

    assert response.status_code == status.HTTP_200_OK
    assert response.data["id"] == binding.pk
    assert response.data["name"] == "data"
    assert response.data["renamed_from"] is None
    assert SandboxVenvBinding.objects.filter(pk=binding.pk).exists()
    assert sandbox.venvs[binding.resource_id]["scope"] == str(default_org.id)


@pytest.mark.django_db
def test_restore_renames_the_venv_when_a_live_one_took_its_name(auth_client, default_org, sandbox):
    binding = _venv(sandbox, default_org, "data")
    auth_client.delete(f"{VENVS_URL}{binding.pk}/")
    _venv(sandbox, default_org, "data")

    response = auth_client.post(f"{VENVS_URL}{binding.pk}/restore/")

    assert response.status_code == status.HTTP_200_OK
    assert response.data["name"] == "data-2"
    assert response.data["renamed_from"] == "data"
    assert sandbox.venvs[binding.resource_id]["name"] == "data-2"


@pytest.mark.django_db
def test_restore_drops_the_custom_libraries_deleted_since(auth_client, default_org, sandbox):
    _library(sandbox, default_org, "lib-b")
    binding = _venv(
        sandbox,
        default_org,
        "data",
        libs=[
            {"name": "lib-a", "is_custom": True, "specification": ""},
            {"name": "lib-b", "is_custom": True, "specification": ""},
            {"name": "requests", "is_custom": False, "specification": "==2.32.3"},
        ],
    )
    auth_client.delete(f"{VENVS_URL}{binding.pk}/")

    (entry,) = _bin_entries(auth_client)
    assert entry["missing_custom_libraries"] == ["lib-a"]
    notices = [detail["value"] for detail in entry["details"] if detail["format"] == "notice"]
    assert notices == ["Without the custom libraries lib-a: they were deleted."]

    assert auth_client.post(f"{VENVS_URL}{binding.pk}/restore/").status_code == status.HTTP_200_OK

    restored_libs = [library["name"] for library in sandbox.venvs[binding.resource_id]["libs"]]
    assert restored_libs == ["lib-b", "requests"]


@pytest.mark.django_db
def test_search_filters_the_venv_bin_by_its_sandbox_name(auth_client, default_org, sandbox):
    kept = _venv(sandbox, default_org, "data-cleaning")
    other = _venv(sandbox, default_org, "scraper")
    for binding in (kept, other):
        auth_client.delete(f"{VENVS_URL}{binding.pk}/")

    entries = _bin_entries(auth_client, search="DATA")

    assert [entry["id"] for entry in entries] == [kept.pk]


@pytest.mark.django_db
def test_permanent_delete_removes_the_venv_upstream_and_clears_code_links(
    auth_client, superadmin_client_with_org, default_org, sandbox
):
    binding = _venv(sandbox, default_org, "data")
    code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main", venv=binding)
    tool = PythonCodeTool.objects.create(
        python_code=code, org_id=default_org.id, name="Old tool", description=""
    )
    tool.delete()
    auth_client.delete(f"{VENVS_URL}{binding.pk}/")

    response = superadmin_client_with_org.delete(f"{VENVS_URL}{binding.pk}/purge/")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert sandbox.removed == [binding.resource_id]
    assert not SandboxVenvBinding.all_objects.filter(pk=binding.pk).exists()
    code.refresh_from_db()
    assert code.venv_id is None


@pytest.mark.django_db
def test_a_venv_already_gone_upstream_still_purges(
    auth_client, superadmin_client_with_org, default_org, sandbox
):
    binding = _venv(sandbox, default_org, "data")
    auth_client.delete(f"{VENVS_URL}{binding.pk}/")
    sandbox.remove_error = ClientNotFoundError("gone", response=httpx.Response(404))

    response = superadmin_client_with_org.delete(f"{VENVS_URL}{binding.pk}/purge/")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert not SandboxVenvBinding.all_objects.filter(pk=binding.pk).exists()


@pytest.mark.django_db
def test_a_sandbox_failure_keeps_the_venv_in_the_bin(
    auth_client, superadmin_client_with_org, default_org, sandbox
):
    binding = _venv(sandbox, default_org, "data")
    auth_client.delete(f"{VENVS_URL}{binding.pk}/")
    sandbox.remove_error = ClientConnectionError("sandbox down")

    response = superadmin_client_with_org.delete(f"{VENVS_URL}{binding.pk}/purge/")

    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    assert SandboxVenvBinding.deleted_objects.filter(pk=binding.pk).exists()


@pytest.mark.django_db
def test_a_member_may_not_purge_a_venv(auth_client, default_org, sandbox):
    binding = _venv(sandbox, default_org, "data")
    auth_client.delete(f"{VENVS_URL}{binding.pk}/")

    assert auth_client.delete(f"{VENVS_URL}{binding.pk}/purge/").status_code == status.HTTP_403_FORBIDDEN
    assert sandbox.removed == []


@pytest.mark.django_db
def test_a_purge_of_a_venv_restored_meanwhile_leaves_the_sandbox_alone(
    auth_client, default_org, sandbox
):
    binding = _venv(sandbox, default_org, "data")
    auth_client.delete(f"{VENVS_URL}{binding.pk}/")
    # Read before the restore, as a purge request that is already running would have it.
    stale = SandboxVenvBinding.deleted_objects.get(pk=binding.pk)
    assert auth_client.post(f"{VENVS_URL}{binding.pk}/restore/").status_code == status.HTTP_200_OK

    with pytest.raises(NotInRecycleBinError):
        PurgeService.purge(stale, actor="test")

    assert sandbox.removed == []
    assert SandboxVenvBinding.objects.filter(pk=binding.pk).exists()


@pytest.mark.django_db
def test_a_restore_that_fails_in_this_database_leaves_the_sandbox_alone(
    auth_client, default_org, sandbox
):
    binding = _venv(sandbox, default_org, "data")
    auth_client.delete(f"{VENVS_URL}{binding.pk}/")
    updates_before = len(sandbox.updates)

    with patch.object(RestoreService, "_restore_batch", side_effect=IntegrityError("taken")):
        response = auth_client.post(f"{VENVS_URL}{binding.pk}/restore/")

    assert response.status_code == status.HTTP_409_CONFLICT
    assert len(sandbox.updates) == updates_before
    assert sandbox.venvs[binding.resource_id]["scope"] == f"recycle-bin:{binding.pk}"
    assert SandboxVenvBinding.deleted_objects.filter(pk=binding.pk).exists()


@pytest.mark.django_db
def test_a_sandbox_failure_on_restore_keeps_the_venv_in_the_bin(auth_client, default_org, sandbox):
    binding = _venv(sandbox, default_org, "data")
    auth_client.delete(f"{VENVS_URL}{binding.pk}/")
    sandbox.update_error = ClientConnectionError("sandbox down")

    response = auth_client.post(f"{VENVS_URL}{binding.pk}/restore/")

    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    assert SandboxVenvBinding.deleted_objects.filter(pk=binding.pk).exists()


@pytest.mark.django_db
def test_restore_sends_the_libraries_of_a_venv_that_did_not_finish_building(
    auth_client, default_org, sandbox
):
    _library(sandbox, default_org, "lib-b")
    binding = sandbox.add_venv(
        default_org,
        "data",
        libs=[{"name": "lib-b", "is_custom": True, "specification": ""}],
        status="failed",
    )
    auth_client.delete(f"{VENVS_URL}{binding.pk}/")

    assert auth_client.post(f"{VENVS_URL}{binding.pk}/restore/").status_code == status.HTTP_200_OK

    _venv_id, payload = sandbox.updates[-1]
    assert [library["name"] for library in payload["libs"]] == ["lib-b"]


@pytest.mark.django_db
@pytest.mark.parametrize("waiting_status", ["declared", "waiting"])
def test_a_deleted_venv_that_waits_to_be_built_is_not_built(
    auth_client, default_org, sandbox, waiting_status
):
    binding = sandbox.add_venv(default_org, "data", status=waiting_status)

    assert auth_client.delete(f"{VENVS_URL}{binding.pk}/").status_code == status.HTTP_204_NO_CONTENT

    assert sandbox.venvs[binding.resource_id]["status"] == "stopped"


@pytest.mark.django_db
def test_a_venv_stopped_by_its_delete_is_built_again_on_restore(auth_client, default_org, sandbox):
    binding = sandbox.add_venv(
        default_org,
        "data",
        libs=[{"name": "requests", "is_custom": False, "specification": "==2.32.3"}],
        status="declared",
    )
    auth_client.delete(f"{VENVS_URL}{binding.pk}/")

    assert auth_client.post(f"{VENVS_URL}{binding.pk}/restore/").status_code == status.HTTP_200_OK

    # Sending the libraries is what declares the venv anew in the sandbox.
    _venv_id, payload = sandbox.updates[-1]
    assert [library["name"] for library in payload["libs"]] == ["requests"]
