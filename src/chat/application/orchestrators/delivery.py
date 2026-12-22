import asyncio
import hashlib
import hmac
import json
import time
from collections.abc import Callable, Coroutine
from datetime import datetime, timedelta
from uuid import UUID

from common.logging import error_summary
from common.utils import utcnow
from domain.errors import ClaimTimedOutError, UndecryptableError
from domain.models import Binding, Delivery
from loguru import logger

from application.ports import (
    AbstractCipher,
    AbstractDeliverySender,
    AbstractUnitOfWork,
    PushResponse,
)

# The pushes one worker has in flight at once, across every desk.
POOL_SIZE = 50
# The pushes of one desk in flight at once, on all workers together: a desk whose bot never
# answers holds at most this many slots until its first failure holds the desk
# (`back_off_desk`), however many conversations it has.
DESK_SHARE = 5
# The pushes of one org in flight at once, on all workers together, over all its desks. Two
# desks' full shares: an org with one busy desk is never held below the desk's share, and one
# tenant, however many desks it makes, takes at most a fifth of a single worker's pool. A bot
# that answers within a second still gets 10 pushes a second for the org, far above what a
# chat's people write; a slower one slows only its own org.
ORG_SHARE = 10
# One push's time limit, fractional allowed: a slower push fails and is retried. The sender
# enforces it (`bootstrap.lifespans` passes it on); the lease of a claimed row outlasts it.
PUSH_TIMEOUT_SECONDS = 10.0
# How long a failing push is retried: an older row is dropped unsent and its desk shows `expired`.
MAX_AGE_SECONDS = 24 * 60 * 60
# How long the loop (`run_forever`) waits before it claims again when nothing is due and no push
# ends sooner.
IDLE_SECONDS = 1.0
# How long a claimed row stays the claiming worker's beyond the push's own time limit: a worker
# that dies mid-push leaves its rows to the first claim after the lease.
LEASE_MARGIN = timedelta(seconds=30)
FIRST_BACKOFF_SECONDS = 1
MAX_BACKOFF_SECONDS = 600
DELIVERY_ID_HEADER = "X-Chat-Delivery-Id"
SIGNATURE_HEADER = "X-Chat-Signature"
# A bot may be slow or briefly gone: these answers are tried again; any other 4xx is final.
RETRIED_CLIENT_ERRORS = frozenset({408, 429})
# The desk's `delivery_last_error` when a push was dropped unsent past its max age.
EXPIRED_ERROR = "expired"


def signature(bot_key: str, timestamp: int, body: bytes) -> str:
    """The `X-Chat-Signature` value: `t=<timestamp>,v1=<hex HMAC-SHA256 of "<t>." + body>`.

    Keyed with the desk's bot key; the bot recomputes it over the raw body it received.
    """
    digest = hmac.new(bot_key.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return f"t={timestamp},v1={digest.hexdigest()}"


def backoff(attempts: int) -> timedelta:
    """The wait after a row's `attempts`-th failed push, or a desk's `attempts`-th failed window
    (`back_off_desk`): 1 s, doubling, at most 600 s."""
    return timedelta(
        seconds=min(FIRST_BACKOFF_SECONDS * 2 ** min(attempts - 1, 10), MAX_BACKOFF_SECONDS)
    )


def _settle(response: PushResponse) -> tuple[bool, str | None]:
    """Whether the row is done (sent, or refused for good), and the error the desk shows."""
    status = response.status_code
    if status is None:
        return False, response.failure.value
    if 200 <= status < 300:
        return True, None
    return 400 <= status < 500 and status not in RETRIED_CLIENT_ERRORS, f"HTTP {status}"


class Deliverer:
    """Sends the outbox rows (`Emitter`) to the desks' bots, signed, in order per conversation.

    Every worker runs its own pool of at most POOL_SIZE pushes; the lease keeps two from sending
    one row at once. Tenants share the pushes by load, counted in the database over every
    worker (`claim_due`): at most DESK_SHARE in flight per desk and ORG_SHARE per org, and a
    free slot goes to the org, then the desk, with the fewest in flight, so a tenant's slow bot
    and deep backlog never keep another tenant's push waiting for more than the next free slot.
    A push the bot fails in a retried way holds every
    push of its desk for a backoff that doubles per failed window (`back_off_desk`, in the
    database, so every worker honours it), so a bot that never answers costs one push per
    window, not one per conversation. Delivery is at least once: a worker that dies after the
    bot answered sends the row again after the lease, and the bot dedupes by the push's id.
    """

    def __init__(
        self,
        uow_factory: Callable[[], AbstractUnitOfWork],
        *,
        sender: AbstractDeliverySender,
        cipher: AbstractCipher,
    ):
        """Set up one worker's deliverer, its pool all free.

        Args:
            sender: Must time a push out after `PUSH_TIMEOUT_SECONDS`: a claimed row's lease is
                that plus `LEASE_MARGIN`, so a slower sender lets another worker send it again.
        """
        self._uow = uow_factory
        self._sender = sender
        self._cipher = cipher
        self._lease = timedelta(seconds=PUSH_TIMEOUT_SECONDS) + LEASE_MARGIN
        self._max_age = timedelta(seconds=MAX_AGE_SECONDS)
        # This worker's pushes in flight: what POOL_SIZE counts against. The shares are counted
        # in the database, over every worker.
        self._in_flight = 0

    async def run_once(self, now: datetime) -> int:
        """One round: claim the rows due (`claim_due`), push them all at once, settle each.

        Waits for every push it claimed; the loop (`run_forever`) does not wait for a round.

        Returns:
            How many rows the round claimed.
        """
        claimed = await self._claim(lambda: now, POOL_SIZE - self._in_flight)
        await asyncio.gather(
            *(self._start(asyncio.create_task, delivery, desk, now) for delivery, desk in claimed)
        )
        return len(claimed)

    async def run_forever(self, idle_seconds: float = IDLE_SECONDS) -> None:
        """Push without rounds: claim as many rows as the pool has free slots, again as slots free.

        A slow push holds only its own slot, never the next claim. With the pool full, the next
        claim waits for the first push to end; otherwise for that or `idle_seconds`, whichever
        comes first (a push's end makes its conversation's next row due). A failed or timed-out
        claim is logged and tried again after `idle_seconds`. Cancelling it cancels the pushes
        in flight; their rows keep their lease and are sent again after it.
        """
        pushes: set[asyncio.Task] = set()
        async with asyncio.TaskGroup() as group:
            while True:
                free = POOL_SIZE - len(pushes)
                try:
                    claimed = await self._claim(utcnow, free) if free else []
                except Exception as error:  # the loop outlives any single failure
                    # Never the error's text: a failed write's error can quote what it wrote.
                    logger.error("Delivery claim failed: {}", error_summary(error))
                    claimed = []
                now = utcnow()
                for delivery, desk in claimed:
                    push = self._start(group.create_task, delivery, desk, now)
                    pushes.add(push)
                    push.add_done_callback(pushes.discard)
                if not pushes:
                    await asyncio.sleep(idle_seconds)
                    continue
                timeout = None if len(pushes) >= POOL_SIZE else idle_seconds
                await asyncio.wait(pushes, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)

    async def _claim(
        self, clock: Callable[[], datetime], limit: int
    ) -> list[tuple[Delivery, Binding | None]]:
        """Lease up to `limit` due rows with their desks, committed before any push starts.

        No transaction or row lock is held while a bot answers. The claimed rows count against
        this worker's pool from here until their push task ends (`_start`), and against their
        desk's and org's shares until each is deleted or rescheduled (`_finish`) or its lease
        runs out. A claim that times out (`ClaimTimedOutError`) claims nothing: its transaction
        is rolled back, so every row stays due for the next round.

        Args:
            clock: Read by the claim once its turn comes; the lease runs from then.
        """
        if limit <= 0:
            return []
        async with self._uow() as uow:
            try:
                claimed = await uow.deliveries.claim_due(
                    clock, self._lease, limit, per_desk=DESK_SHARE, per_org=ORG_SHARE
                )
            except ClaimTimedOutError:
                # Not an error of this worker: the claims queue on one lock, and the database
                # took too long to serve this one. Logged per round, so a lasting slowdown shows.
                logger.warning(
                    "Delivery claim ran out of its time limit; nothing claimed, tried again later"
                )
                return []
            if not claimed:
                return []
            desk_ids = {delivery.binding_id for delivery in claimed}
            desks = {desk.id: desk for desk in await uow.bindings.get_many(desk_ids)}
            await uow.commit()
        self._in_flight += len(claimed)
        return [(delivery, desks.get(delivery.binding_id)) for delivery in claimed]

    def _start(
        self,
        spawn: Callable[[Coroutine], asyncio.Task],
        delivery: Delivery,
        desk: Binding | None,
        now: datetime,
    ) -> asyncio.Task:
        """Run the push as a task of `spawn`, releasing its in-flight slot however it ends.

        Released from the task's done callback, which also runs for a task cancelled before it
        started, where a `finally` in the coroutine would never run.
        """
        task = spawn(self._push(delivery, desk, now))
        task.add_done_callback(self._release)
        return task

    def _release(self, _task: asyncio.Task) -> None:
        self._in_flight -= 1

    async def _push(self, delivery: Delivery, desk: Binding | None, now: datetime) -> None:
        try:
            await self._deliver(delivery, desk, now)
        except Exception as error:  # one push's failure must not end the others
            # The row keeps its lease, counting as its desk's push in flight until it runs out,
            # and is tried again after it.
            logger.error("Push {} failed: {}", delivery.id, error_summary(error))

    async def _deliver(self, delivery: Delivery, desk: Binding | None, now: datetime) -> None:
        """Push one claimed row and settle it.

        The row is deleted when sent, refused with a 4xx other than 408 and 429, older than
        the max age (dropped unsent; the desk's status says `expired`), or its desk no
        longer pushes; else rescheduled after its backoff, and the desk held (`back_off_desk`).
        The desk's status follows each push's outcome, written only when it changes.
        """
        if desk is None or not desk.pushes_enabled:
            # The desk's key or URL went after the row was written: nothing may be sent for it.
            await self._finish(delivery, done=True)
            return
        if delivery.created_at < now - self._max_age:
            logger.warning(
                "Push {} ({}) of conversation {} is older than {}; dropped unsent",
                delivery.id,
                delivery.type,
                delivery.conversation_id,
                self._max_age,
            )
            await self._finish(delivery, done=True)
            # The owner must see that a push was lost, though no push failed just now.
            await self._record_status(desk.id, EXPIRED_ERROR)
            return
        try:
            bot_key = self._cipher.decrypt(desk.bot_key_encrypted)
        except UndecryptableError:
            logger.error(
                "Desk {} has a bot key CHAT_ENCRYPTION_KEY does not decrypt; push {} waits",
                desk.id,
                delivery.id,
            )
            await self._finish(delivery, done=False)
            return
        body = json.dumps(delivery.payload, separators=(",", ":"), ensure_ascii=False).encode()
        headers = {
            "Content-Type": "application/json",
            DELIVERY_ID_HEADER: str(delivery.id),
            # The time of this attempt: a retry is signed anew.
            SIGNATURE_HEADER: signature(bot_key, int(time.time()), body),
        }
        done, error = _settle(await self._sender.send(desk.delivery_url, body, headers))
        await self._finish(delivery, done=done)
        if done and error:
            logger.warning(
                "Push {} to desk {} was refused with {}; dropped", delivery.id, desk.id, error
            )
        await self._record_push(desk.id, done=done, error=error)

    async def _finish(self, delivery: Delivery, *, done: bool) -> None:
        """Delete the row, or reschedule it a backoff after now: after the push, which may have
        taken up to the push's time limit since the claim."""
        async with self._uow() as uow:
            if done:
                await uow.deliveries.delete(delivery.seq)
            else:
                await uow.deliveries.reschedule(delivery.seq, utcnow() + backoff(delivery.attempts))
            await uow.commit()

    async def _record_status(self, desk_id: UUID, error: str | None) -> None:
        """Set the desk's status, in a transaction of its own.

        Always asked, never skipped on a snapshot: another worker's push may have changed the
        status since the claim read the desk. The repository's conditional update writes
        nothing when the status already says this.
        """
        async with self._uow() as uow:
            await uow.bindings.record_delivery_outcome(desk_id, error, utcnow())
            await uow.commit()

    async def _record_push(self, desk_id: UUID, *, done: bool, error: str | None) -> None:
        """Set the desk's status and its hold from one answered or failed push, in one transaction.

        A push the bot answered for good (2xx, or a 4xx other than 408 and 429) lifts the hold;
        one that is retried holds the desk. No step locks the desk row after the hold's row, so
        this never waits in a circle with a desk's delete, which locks the desk and then its hold.
        """
        async with self._uow() as uow:
            now = utcnow()
            await uow.bindings.record_delivery_outcome(desk_id, error, now)
            if done:
                await uow.deliveries.clear_desk_backoff(desk_id)
            else:
                await uow.deliveries.back_off_desk(desk_id, now, backoff)
            await uow.commit()
