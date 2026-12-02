import asyncio
import time

from fastapi import Request
from loguru import logger
from pydantic import ValidationError
from redis.asyncio.client import PubSub
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import RedisError
from src.shared.models import TRIGGER_CONFIG_CHANNEL, WebhookConfigData

from app.core.settings import settings
from app.services.redis_service import RedisService
from app.services.trigger_registry import TriggerRegistry

INITIAL_RECONNECT_DELAY_SECONDS = 1.0
MAX_RECONNECT_DELAY_SECONDS = 30.0
# How long to wait for Django's answer before asking again. Django's own listener
# resubscribes about a second after a Redis restart, and its handler drops a request it
# fails on (Postgres still starting, say), so an unanswered request is not final.
INITIAL_SYNC_REQUEST_RETRY_SECONDS = 2.0
MAX_SYNC_REQUEST_RETRY_SECONDS = 30.0
# How long one read waits for a message. Bounds how late a subscription whose socket was
# closed is noticed when no message is arriving to fail on. A half-open connection (the
# peer gone without closing the socket, a dropped network path) reads as an idle channel;
# the pings below catch that.
MESSAGE_POLL_SECONDS = 1.0
# After this long without receiving anything on the subscription, the listener pings Redis
# on it, and drops it as dead when nothing arrives within SUBSCRIPTION_PONG_TIMEOUT_SECONDS
# of the ping. So a silent subscription, during which rotations and deletions Django
# publishes are lost, is resynced at most about 40s after it went silent. redis-py's own
# `health_check_interval` does not do this for pub/sub: it sends the PING but never waits
# for the reply.
SUBSCRIPTION_PING_INTERVAL_SECONDS = 30.0
SUBSCRIPTION_PONG_TIMEOUT_SECONDS = 10.0
# The full set is requested again this long after the last one was applied, even while the
# subscription is healthy. Django publishes a change once, after commit, and only logs a
# failed publish, so without this a rotation whose publish failed would leave the old
# secret accepted until the next change or reconnect.
FULL_SYNC_INTERVAL_SECONDS = 300.0
# Longer than a Redis restart takes, so the health check fails only on a real outage.
UNHEALTHY_AFTER_UNSYNCED_SECONDS = 60.0


class TriggerConfigListener:
    """Keep the trigger registry in step with Django's webhook triggers across Redis drops.

    Every message on `TRIGGER_CONFIG_CHANNEL` carries Django's full config set, and
    `apply_config_set` replaces the registry with it. A message this service cannot read,
    such as one in the shape of another version, is skipped and changes nothing.

    Pub/sub keeps no messages, so whatever Django published while this listener was not
    subscribed is lost: after every subscribe, the first one included, the listener asks
    Django to publish the full set again, and keeps asking at a growing interval until a
    config set arrives and is applied. A subscription that goes silent without an error (a
    half-open connection) is dropped after an unanswered ping and resubscribed the same way.
    Once synced, the listener still asks for the full set every FULL_SYNC_INTERVAL_SECONDS,
    which bounds how long a change whose publish Django failed to deliver stays unapplied.
    """

    def __init__(self, redis_service: RedisService, trigger_registry: TriggerRegistry):
        self._redis_service = redis_service
        self._trigger_registry = trigger_registry
        # None once a config set was applied on the current subscription; otherwise when
        # the listener last lost (or has not yet had) a synced subscription.
        self._unsynced_since: float | None = time.monotonic()

    def is_healthy(self) -> bool:
        """Return False once the listener has gone too long without a synced subscription.

        Synced means a config set from Django was applied after the current subscription
        began. Delivering the sync request is not enough, since Django may drop it. A listener
        that stopped for good (cancelled) stays unsynced, so it turns unhealthy as well.
        """
        if self._unsynced_since is None:
            return True
        return time.monotonic() - self._unsynced_since < UNHEALTHY_AFTER_UNSYNCED_SECONDS

    async def run(self) -> None:
        """Subscribe, sync with Django and apply configs until cancelled.

        Any error ends the current subscription: a Redis error is a dropped connection, any
        other exception a bug, logged with its traceback. Either way the listener
        resubscribes after a delay that doubles from INITIAL_RECONNECT_DELAY_SECONDS up to
        MAX_RECONNECT_DELAY_SECONDS and restarts from the initial delay once a subscription
        has synced.
        """
        reconnect_delay = INITIAL_RECONNECT_DELAY_SECONDS
        try:
            while True:
                try:
                    await self._listen_until_disconnected()
                except RedisError as error:
                    reconnect_delay = self._lose_sync(reconnect_delay)
                    logger.warning(
                        "Trigger config listener lost Redis ({}: {}); resubscribing in {}s.",
                        type(error).__name__,
                        error,
                        reconnect_delay,
                    )
                except Exception:
                    reconnect_delay = self._lose_sync(reconnect_delay)
                    logger.exception(
                        "Trigger config listener failed on an unexpected error; "
                        "resubscribing in {}s.",
                        reconnect_delay,
                    )
                await asyncio.sleep(reconnect_delay)
                reconnect_delay = min(reconnect_delay * 2, MAX_RECONNECT_DELAY_SECONDS)
        except asyncio.CancelledError:
            logger.info("Trigger config listener was cancelled.")
            raise
        finally:
            self._lose_sync(reconnect_delay)

    def _lose_sync(self, reconnect_delay: float) -> float:
        """Mark the listener unsynced; return the delay to wait before resubscribing.

        The delay restarts from the initial one when the lost subscription had synced.
        """
        if self._unsynced_since is not None:
            return reconnect_delay
        self._unsynced_since = time.monotonic()
        return INITIAL_RECONNECT_DELAY_SECONDS

    async def _listen_until_disconnected(self) -> None:
        """Run one subscription; returns only by raising, a dropped connection as RedisError.

        A subscription that stops receiving anything, pings included, counts as dropped
        (see SUBSCRIPTION_PING_INTERVAL_SECONDS). Requests Django's full config set once
        subscribed, and again at a growing interval until a set is applied; from then on
        FULL_SYNC_INTERVAL_SECONDS after the last set applied.
        """
        pubsub = self._redis_service.client.pubsub()
        try:
            # Subscribed before the sync request, so Django's answer cannot be missed.
            await pubsub.subscribe(TRIGGER_CONFIG_CHANNEL)
            logger.info(
                "Subscribed to channel '{}' for webhook trigger configs.", TRIGGER_CONFIG_CHANNEL
            )
            loop = asyncio.get_running_loop()
            watchdog = _SubscriptionWatchdog(pubsub)
            retry_seconds = INITIAL_SYNC_REQUEST_RETRY_SECONDS
            receiver_count = await self._request_full_sync()
            synced = False
            next_request_at = loop.time() + retry_seconds
            while True:
                message = await pubsub.get_message(
                    ignore_subscribe_messages=True, timeout=MESSAGE_POLL_SECONDS
                )
                if message is not None:
                    watchdog.received()
                if self._apply_config_set(message):
                    self._mark_synced()
                    synced = True
                    next_request_at = loop.time() + FULL_SYNC_INTERVAL_SECONDS
                await watchdog.check()
                if loop.time() < next_request_at:
                    continue
                if synced:
                    logger.info(
                        "Requesting Django's full config set, as every {}s.",
                        FULL_SYNC_INTERVAL_SECONDS,
                    )
                    next_request_at = loop.time() + FULL_SYNC_INTERVAL_SECONDS
                else:
                    logger.warning(
                        "No webhook config set from Django applied {}s after the sync "
                        "request (it reached {} subscribers); requesting again.",
                        retry_seconds,
                        receiver_count,
                    )
                    retry_seconds = min(retry_seconds * 2, MAX_SYNC_REQUEST_RETRY_SECONDS)
                    next_request_at = loop.time() + retry_seconds
                receiver_count = await self._request_full_sync()
        finally:
            await pubsub.aclose()

    def _mark_synced(self) -> None:
        if self._unsynced_since is not None:
            self._unsynced_since = None
            logger.info("Webhook configs synced with Django.")

    async def _request_full_sync(self) -> int:
        return await self._redis_service.client.publish(settings.REQUEST_WEBHOOK_UPDATE_CHANNEL, "")

    def _apply_config_set(self, message: dict | None) -> bool:
        """Apply the config set `message` carries, if it is one; return whether it was."""
        if message is None or message["type"] != "message":
            return False
        logger.debug("Received webhook config message")
        try:
            config_set = WebhookConfigData.model_validate_json(message["data"])
        except ValidationError as error:
            # One unreadable message must not end the subscription; the next full set
            # replaces whatever it would have carried. The input stays out of the log: it
            # holds the triggers' sealed secrets.
            logger.error(
                "Skipping a webhook config message this service cannot read (malformed, or "
                "from a Django of another version): {}",
                error.errors(include_url=False, include_input=False),
            )
            return False
        self._trigger_registry.apply_config_set(config_set)
        return True


class _SubscriptionWatchdog:
    """Turn a subscription that has gone silent into a ConnectionError.

    On a half-open connection every read just times out, exactly as on a channel nobody
    publishes to, so only a reply that fails to arrive tells the two apart.
    """

    def __init__(self, pubsub: PubSub):
        self._pubsub = pubsub
        self._loop = asyncio.get_running_loop()
        self._last_received_at = self._loop.time()
        self._ping_sent_at: float | None = None

    def received(self) -> None:
        """Note that the subscription delivered something: a message, a pong, anything."""
        self._last_received_at = self._loop.time()
        self._ping_sent_at = None

    async def check(self) -> None:
        """Ping a subscription silent for too long; raise once a ping went unanswered.

        Raises:
            redis.exceptions.ConnectionError: Nothing arrived within
                SUBSCRIPTION_PONG_TIMEOUT_SECONDS of a ping.
        """
        now = self._loop.time()
        if self._ping_sent_at is not None:
            if now - self._ping_sent_at >= SUBSCRIPTION_PONG_TIMEOUT_SECONDS:
                raise RedisConnectionError(
                    f"No reply on the subscription within {SUBSCRIPTION_PONG_TIMEOUT_SECONDS}s "
                    "of a ping; treating the connection as dead."
                )
            return
        if now - self._last_received_at >= SUBSCRIPTION_PING_INTERVAL_SECONDS:
            # The deadline runs from the ping, not from the last message: the reply queues
            # behind whatever arrived in the meantime.
            await self._pubsub.ping()
            self._ping_sent_at = now


def get_trigger_config_listener(request: Request) -> TriggerConfigListener:
    """Return the listener the app started on startup."""
    return request.app.state.trigger_config_listener
