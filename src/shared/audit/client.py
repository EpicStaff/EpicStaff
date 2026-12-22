import asyncio
import contextlib
import json
from dataclasses import dataclass

import httpx
from loguru import logger
from src.shared.audit.protocols import AuditEventLike
from src.shared.audit.surrogates import without_lone_surrogates

_DEFAULT_BATCH_SIZE = 200
_DEFAULT_BATCH_INTERVAL_SECONDS = 1.5
_DEFAULT_MAX_RETRIES = 3
_DEFAULT_MAX_QUEUE_SIZE = 10_000
_RETRY_BACKOFFS_SECONDS = (0.2, 0.5, 1.0)
_LOG_EVERY_NTH_DROP = 100


class AuditClient[T: AuditEventLike]:
    """
    Async, batching, best-effort client for sending audit-domain events to
    their ingest endpoint. Generic over the event type (SessionAuditEvent
    today; a future UserActionEvent reuses this class unchanged) and
    parameterized by which ingest path it targets - domain-specific
    instantiation, shared mechanics.

    An audit failure must never affect the caller's primary work: emit()
    never raises, and a persistently-failing batch is dropped (logged)
    rather than retried forever.
    """

    def __init__(
        self,
        *,
        base_url: str,
        ingest_path: str,
        api_key: str,
        enabled: bool = True,
        batch_size: int = _DEFAULT_BATCH_SIZE,
        batch_interval_seconds: float = _DEFAULT_BATCH_INTERVAL_SECONDS,
        max_retries: int = _DEFAULT_MAX_RETRIES,
        max_queue_size: int = _DEFAULT_MAX_QUEUE_SIZE,
        http_client: httpx.AsyncClient | None = None,
    ):
        """
        http_client: inject a pre-built httpx.AsyncClient (e.g. one backed
        by httpx.MockTransport) for testing. Production callers should leave
        this unset - a real client is built automatically.

        max_queue_size: upper bound on events waiting for the flush loop.
        During an auditor outage the loop stalls in retries while emit()
        keeps enqueueing, so an unbounded queue would grow without limit;
        once full, new events are dropped and counted instead.
        """
        self._url = f"{base_url.rstrip('/')}{ingest_path}"
        self._api_key = api_key
        self._enabled = enabled
        self._batch_size = batch_size
        self._batch_interval_seconds = batch_interval_seconds
        self._max_retries = max_retries

        self._queue: asyncio.Queue[T] = asyncio.Queue(maxsize=max_queue_size)
        self._dropped_on_full_queue_count = 0
        self._flush_task: asyncio.Task | None = None
        self._http_client: httpx.AsyncClient | None = None

        if self._enabled:
            self._http_client = http_client or httpx.AsyncClient()
            self._flush_task = asyncio.create_task(self._flush_loop())
            self._flush_task.add_done_callback(self._on_flush_task_done)
        else:
            logger.warning(
                "AuditClient for {} constructed with enabled=False - "
                "every emit() call will silently no-op.",
                self._url,
            )

    async def emit(self, event: T) -> None:
        """Never raises - enqueues for background flush, or no-ops if disabled."""
        if not self._enabled:
            return
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            self._dropped_on_full_queue_count += 1
            # An outage drops at event rate, not batch rate - logging every
            # single drop would flood the logs for as long as it lasts. Log
            # the first one immediately (so it's not missed) and then only
            # every _LOG_EVERY_NTH_DROP after that.
            if (
                self._dropped_on_full_queue_count == 1
                or self._dropped_on_full_queue_count % _LOG_EVERY_NTH_DROP == 0
            ):
                logger.warning(
                    "Audit queue for {} is full ({} event(s)), dropping event {}; "
                    "{} event(s) dropped on a full queue so far",
                    self._url,
                    self._queue.maxsize,
                    event.id,
                    self._dropped_on_full_queue_count,
                )

    def _on_flush_task_done(self, task: asyncio.Task) -> None:
        """
        get_session_audit_writer() is a process-wide lru_cache(maxsize=1)
        singleton - if this task ever dies (cancellation aside), every
        future emit() call for the rest of the process's life silently
        enqueues into a queue nobody drains again: put_nowait() never
        raises, so there is no other signal that audit has gone dark.
        Observed in practice: the loop died mid-session with zero error
        logged anywhere, and every session afterwards produced a complete
        Postgres trace but zero OpenSearch documents. _flush_loop's own
        try/except (below) is the real fix - this callback is the last-
        resort visibility net for any escape it doesn't anticipate.
        """
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error(
                "Audit flush loop for {} died unexpectedly - all further "
                "emit() calls will silently no-op for the rest of this "
                "process's life. Error: {!r}",
                self._url,
                exc,
            )

    async def _flush_loop(self) -> None:
        while True:
            try:
                batch = await self._collect_batch()
                if batch:
                    await self._send_batch(batch)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                # Never let one bad iteration kill the loop permanently -
                # see _on_flush_task_done's docstring for why that's so much
                # worse here than in a typical background task.
                logger.warning("Audit flush loop iteration failed, continuing: {}", e)

    async def _collect_batch(self) -> list[T]:
        """Batches by size-or-time, whichever hits first."""
        batch: list[T] = [await self._queue.get()]

        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._batch_interval_seconds
        while len(batch) < self._batch_size:
            remaining = deadline - loop.time()
            if remaining <= 0:
                break
            try:
                batch.append(await asyncio.wait_for(self._queue.get(), timeout=remaining))
            except TimeoutError:
                break

        return batch

    async def _send_batch(self, batch: list[T]) -> None:
        """
        Send one batch, encoding and retrying each event on its own.

        The client is shared by every organization's runs, so one event that
        cannot be encoded must not cost the batch its unrelated events. Each
        event is dumped, cleaned of lone surrogates (replaced by U+FFFD, which
        UTF-8 could not encode) and encoded separately; an event that still
        fails is logged and dropped alone. The request body is joined from the
        encoded events, so a retry after a 207 resends only the events the
        auditor reported as retryable, without encoding anything again.
        """
        pending: list[_EncodedEvent] = []
        for event in batch:
            try:
                pending.append(_encode_event(event))
            except Exception as e:
                logger.warning("Dropping unencodable audit event {}: {!r}", event.id, e)
        if not pending:
            return

        last_error: Exception | None = None
        for attempt in range(self._max_retries):
            try:
                response = await self._http_client.post(
                    self._url,
                    content=b"[" + b",".join(encoded.body for encoded in pending) + b"]",
                    headers={"X-API-Key": self._api_key, "Content-Type": "application/json"},
                    timeout=5.0,
                )
                response.raise_for_status()

                if response.status_code == 207:
                    failed = response.json().get("failed", [])
                    retryable_ids = {f["id"] for f in failed if (f.get("status") or 500) >= 500}
                    permanent = [f for f in failed if f["id"] not in retryable_ids]
                    if permanent:
                        logger.error(
                            "Audit batch to {} had {} event(s) permanently "
                            "rejected, dropping without retry: {}",
                            self._url,
                            len(permanent),
                            permanent,
                        )

                    pending = [encoded for encoded in pending if encoded.id in retryable_ids]
                    if not pending:
                        return
                    if attempt < self._max_retries - 1:
                        logger.warning(
                            "Audit batch to {} partially failed: {} event(s) "
                            "not indexed, retrying: {}",
                            self._url,
                            len(pending),
                            [encoded.id for encoded in pending],
                        )
                        await asyncio.sleep(_retry_backoff_seconds(attempt))
                        continue
                    else:
                        event_ids = [encoded.id for encoded in pending]
                        logger.warning(
                            "Audit batch to {} still had {} event(s) failing "
                            "after {} attempt(s), dropping: {}",
                            self._url,
                            len(pending),
                            self._max_retries,
                            event_ids,
                        )
                        return

                logger.info(
                    "Audit batch sent to {}: {} event(s), status={}",
                    self._url,
                    len(pending),
                    response.status_code,
                )
                return
            except httpx.HTTPStatusError as e:
                if e.response.status_code < 500:
                    logger.error(
                        "Audit batch to {} rejected with status {}, dropping {} "
                        "event(s) without retry: {}. Response: {}",
                        self._url,
                        e.response.status_code,
                        len(pending),
                        [encoded.id for encoded in pending],
                        e.response.text,
                    )
                    return
                last_error = e
            except httpx.TransportError as e:
                last_error = e
            except Exception as e:
                logger.error(
                    "Audit batch to {} failed with a non-retryable error, "
                    "dropping {} event(s): {}. Error: {!r}",
                    self._url,
                    len(pending),
                    [encoded.id for encoded in pending],
                    e,
                )
                return

            if attempt < self._max_retries - 1:
                await asyncio.sleep(_retry_backoff_seconds(attempt))
            else:
                logger.warning(
                    "Audit batch send to {} failed after {} attempt(s), "
                    "dropping {} event(s): {}. Error: {}",
                    self._url,
                    self._max_retries,
                    len(pending),
                    [encoded.id for encoded in pending],
                    last_error,
                )

    async def shutdown(self) -> None:
        """Best-effort bounded drain-and-flush on graceful process exit."""
        if not self._enabled:
            return

        if self._flush_task:
            self._flush_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._flush_task

        remaining: list[T] = []
        while not self._queue.empty():
            remaining.append(self._queue.get_nowait())

        if remaining:
            try:
                await asyncio.wait_for(self._send_batch(remaining), timeout=5.0)
            except Exception as e:
                logger.warning(
                    "Failed to flush {} audit event(s) on shutdown: {}",
                    len(remaining),
                    e,
                )

        if self._http_client:
            await self._http_client.aclose()


@dataclass(frozen=True)
class _EncodedEvent:
    id: str
    body: bytes


def _encode_event(event: AuditEventLike) -> _EncodedEvent:
    document = without_lone_surrogates(event).model_dump(mode="json")
    body = json.dumps(document, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode(
        "utf-8"
    )
    return _EncodedEvent(id=document["id"], body=body)


def _retry_backoff_seconds(attempt: int) -> float:
    return _RETRY_BACKOFFS_SECONDS[min(attempt, len(_RETRY_BACKOFFS_SECONDS) - 1)]
