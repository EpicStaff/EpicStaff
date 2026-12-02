"""The app records each multipart upload it streams while it is in progress, and only then.

The incomplete-upload count nets an upload against the live row at its key only when the
app recorded it as its own, so the record must exist while the upload is in progress and be
gone once the upload is completed or aborted. It expires after the longest an upload may
stream (`UPLOAD_MAX_DURATION`). Redis failing never stops an upload.

S3 backend over the dict-backed S3 client, Redis in memory.
"""

import pytest
from tables.services.storage_service.app_multipart_uploads import (
    app_upload_ids,
    record_app_upload,
)

from tests.storage_tests.in_memory_backend import FakeS3Client, async_chunks, make_s3_backend

PART_SIZE = 4
# FakeS3Client gives every multipart upload this id.
UPLOAD_ID = "upload-1"


@pytest.fixture
def client():
    return FakeS3Client()


@pytest.fixture
def backend(client):
    return make_s3_backend(client, part_size=PART_SIZE)


@pytest.mark.asyncio
async def test_the_upload_is_the_app_s_while_in_progress_and_forgotten_once_completed(
    backend, client, django_redis
):
    seen_while_in_progress = []

    async def before_commit(_size):
        seen_while_in_progress.append(app_upload_ids([UPLOAD_ID]))

    await backend.upload_chunks("org_1/big.bin", async_chunks(b"x" * 10), before_commit=before_commit)

    assert seen_while_in_progress == [{UPLOAD_ID}]
    assert client.completed is not None
    assert app_upload_ids([UPLOAD_ID]) == set()


@pytest.mark.asyncio
async def test_an_aborted_upload_is_forgotten(backend, client, django_redis):
    async def refuse(_size):
        raise RuntimeError("over quota")

    with pytest.raises(RuntimeError):
        await backend.upload_chunks("org_1/big.bin", async_chunks(b"x" * 10), before_commit=refuse)

    assert client.aborted
    assert app_upload_ids([UPLOAD_ID]) == set()


@pytest.mark.asyncio
async def test_a_body_under_one_part_records_nothing(backend, client, django_redis):
    await backend.upload_chunks("org_1/small.bin", async_chunks(b"abc"))

    assert django_redis.keys() == []


@pytest.mark.asyncio
async def test_an_upload_completes_when_redis_is_unreachable(
    backend, client, unreachable_django_redis
):
    total = await backend.upload_chunks("org_1/big.bin", async_chunks(b"x" * 10))

    assert total == 10
    assert [part["PartNumber"] for part in client.completed] == [1, 2, 3]


@pytest.mark.parametrize(
    ("max_duration", "ttl"), [(5 * 3600.0, 5 * 3600), (90.5, 91)], ids=["whole", "fractional"]
)
def test_a_record_expires_after_the_longest_an_upload_may_stream(
    settings, django_redis, max_duration, ttl
):
    settings.UPLOAD_MAX_DURATION = max_duration

    record_app_upload(UPLOAD_ID)

    [key] = django_redis.keys()
    assert django_redis.ttl(key) == ttl


def test_only_recorded_uploads_are_the_app_s(django_redis):
    record_app_upload("mine")

    assert app_upload_ids(["mine", "run-code-s"]) == {"mine"}


def test_no_upload_is_the_app_s_when_redis_is_unreachable(unreachable_django_redis):
    assert app_upload_ids(["mine"]) == set()
