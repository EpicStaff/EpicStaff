"""Which multipart uploads in progress the app itself started.

The incomplete-upload count (`quota.org_incomplete_upload_bytes`) nets an upload's parts
against the live row at its key only for an upload the app started: the app writes that row
from its own quota check before it completes the upload, so counting both would refuse runs
for bytes already admitted. Any other upload, whatever row its key has, counts in full: run
code could otherwise park parts under the key of a file it wrote, uncounted.

The app records the upload id of each multipart upload it starts in django's Redis, one key
per upload expiring after `UPLOAD_MAX_DURATION`, the longest an upload may stream, and
forgets it once the upload is completed or aborted. The record can be trusted because run
code never reaches this Redis: it runs in `sandbox_worker`, which is only on
`sandbox-worker-network` (Redis is not) and gets no Redis address or password.

Redis failing never stops an upload nor lets bytes go uncounted: an upload that could not
be recorded, or a check that could not read the records, counts in full.
"""

import math
from collections.abc import Collection

import redis
from django.conf import settings
from tables.services.redis_service import RedisService
from utils.logger import logger

_KEY_PREFIX = "storage:app_multipart_upload:"


def _key(upload_id: str) -> str:
    return f"{_KEY_PREFIX}{upload_id}"


def record_app_upload(upload_id: str) -> None:
    """Record a multipart upload the app started, until `UPLOAD_MAX_DURATION` has passed.

    A Redis failure is logged and the upload goes on: unrecorded, its parts count in full,
    an overcount and never an undercount.
    """
    try:
        RedisService().redis_client.set(
            _key(upload_id), "1", ex=math.ceil(settings.UPLOAD_MAX_DURATION)
        )
    except redis.RedisError as error:
        logger.warning(
            "Could not record app multipart upload {}; its parts count in full: {}",
            upload_id,
            error,
        )


def forget_app_upload(upload_id: str) -> None:
    """Drop the record of a completed or aborted upload. Best-effort: on a Redis failure the
    record expires by itself."""
    try:
        RedisService().redis_client.delete(_key(upload_id))
    except redis.RedisError as error:
        logger.warning("Could not forget app multipart upload {}: {}", upload_id, error)


def app_upload_ids(upload_ids: Collection[str]) -> set[str]:
    """The ids among `upload_ids` the app recorded as its own, in one round trip.

    On a Redis failure none is: every upload then counts in full, so the quota fails closed.
    """
    if not upload_ids:
        return set()
    ordered = list(upload_ids)
    try:
        values = RedisService().redis_client.mget([_key(upload_id) for upload_id in ordered])
    except redis.RedisError as error:
        logger.warning(
            "Could not read the app's multipart uploads; counting every upload in full: {}",
            error,
        )
        return set()
    return {
        upload_id for upload_id, value in zip(ordered, values, strict=True) if value is not None
    }
