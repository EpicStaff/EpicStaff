import gc
import socket

import redis
from django.conf import settings
from django.core.management import get_commands, load_command_class
from django.core.management.base import BaseCommand
from django.db import connections
from src.shared.redis_streams import (
    DASHBOARD_BUILD_CONSUMER_GROUP,
    DASHBOARD_BUILD_STREAM,
    PLUGIN_MARKET_SYNC_CONSUMER_GROUP,
    PLUGIN_MARKET_SYNC_STREAM,
    RECYCLE_BIN_PURGE_CONSUMER_GROUP,
    RECYCLE_BIN_PURGE_STREAM,
    TRANSFER_JOB_CONSUMER_GROUP,
    TRANSFER_JOB_LIGHT_CONSUMER_GROUP,
    TRANSFER_JOB_LIGHT_STREAM,
    TRANSFER_JOB_STREAM,
)
from tables.services.background_job_launcher import (
    BackgroundJobLauncher,
    move_pending_entries,
)

BACKGROUND_COMMANDS = (
    ("listen_redis",),
    ("cache_redis",),
    ("send_session_callbacks",),
    # The heavy lane runs large exports, every import and the job sweep; the light lane the
    # small exports, so they never wait behind a large one.
    ("run_transfer_jobs", "--lane", "heavy"),
    ("run_transfer_jobs", "--lane", "light"),
    ("run_recycle_bin_purge",),
    ("run_approval_sweep",),
    ("run_dashboard_builds",),
    ("run_plugin_market_sync",),
    # A child like the others, not a thread of the launcher: a process that forks must stay
    # single-threaded. It answers for the whole container: /health while this child lives
    # (the launcher starts a failed one again), /metrics with the container's CPU and memory.
    ("serve_monitoring",),
)

# The hostname of the django_app container, the consumer name the background commands read
# their streams under before they moved out of it.
PREVIOUS_CONSUMER_NAME = "django_app"

# The streams and consumer groups the stream request consumers among the background commands
# read. The graph message consumer of cache_redis takes over abandoned entries itself.
REQUEST_STREAMS = (
    (TRANSFER_JOB_STREAM, TRANSFER_JOB_CONSUMER_GROUP),
    (TRANSFER_JOB_LIGHT_STREAM, TRANSFER_JOB_LIGHT_CONSUMER_GROUP),
    (RECYCLE_BIN_PURGE_STREAM, RECYCLE_BIN_PURGE_CONSUMER_GROUP),
    (DASHBOARD_BUILD_STREAM, DASHBOARD_BUILD_CONSUMER_GROUP),
    (PLUGIN_MARKET_SYNC_STREAM, PLUGIN_MARKET_SYNC_CONSUMER_GROUP),
)


class Command(BaseCommand):
    help = (
        "Run the background commands as forked children of this process, which loads Django "
        "once for all of them, and start a failed one again"
    )

    def handle(self, *args, **kwargs):
        # Imported before the fork, so the children share these modules instead of each
        # importing its own copy.
        command_apps = get_commands()
        for command in BACKGROUND_COMMANDS:
            load_command_class(command_apps[command[0]], command[0])

        with redis.Redis(
            host=settings.REDIS_HOST,
            port=settings.REDIS_PORT,
            username=settings.REDIS_USER,
            password=settings.REDIS_PASSWORD,
            decode_responses=True,
        ) as redis_client:
            move_pending_entries(
                redis_client,
                REQUEST_STREAMS,
                from_consumer=PREVIOUS_CONSUMER_NAME,
                to_consumer=socket.gethostname(),
            )

        # Each child opens its own connections: a socket shared across a fork mixes up the
        # processes' queries, and the pool's threads do not exist in a child.
        connections.close_all()
        for connection in connections.all():
            connection.close_pool()
        # Out of the collector's reach: a collection in a child would otherwise write to
        # every object loaded so far and copy the pages it shares with this process.
        gc.freeze()

        BackgroundJobLauncher(BACKGROUND_COMMANDS).supervise()
