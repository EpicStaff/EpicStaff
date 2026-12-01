"""Runs the storage maintenance jobs when manager asks for them through a Redis stream.

The stream carries both jobs: the daily recycle-bin purge (an entry without a job field)
and the check of incomplete multipart uploads every few minutes. Manager owns the clock and
adds one entry per run. All django_app containers read the stream through one consumer
group, so a request reaches exactly one of them.

Requests that piled up while the consumer was away are served by one run of each job named
in the batch: both jobs are idempotent, so one run covers them all. Every entry of the batch
is acknowledged even when a job failed; a failing job must not be retried in a loop, its
next request retries it.
"""

from django.db import close_old_connections
from src.shared.redis_streams import (
    RECYCLE_BIN_PURGE_CONSUMER_GROUP,
    RECYCLE_BIN_PURGE_JOB_FIELD,
    RECYCLE_BIN_PURGE_REQUESTED_AT_FIELD,
    RECYCLE_BIN_PURGE_STREAM,
    STORAGE_MULTIPART_CHECK_JOB,
)
from tables.services.recycle_bin.purge_service import PurgeService
from tables.services.storage_service.incomplete_upload_check import check_incomplete_uploads
from tables.services.stream_request_consumer import StreamRequestConsumer
from utils.logger import logger


class RecycleBinPurgeRequestConsumer(StreamRequestConsumer):
    """Reads storage maintenance requests through one consumer group and runs each job named
    in a batch once."""

    stream = RECYCLE_BIN_PURGE_STREAM
    group = RECYCLE_BIN_PURGE_CONSUMER_GROUP
    description = "Storage maintenance consumer"

    def _handle(self, entries: list) -> None:
        purge_entries = []
        multipart_check_count = 0
        for _entry_id, fields in entries:
            job = (fields or {}).get(RECYCLE_BIN_PURGE_JOB_FIELD)
            if job is None:
                purge_entries.append(fields)
            elif job == STORAGE_MULTIPART_CHECK_JOB:
                multipart_check_count += 1
            else:
                logger.warning("Ignoring storage maintenance request with unknown job {}", job)
        try:
            if purge_entries:
                self._purge(purge_entries)
            if multipart_check_count:
                self._check_incomplete_uploads(multipart_check_count)
        finally:
            try:
                close_old_connections()
            except Exception:
                logger.exception("Closing stale database connections failed")
            finally:
                self._acknowledge([entry_id for entry_id, _fields in entries])

    def _purge(self, purge_entries: list) -> None:
        requested_at = [
            fields[RECYCLE_BIN_PURGE_REQUESTED_AT_FIELD]
            for fields in purge_entries
            if fields and RECYCLE_BIN_PURGE_REQUESTED_AT_FIELD in fields
        ]
        logger.info(
            "Recycle bin purge started for {} request(s), requested at {}",
            len(purge_entries),
            requested_at,
        )
        try:
            close_old_connections()
            counts = PurgeService.purge_expired()
            if counts:
                logger.info(
                    "Recycle bin purge finished: {} row(s) purged ({})",
                    sum(counts.values()),
                    counts,
                )
            else:
                logger.info("Recycle bin purge finished: nothing to purge")
        except Exception:
            logger.exception("Recycle bin purge failed")

    def _check_incomplete_uploads(self, request_count: int) -> None:
        logger.info("Incomplete upload check started for {} request(s)", request_count)
        try:
            close_old_connections()
            check_incomplete_uploads()
            logger.info("Incomplete upload check finished")
        except Exception:
            logger.exception("Incomplete upload check failed")
