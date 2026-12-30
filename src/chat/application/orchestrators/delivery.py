import asyncio
from collections.abc import Callable, Coroutine
from datetime import datetime, timedelta

from common.logging import error_summary
from common.utils import utcnow
from domain.errors import ClaimTimedOutError, UndecryptableError
from domain.models import Binding, Delivery
from loguru import logger

from application.ports import (
    AbstractCipher,
    AbstractDeliverySender,
    AbstractPushTransport,
    AbstractTelegramApi,
    AbstractUnitOfWork,
    PushOutcome,
)
from application.push_transports import SignedHttpTransport, TelegramTransport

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
# One push's time limit, fractional allowed: a slower push fails and is retried. The transports
# enforce it (the sender through `bootstrap.lifespans`, Telegram's over all of a push's parts);
# the lease of a claimed row outlasts it.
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
# The desk's `delivery_last_error` when a push was dropped unsent past its max age.
EXPIRED_ERROR = "expired"


def backoff(attempts: int) -> timedelta:
    """The wait after a row's `attempts`-th failed push, or a desk's `attempts`-th failed window
    (`back_off_desk`): 1 s, doubling, at most 600 s."""
    return timedelta(
        seconds=min(FIRST_BACKOFF_SECONDS * 2 ** min(attempts - 1, 10), MAX_BACKOFF_SECONDS)
    )


def _backoff_at_least(retry_after: int | None) -> Callable[[int], timedelta]:
    """`backoff`, never shorter than the `retry_after` seconds a destination asked for."""
    if retry_after is None:
        return backoff
    return lambda attempts: max(backoff(attempts), timedelta(seconds=retry_after))


class Deliverer:
    """Sends the outbox rows (`Emitter`) to the desks, in order per conversation: signed to a
    desk's own bot, or to its Telegram chats (`push_transports`), whichever the desk has.

    Every worker runs its own pool of at most POOL_SIZE pushes; the lease keeps two from sending
    one row at once. Tenants share the pushes by load, counted in the database over every
    worker (`claim_due`): at most DESK_SHARE in flight per desk and ORG_SHARE per org, and a
    free slot goes to the org, then the desk, with the fewest in flight, so a tenant's slow bot
    and deep backlog never keep another tenant's push waiting for more than the next free slot.
    A push the bot fails in a retried way holds every
    push of its desk for a backoff that doubles per failed window (`back_off_desk`, in the
    database, so every worker honours it), so a bot that never answers costs one push per
    window, not one per conversation. Delivery is at least once: a worker that dies after the
    bot answered sends the row again after the lease, and the bot dedupes by the push's id; a
    Telegram chat, which cannot, may then see a part twice.
    """

    def __init__(
        self,
        uow_factory: Callable[[], AbstractUnitOfWork],
        *,
        sender: AbstractDeliverySender,
        cipher: AbstractCipher,
        telegram: AbstractTelegramApi,
    ):
        """Set up one worker's deliverer, its pool all free.

        Args:
            sender: Must time a push out after `PUSH_TIMEOUT_SECONDS`: a claimed row's lease is
                that plus `LEASE_MARGIN`, so a slower sender lets another worker send it again.
            telegram: The Bot API that Telegram desks' pushes go through.
        """
        self._uow = uow_factory
        self._signed_http = SignedHttpTransport(sender, cipher)
        self._telegram = TelegramTransport(telegram, cipher, timeout_seconds=PUSH_TIMEOUT_SECONDS)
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
        """Push one claimed row through its desk's transport and settle it.

        The row is deleted when the transport is done with it (sent, or refused for good), when
        it is older than the max age (dropped unsent; the desk's status says `expired`), or when
        its desk no longer pushes its type; else rescheduled after its backoff (never sooner
        than a `retry_after` the destination asked for), and the desk held (`back_off_desk`).
        The desk's status follows each push's outcome, written only when it changes, and only
        while the desk still pushes the row's type the way it was pushed (`_still_pushing`).
        """
        if desk is None or not desk.pushes_type(delivery.type):
            # The desk's key, URL or Telegram bot went after the row was written: nothing may be
            # sent for it.
            await self._finish(delivery, PushOutcome(done=True, error=None))
            return
        if delivery.created_at < now - self._max_age:
            logger.warning(
                "Push {} ({}) of conversation {} is older than {}; dropped unsent",
                delivery.id,
                delivery.type,
                delivery.conversation_id,
                self._max_age,
            )
            await self._finish(delivery, PushOutcome(done=True, error=None))
            # The owner must see that a push was lost, though no push failed just now.
            await self._record_status(delivery, desk, EXPIRED_ERROR)
            return
        try:
            outcome = await self._transport(desk).push(delivery, desk)
        except UndecryptableError:
            logger.error(
                "Desk {} has a bot secret CHAT_ENCRYPTION_KEY does not decrypt; push {} waits",
                desk.id,
                delivery.id,
            )
            await self._finish(
                delivery, PushOutcome(done=False, error=None, parts_sent=delivery.parts_sent)
            )
            return
        await self._finish(delivery, outcome)
        if outcome.done and outcome.error:
            logger.warning(
                "Push {} to desk {} was refused with {}; dropped",
                delivery.id,
                desk.id,
                outcome.error,
            )
        await self._record_push(delivery, desk, outcome)

    def _transport(self, desk: Binding) -> AbstractPushTransport:
        return self._telegram if desk.telegram_connected else self._signed_http

    async def _finish(self, delivery: Delivery, outcome: PushOutcome) -> None:
        """Delete the row, or reschedule it a backoff after now: after the push, which may have
        taken up to the push's time limit since the claim."""
        async with self._uow() as uow:
            if outcome.done:
                await uow.deliveries.delete(delivery.seq)
            else:
                wait = _backoff_at_least(outcome.retry_after)(delivery.attempts)
                await uow.deliveries.reschedule(
                    delivery.seq, utcnow() + wait, parts_sent=outcome.parts_sent
                )
            await uow.commit()

    async def _record_status(self, delivery: Delivery, desk: Binding, error: str | None) -> None:
        """Set the desk's status, in a transaction of its own, while it still pushes as `desk`.

        Always asked, never skipped on a snapshot: another worker's push may have changed the
        status since the claim read the desk. The repository's conditional update writes
        nothing when the status already says this.
        """
        async with self._uow() as uow:
            if not await self._still_pushing(uow, delivery, desk):
                return
            await uow.bindings.record_delivery_outcome(desk.id, error, utcnow())
            await uow.commit()

    async def _record_push(self, delivery: Delivery, desk: Binding, outcome: PushOutcome) -> None:
        """Set the desk's status and its hold from one answered or failed push, in one transaction.

        A push answered for good (`outcome.done`) lifts the hold; one that is retried holds the
        desk, for at least the `retry_after` the destination asked for. Nothing is written when
        the desk no longer pushes as it did when the row was claimed (`_still_pushing`). Every
        step locks the desk row before the hold's row, so this never waits in a circle with a
        desk's delete, which locks the desk and then its hold.
        """
        async with self._uow() as uow:
            if not await self._still_pushing(uow, delivery, desk):
                return
            now = utcnow()
            await uow.bindings.record_delivery_outcome(desk.id, outcome.error, now)
            if outcome.done:
                await uow.deliveries.clear_desk_backoff(desk.id)
            else:
                await uow.deliveries.back_off_desk(
                    desk.id, now, _backoff_at_least(outcome.retry_after)
                )
            await uow.commit()

    @staticmethod
    async def _still_pushing(
        uow: AbstractUnitOfWork, delivery: Delivery, sent_through: Binding
    ) -> bool:
        """Whether the desk still pushes the row's type as `sent_through`, the claim's read of
        it, did (`Binding.still_pushes`), holding the desk row (FOR KEY SHARE) until the
        caller's transaction ends.

        A push claimed before a disconnect, a bot key's removal or a new Telegram connection and
        answered after it is about a setup that is gone: its outcome would show the owner an
        old failure and hold the new setup's pushes. The lock makes such a change, which takes
        the desk row FOR UPDATE and clears the status and the hold, wait for this transaction
        or be seen by it.
        """
        current = await uow.bindings.get(sent_through.id, for_key_share=True)
        return current is not None and current.still_pushes(delivery.type, sent_through)
