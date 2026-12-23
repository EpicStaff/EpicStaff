"""Exporting and importing a venv or a custom library on its own, through their endpoints.

The export runs as the real export job and the import through the synchronous
`import/`; the sandbox is the external boundary and the only thing replaced. The
round trips themselves are in `test_custom_library_round_trips.py`.
"""

from unittest.mock import MagicMock

import pytest
from proxies.sandbox.models import SandboxCustomLibraryBinding, SandboxVenvBinding
from rbac.models.enums import Permission, ResourceType
from rest_framework import status
from user_audit import recorder

from tables.models.transfer_job_models import TransferJob
from tests.api_tests.role_grant_clients import client_with_grants
from tests.import_export_tests.test_custom_library_export import custom_venv
from tests.import_export_tests.venv_fakes import upstream_library, upstream_wheel
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.transfer_job_helpers import export_via_job

pytestmark = pytest.mark.django_db

READ = int(Permission.READ)
CREATE = int(Permission.CREATE)
EXPORT = int(Permission.EXPORT)


@pytest.fixture(autouse=True)
def no_queue(monkeypatch):
    # Jobs are run by hand here.
    from tables.services.transfer_jobs import job_service

    monkeypatch.setattr(job_service, "enqueue_transfer_job", lambda job: None)


@pytest.fixture
def sent_events(monkeypatch, settings):
    settings.USER_AUDIT_TRAIL_ENABLED = True
    events = []
    monkeypatch.setattr(recorder, "get_user_audit_sender", lambda: MagicMock(send=events.extend))
    return events


def _client(org, django_user_model, email, **permissions):
    return client_with_grants(
        org=org,
        django_user_model=django_user_model,
        email=email,
        resource_permissions={resource.value: bits for resource, bits in permissions.items()},
    )


@pytest.fixture
def beta_exporter(beta, django_user_model):
    return _client(
        beta,
        django_user_model,
        "venv-exporter@example.com",
        **{ResourceType.VENVS: READ | EXPORT, ResourceType.CUSTOM_LIBRARIES: READ | EXPORT},
    )


@pytest.fixture
def acme_importer(acme, django_user_model):
    return _client(
        acme,
        django_user_model,
        "venv-importer@example.com",
        **{ResourceType.VENVS: READ | CREATE, ResourceType.CUSTOM_LIBRARIES: READ | CREATE},
    )


@pytest.fixture
def beta_library(beta, library_sandbox):
    library = upstream_library(library_sandbox, beta, library_id=77)
    upstream_wheel(library_sandbox, 77, "1.0", wheel_id=501)
    return library


@pytest.fixture
def exported_library(beta_exporter, beta_library):
    exported = export_via_job(
        beta_exporter, "/api/custom-libraries/export-jobs/", {"ids": [beta_library.id]}
    )
    assert exported.job.status == TransferJob.Status.COMPLETED, exported.job.error
    return exported


@pytest.fixture
def exported_venv(beta_exporter, beta, sandbox, beta_library):
    venv = custom_venv(sandbox, beta, venv_id=4711)
    exported = export_via_job(beta_exporter, "/api/venvs/export-jobs/", {"ids": [venv.id]})
    assert exported.job.status == TransferJob.Status.COMPLETED, exported.job.error
    return exported


@pytest.mark.parametrize(
    "url, denied",
    [
        ("/api/venvs/export-jobs/", ResourceType.VENVS),
        ("/api/custom-libraries/export-jobs/", ResourceType.CUSTOM_LIBRARIES),
    ],
)
def test_export_without_export_right_is_forbidden(
    url, denied, beta, django_user_model, sandbox, beta_library
):
    venv = custom_venv(sandbox, beta, venv_id=4711)
    permissions = {ResourceType.VENVS: READ | EXPORT, ResourceType.CUSTOM_LIBRARIES: READ | EXPORT}
    permissions[denied] = READ
    client = _client(beta, django_user_model, "reader@example.com", **permissions)
    item_id = venv.id if denied == ResourceType.VENVS else beta_library.id

    response = client.post(url, {"ids": [item_id]}, format="json")

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert not TransferJob.objects.exists()


@pytest.mark.parametrize(
    "url", ["/api/venvs/export-jobs/", "/api/custom-libraries/export-jobs/"]
)
def test_export_of_another_organizations_item_is_not_found(
    url, acme, django_user_model, beta, sandbox, beta_library
):
    venv = custom_venv(sandbox, beta, venv_id=4711)
    client = _client(
        acme,
        django_user_model,
        "acme-exporter@example.com",
        **{ResourceType.VENVS: READ | EXPORT, ResourceType.CUSTOM_LIBRARIES: READ | EXPORT},
    )
    item_id = venv.id if "venvs" in url else beta_library.id

    response = client.post(url, {"ids": [item_id]}, format="json")

    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert not TransferJob.objects.exists()


def test_venv_export_without_read_on_custom_libraries_fails_the_job(
    beta, django_user_model, sandbox, beta_library
):
    venv = custom_venv(sandbox, beta, venv_id=4711)
    client = _client(
        beta, django_user_model, "venvs-only@example.com", **{ResourceType.VENVS: READ | EXPORT}
    )

    exported = export_via_job(client, "/api/venvs/export-jobs/", {"ids": [venv.id]})

    assert exported.job.status == TransferJob.Status.FAILED
    assert exported.job.error["code"] == "permission_denied"


def test_library_without_a_built_version_fails_the_export(beta_exporter, beta, library_sandbox):
    library = upstream_library(library_sandbox, beta, library_id=77)
    upstream_wheel(library_sandbox, 77, "1.0", status="building", wheel_id=501)

    exported = export_via_job(
        beta_exporter, "/api/custom-libraries/export-jobs/", {"ids": [library.id]}
    )

    assert exported.job.status == TransferJob.Status.FAILED
    assert exported.job.error["code"] == "custom_library_unbuilt"


def test_library_no_build_has_named_yet_fails_the_export_as_unbuilt(
    beta_exporter, beta, library_sandbox
):
    # The sandbox names a library after its first built version.
    library = upstream_library(library_sandbox, beta, name=None, library_id=77)
    upstream_wheel(library_sandbox, 77, "1.0", status="failed", wheel_id=501)

    exported = export_via_job(
        beta_exporter, "/api/custom-libraries/export-jobs/", {"ids": [library.id]}
    )

    assert exported.job.status == TransferJob.Status.FAILED
    assert exported.job.error["code"] == "custom_library_unbuilt"
    assert exported.job.display_name == ""


@pytest.mark.parametrize(
    "url, missing_create",
    [
        ("/api/venvs/import/", ResourceType.VENVS),
        ("/api/venvs/import/", ResourceType.CUSTOM_LIBRARIES),
        ("/api/custom-libraries/import/", ResourceType.CUSTOM_LIBRARIES),
    ],
)
def test_import_without_create_writes_nothing(
    url, missing_create, exported_venv, exported_library, acme, django_user_model, library_sandbox
):
    permissions = {ResourceType.VENVS: READ | CREATE, ResourceType.CUSTOM_LIBRARIES: READ | CREATE}
    permissions[missing_create] = READ
    client = _client(acme, django_user_model, "no-create@example.com", **permissions)
    exported = exported_venv if "venvs" in url else exported_library
    uploads_before = list(library_sandbox.uploads)

    response = client.post(url, {"file": exported.upload()}, format="multipart")

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert not SandboxVenvBinding.objects.filter(org_id=acme.id).exists()
    assert not SandboxCustomLibraryBinding.objects.filter(org_id=acme.id).exists()
    assert library_sandbox.uploads == uploads_before


@pytest.mark.parametrize(
    "url, exported_fixture",
    [
        ("/api/venvs/import/inspect/", "exported_venv"),
        ("/api/custom-libraries/import/inspect/", "exported_library"),
    ],
)
def test_inspect_reads_the_archive_without_importing(
    url, exported_fixture, request, acme_importer, acme
):
    exported = request.getfixturevalue(exported_fixture)

    response = acme_importer.post(url, {"file": exported.upload()}, format="multipart")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert "review_items" in response.json()
    assert not SandboxVenvBinding.objects.filter(org_id=acme.id).exists()
    assert not SandboxCustomLibraryBinding.objects.filter(org_id=acme.id).exists()


def test_import_of_another_entitys_file_is_refused(acme_importer, exported_venv, acme):
    response = acme_importer.post(
        "/api/custom-libraries/import/", {"file": exported_venv.upload()}, format="multipart"
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert not SandboxCustomLibraryBinding.objects.filter(org_id=acme.id).exists()


def test_importing_a_library_the_organization_already_has_reuses_it(
    acme_importer,
    exported_library,
    acme,
    library_sandbox,
    sent_events,
    django_capture_on_commit_callbacks,
):
    own = upstream_library(library_sandbox, acme, library_id=91)
    upstream_wheel(library_sandbox, 91, "1.0", wheel_id=601)
    # The same bytes the exported 1.0 carries, so it is the same library.
    library_sandbox.wheels[91][0]["content"] = b"wheel 77 1.0"
    uploads_before = list(library_sandbox.uploads)

    with django_capture_on_commit_callbacks(execute=True):
        response = acme_importer.post(
            "/api/custom-libraries/import/",
            {"file": exported_library.upload()},
            format="multipart",
        )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json()["CustomLibrary"]["created"]["count"] == 0
    assert list(SandboxCustomLibraryBinding.objects.filter(org_id=acme.id)) == [own]
    assert library_sandbox.uploads == uploads_before
    assert sent_events == []


def test_importing_a_different_library_of_the_same_name_is_refused(
    acme_importer, exported_library, acme, library_sandbox
):
    upstream_library(library_sandbox, acme, library_id=91)
    upstream_wheel(library_sandbox, 91, "1.0", wheel_id=601)

    response = acme_importer.post(
        "/api/custom-libraries/import/", {"file": exported_library.upload()}, format="multipart"
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "custom_library_conflict" in str(response.content)


@pytest.mark.parametrize(
    "url, exported_fixture, binding_model, target_type, name",
    [
        ("/api/venvs/import/", "exported_venv", SandboxVenvBinding, "venv", "scraper-venv"),
        (
            "/api/custom-libraries/import/",
            "exported_library",
            SandboxCustomLibraryBinding,
            "custom library",
            "acme-core",
        ),
    ],
)
def test_import_records_the_created_item_by_its_name(
    url,
    exported_fixture,
    binding_model,
    target_type,
    name,
    request,
    acme_importer,
    acme,
    sandbox,
    sent_events,
    django_capture_on_commit_callbacks,
):
    exported = request.getfixturevalue(exported_fixture)

    with django_capture_on_commit_callbacks(execute=True):
        response = acme_importer.post(url, {"file": exported.upload()}, format="multipart")

    assert response.status_code == status.HTTP_200_OK, response.content
    binding = binding_model.objects.get(org_id=acme.id)
    assert [
        (event.action, event.target_type, event.target_id, event.target_name)
        for event in sent_events
    ] == [("created", target_type, str(binding.pk), name)]
