import asyncio
import contextlib
from collections import defaultdict
from collections.abc import Callable
from typing import Literal

import redis.asyncio as redis_asyncio
from application.orchestrators.bot_gate import BotGate
from application.orchestrators.delivery import PUSH_TIMEOUT_SECONDS, Deliverer
from application.orchestrators.identity import OperatorIdentity
from application.orchestrators.lifecycle import LifecycleTimers
from application.orchestrators.reconcile import Reconciler
from application.orchestrators.telegram_inbound import TelegramGate
from common.logging import error_summary
from common.utils import utcnow
from foundation.cryptographer import FernetRotatedCryptographer
from foundation.utils.monitoring.server import start_monitoring_server
from infrastructure.crypto.cipher import FernetCipher
from infrastructure.database.config import make_engine, make_session_factory
from infrastructure.database.unit_of_work import SQLAlchemyUnitOfWork
from infrastructure.delivery.sender import HttpDeliverySender
from infrastructure.django.client import DjangoClient
from infrastructure.network.host_resolver import AsyncioHostResolver
from infrastructure.redis.counters import RedisRateLimiter
from infrastructure.redis.fanout import RedisFanout
from infrastructure.redis.tickets import RedisTickets
from infrastructure.telegram.client import HttpTelegramApi
from litestar import Litestar
from loguru import logger

from bootstrap.di import conversations as build_conversations

__all__ = ["get_lifespans", "on_shutdown", "on_startup"]

_lifespans: dict[Literal["on_startup", "on_shutdown"], list[Callable]] = defaultdict(list)


def get_lifespans(type: Literal["on_startup", "on_shutdown"], /) -> list[Callable]:
    return _lifespans[type]


def on_startup(fn: Callable):
    _lifespans["on_startup"].append(fn)
    return fn


def on_shutdown(fn: Callable):
    _lifespans["on_shutdown"].append(fn)
    return fn


@on_startup
async def init_database(app: Litestar) -> None:
    app.state.engine = make_engine(app.state.settings.database_url)
    app.state.session_factory = make_session_factory(app.state.engine)


@on_startup
async def init_clients(app: Litestar) -> None:
    settings = app.state.settings
    if app.state.get("redis") is None:
        app.state.redis = redis_asyncio.from_url(settings.redis_url)
    app.state.django = DjangoClient(settings, transport=app.state.get("django_transport"))
    app.state.fanout = RedisFanout(app.state.redis)
    app.state.limiter = RedisRateLimiter(app.state.redis)
    app.state.tickets = RedisTickets(app.state.redis, settings.CHAT_TICKET_TTL)
    app.state.identity = OperatorIdentity(app.state.django, settings.CHAT_IDENTITY_CACHE_TTL)
    app.state.cipher = FernetCipher(settings.CHAT_ENCRYPTION_KEY)
    # Opens the secret values Django seals; what the chat stores is under `cipher` instead.
    app.state.transport_cryptographer = FernetRotatedCryptographer(
        settings.SECRETS_TRANSPORT_KEY,
        settings.SECRETS_TRANSPORT_PREVIOUS_KEYS,
        hkdf_info=settings.SECRETS_TRANSPORT_HKDF_INFO.encode(),
    )
    if app.state.get("host_resolver") is None:
        app.state.host_resolver = AsyncioHostResolver()
    # One call's limit is a push's: a push of one part fits its lease.
    app.state.telegram = HttpTelegramApi(
        timeout_seconds=PUSH_TIMEOUT_SECONDS, transport=app.state.get("telegram_transport")
    )
    app.state.bot_gate = BotGate(
        lambda: SQLAlchemyUnitOfWork(app.state.session_factory), cipher=app.state.cipher
    )
    app.state.telegram_gate = TelegramGate(lambda: SQLAlchemyUnitOfWork(app.state.session_factory))


async def _reconcile_forever(app: Litestar) -> None:
    settings = app.state.settings

    def uow_factory():
        return SQLAlchemyUnitOfWork(app.state.session_factory)

    reconciler = Reconciler(
        uow_factory,
        conversations=build_conversations(app.state),
        flows=app.state.django,
        timers=LifecycleTimers(uow_factory, fanout=app.state.fanout),
        stale_after_seconds=settings.CHAT_STALE_RUN_AFTER,
        unconfirmed_start_release_seconds=settings.CHAT_UNCONFIRMED_START_RELEASE,
        run_timeout_seconds=settings.CHAT_RUN_TIMEOUT,
        retention_seconds=settings.CHAT_EVENT_RETENTION,
        visitor_token_idle_seconds=settings.CHAT_VISITOR_TOKEN_IDLE_TTL,
    )
    while True:
        await asyncio.sleep(settings.CHAT_RECONCILE_INTERVAL)
        try:
            await reconciler.run_once(utcnow())
        except Exception as error:  # the loop outlives any single failure
            # Never the error's text: a failed write's error can quote what it wrote.
            logger.error("Reconcile pass failed: {}", error_summary(error))


# Registered after init_database and init_clients: Litestar runs on_startup in list order.
@on_startup
async def start_reconcile(app: Litestar) -> None:
    app.state.reconcile_task = None
    if app.state.settings.CHAT_RECONCILE_INTERVAL > 0:
        app.state.reconcile_task = asyncio.create_task(_reconcile_forever(app))


@on_shutdown
async def stop_reconcile(app: Litestar) -> None:
    task = app.state.get("reconcile_task")
    if task:
        task.cancel()


# After init_database and init_clients. The deliverer exists even with the loop off, so a round
# can be run by hand (tests do).
@on_startup
async def start_delivery(app: Litestar) -> None:
    app.state.delivery_sender = HttpDeliverySender(
        app.state.host_resolver,
        # The deliverer's lease outlasts this limit; another would let two workers send a row.
        timeout_seconds=PUSH_TIMEOUT_SECONDS,
        allow_private=app.state.settings.CHAT_DELIVERY_ALLOW_PRIVATE_URLS,
        transport=app.state.get("delivery_transport"),
    )
    app.state.deliverer = Deliverer(
        lambda: SQLAlchemyUnitOfWork(app.state.session_factory),
        sender=app.state.delivery_sender,
        cipher=app.state.cipher,
        telegram=app.state.telegram,
    )
    app.state.delivery_task = None
    if app.state.run_delivery_loop:
        app.state.delivery_task = asyncio.create_task(app.state.deliverer.run_forever())


@on_shutdown
async def stop_delivery(app: Litestar) -> None:
    task = app.state.get("delivery_task")
    if task:
        # Awaited, so the pushes in flight are cancelled and done before the sender and the
        # database go; their rows keep their lease and are sent again after it.
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    sender = app.state.get("delivery_sender")
    if sender:
        await sender.aclose()


# Every uvicorn worker runs this: each serves /metrics and /health on a port of its own.
@on_startup
async def start_monitoring(app: Litestar) -> None:
    settings = app.state.settings
    app.state.monitoring_task = start_monitoring_server(
        settings.CHAT_MONITORING_PORT, port_count=settings.CHAT_WORKERS
    )


@on_shutdown
async def stop_monitoring(app: Litestar) -> None:
    task = app.state.get("monitoring_task")
    if task:
        task.cancel()
        # Waited for: the port must be free before the next start claims it.
        with contextlib.suppress(asyncio.CancelledError):
            await task


@on_shutdown
async def dispose_database(app: Litestar) -> None:
    await app.state.engine.dispose()


@on_shutdown
async def close_clients(app: Litestar) -> None:
    await app.state.django.aclose()
    await app.state.telegram.aclose()
    await app.state.redis.aclose()
