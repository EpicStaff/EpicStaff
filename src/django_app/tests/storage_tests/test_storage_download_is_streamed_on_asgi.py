"""Storage downloads served by the ASGI stack (gunicorn + uvicorn worker) must reach the
client chunk by chunk: a sync iterator handed to a streaming response is collected whole
by Django before the first byte, which exhausted a worker's memory on a large file.

The sync test client takes the WSGI path, where a sync iterator does stream, so these
tests use the async client."""

import io
import os
import zipfile
from unittest.mock import patch

import pytest
from django.test import AsyncClient
from rest_framework_simplejwt.tokens import AccessToken

from tables.services.storage_service.dataclasses import ObjectStream
from tables.services.storage_service.manager import StorageManager
from tests.storage_tests.in_memory_backend import InMemoryStorageBackend
from tests.storage_tests.storage_writes import store_object

pytestmark = [pytest.mark.asyncio, pytest.mark.django_db(transaction=True)]

SIZE = 3 * 1024 * 1024


@pytest.fixture
def backend():
    backend = InMemoryStorageBackend(organization_prefix="")
    with patch(
        "tables.views.storage_views.get_storage_manager", return_value=StorageManager(backend)
    ):
        yield backend


@pytest.fixture
def pulled_chunks(monkeypatch):
    """Chunk pulls made on streams the backend opened for a download, counted."""
    pulls = []
    real_open = InMemoryStorageBackend.open_object

    def counting_open(self, path, first=None, last=None):
        stream = real_open(self, path, first, last)

        def counted():
            for chunk in stream.chunks:
                pulls.append(len(chunk))
                yield chunk

        return ObjectStream(counted(), stream.content_length, stream.content_range)

    monkeypatch.setattr(InMemoryStorageBackend, "open_object", counting_open)
    return pulls


@pytest.fixture
def payload(backend, default_org, regular_user):
    data = os.urandom(SIZE)
    store_object(backend, default_org.id, "folder/big.bin", data)
    return data


class _AuthenticatedAsyncClient:
    """AsyncClient does not carry its default headers into the ASGI scope, so send them per request."""

    def __init__(self, headers):
        self._headers = headers
        self._client = AsyncClient()

    async def get(self, path, data=None, headers=None):
        return await self._client.get(path, data, headers={**self._headers, **(headers or {})})

    async def post(self, path, data=None, content_type="application/json"):
        return await self._client.post(
            path, data, content_type=content_type, headers=self._headers
        )


@pytest.fixture
def client(regular_user, default_org):
    token = str(AccessToken.for_user(regular_user))
    return _AuthenticatedAsyncClient(
        {"Authorization": f"Bearer {token}", "X-Organization-Id": str(default_org.id)}
    )


async def _read(response) -> list[bytes]:
    return [chunk async for chunk in response]


@pytest.mark.parametrize("endpoint", ["download", "preview"])
async def test_a_file_is_served_as_an_async_stream_in_several_chunks(client, payload, endpoint):
    response = await client.get(f"/api/storage/{endpoint}/", {"path": "folder/big.bin"})

    assert response.status_code == 200
    assert response.streaming is True
    assert response.is_async is True
    assert response["Content-Length"] == str(SIZE)
    assert response["Accept-Ranges"] == "bytes"
    chunks = await _read(response)
    assert len(chunks) > 1
    assert b"".join(chunks) == payload


@pytest.mark.parametrize("endpoint", ["download", "preview"])
async def test_a_range_of_a_file_is_served_as_an_async_stream(client, payload, endpoint):
    response = await client.get(
        f"/api/storage/{endpoint}/", {"path": "folder/big.bin"}, headers={"Range": "bytes=0-99"}
    )

    assert response.status_code == 206
    assert response.is_async is True
    assert response["Content-Range"] == f"bytes 0-99/{SIZE}"
    assert b"".join(await _read(response)) == payload[:100]


@pytest.mark.parametrize("endpoint", ["download", "preview"])
async def test_the_first_chunk_is_sent_after_reading_only_one_chunk_from_storage(
    client, payload, pulled_chunks, endpoint
):
    response = await client.get(f"/api/storage/{endpoint}/", {"path": "folder/big.bin"})

    stream = aiter(response)
    first = await anext(stream)
    pulled_before_second = len(pulled_chunks)
    await stream.aclose()

    assert first == payload[: len(first)]
    assert pulled_before_second == 1


async def test_a_folder_zip_is_served_as_an_async_stream(client, payload):
    response = await client.post(
        "/api/storage/download-zip/", {"paths": ["folder"]}
    )

    assert response.status_code == 200
    assert response.streaming is True
    assert response.is_async is True
    assert response["Content-Type"] == "application/zip"
    assert response["Content-Disposition"] == 'attachment; filename="folder.zip"'
    chunks = await _read(response)
    assert len(chunks) > 1
    assert zipfile.ZipFile(io.BytesIO(b"".join(chunks))).read("big.bin") == payload
