"""An export archive download served by the ASGI stack must reach the client chunk by chunk:
a sync iterator handed to a streaming response is collected whole by Django before the
first byte. The sync test client takes the WSGI path, so this uses the async client."""

import io

import pytest
from django.test import AsyncClient
from django.urls import reverse
from rest_framework_simplejwt.tokens import AccessToken

from rbac.models.enums import Permission, ResourceType
from import_export.models import TransferJob
from import_export.transfer_jobs.archive_store import TransferArchiveStore
from import_export.views import transfer_job_views
from tables.models import Graph
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.storage_backend_fake import FakeStorageBackend

pytestmark = [pytest.mark.asyncio, pytest.mark.django_db(transaction=True)]


@pytest.fixture
def backend(monkeypatch):
    backend = FakeStorageBackend()
    monkeypatch.setattr(
        transfer_job_views, "TransferArchiveStore", lambda: TransferArchiveStore(backend=backend)
    )
    return backend


@pytest.fixture
def exporter(custom_role_user, acme):
    return custom_role_user(
        acme,
        "exporter@example.com",
        {
            ResourceType.FLOWS: Permission.READ | Permission.CREATE | Permission.EXPORT,
            ResourceType.KNOWLEDGE_SOURCES: Permission.READ | Permission.CREATE | Permission.EXPORT,
        },
    )


ARCHIVE = bytes(range(256)) * 9000  # more than one 1 MiB chunk


@pytest.fixture
def stored_export(exporter, acme, backend):
    # The download checks Export again on each item the job's request names.
    flow = Graph.objects.create(name="Support", org=acme)
    job = TransferJob.objects.create(
        org=acme,
        request={"ids": [flow.pk]},
        created_by=exporter,
        kind=TransferJob.Kind.EXPORT,
        main_entity=TransferJob.MainEntity.FLOW,
        status=TransferJob.Status.COMPLETED,
        file_name="flow_support.zip",
    )
    job.archive_key = TransferArchiveStore(backend=backend).upload_file(
        job.id, "export.zip", io.BytesIO(ARCHIVE)
    )
    job.save(update_fields=["archive_key"])
    return job


async def test_a_completed_export_is_served_as_an_async_stream(exporter, acme, stored_export):
    # Per request: AsyncClient does not carry its default headers into the ASGI scope.
    headers = {
        "Authorization": f"Bearer {AccessToken.for_user(exporter)}",
        "X-Organization-Id": str(acme.id),
    }

    response = await AsyncClient().get(
        reverse("transfer-jobs-download", args=[stored_export.id]), headers=headers
    )

    assert response.status_code == 200, response.content
    assert response.streaming is True
    assert response.is_async is True
    assert response["Content-Type"] == "application/zip"
    chunks = [chunk async for chunk in response]
    assert len(chunks) > 1
    assert b"".join(chunks) == ARCHIVE
