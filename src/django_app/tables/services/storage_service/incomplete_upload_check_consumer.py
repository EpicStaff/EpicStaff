"""Runs the incomplete-upload check when manager asks for it through a Redis stream.

Manager owns the clock and adds one entry every few minutes. All django_app containers read
the stream through one consumer group, so a request reaches exactly one of them.

Requests that piled up while the consumer was away are served by a single check: the check
is idempotent, so one run covers them all. Every entry of the batch is acknowledged even
when the check failed; a failing check must not be retried in a loop, the next request
retries it.
"""

from django.db import close_old_connections
from src.shared.redis_streams import (
    INCOMPLETE_UPLOAD_CHECK_CONSUMER_GROUP,
    INCOMPLETE_UPLOAD_CHECK_STREAM,
)
from tables.services.storage_service.incomplete_upload_check import check_incomplete_uploads
from tables.services.stream_request_consumer import StreamRequestConsumer
from utils.logger import logger


class IncompleteUploadCheckRequestConsumer(StreamRequestConsumer):
    """Reads check requests through one consumer group and runs the check once per batch."""

    stream = INCOMPLETE_UPLOAD_CHECK_STREAM
    group = INCOMPLETE_UPLOAD_CHECK_CONSUMER_GROUP
    description = "Incomplete upload check consumer"

    def _handle(self, entries: list) -> None:
        logger.info("Incomplete upload check started for {} request(s)", len(entries))
        try:
            close_old_connections()
            check_incomplete_uploads()
            logger.info("Incomplete upload check finished")
        except Exception:
            logger.exception("Incomplete upload check failed")
        finally:
            try:
                close_old_connections()
            except Exception:
                logger.exception("Closing stale database connections failed")
            finally:
                self._acknowledge([entry_id for entry_id, _fields in entries])
