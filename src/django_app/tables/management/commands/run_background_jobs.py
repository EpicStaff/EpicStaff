import gc
import socket

import redis
from dashboard.services.build_request_consumer import DashboardBuildRequestConsumer
from django.conf import settings
from django.core.management import get_commands, load_command_class
from django.core.management.base import BaseCommand
from django.db import connections
from plugins.market.market_sync_consumer import MarketSyncConsumer
from tables.services.background_job_launcher import (
    BackgroundJobLauncher,
    move_pending_entries,
)
from tables.services.recycle_bin.purge_request_consumer import RecycleBinPurgeRequestConsumer
from tables.services.transfer_jobs.consumer import (
    HeavyTransferJobConsumer,
    LightTransferJobConsumer,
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
    ("run_dashboard_builds",),
    ("run_plugin_market_sync",),
)

# The hostname of the django_app container, the consumer name the background commands read
# their streams under before they moved out of it.
PREVIOUS_CONSUMER_NAME = "django_app"

# The stream request consumers among the background commands. The graph message consumer
# of cache_redis takes over abandoned entries itself.
REQUEST_CONSUMERS = (
    HeavyTransferJobConsumer,
    LightTransferJobConsumer,
    RecycleBinPurgeRequestConsumer,
    DashboardBuildRequestConsumer,
    MarketSyncConsumer,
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
                [(consumer.stream, consumer.group) for consumer in REQUEST_CONSUMERS],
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
