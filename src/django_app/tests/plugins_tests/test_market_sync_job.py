"""The background market sync: the tick queues what is due, each source syncs as its own job, one
sync per source at a time, a failure of one never stops another, and lost syncs recover.

Driven through the real consumer, schedule and job over a `fakeredis` stream; only the check's
child process is replaced (test_market_isolated_check runs it for real).
"""

from datetime import timedelta

import pytest
import redis
from django.core.management import call_command
from django.utils import timezone
from epicstaff_plugin.signing import generate_secret_key
from plugins.exceptions import MarketError
from plugins.market.market_sync_consumer import MarketSyncConsumer
from plugins.market.market_sync_job import MarketSyncJob
from plugins.market.market_sync_schedule import STOPPED_SYNC_MESSAGE, MarketSyncSchedule
from plugins.market.market_sync_service import MarketSyncService
from plugins.models import MarketFailureCode, MarketListing, MarketSource, MarketSourceKey

from tests.plugins_tests.market_check_fakes import PassingMarketCheck
from tests.plugins_tests.market_helpers import (  # noqa: F401
    MARKET_URL,
    MarketFolder,
    MarketServer,
    market,
    market_key,
    run_sync,
    serve_markets,
    sync_entries,
    sync_stream,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled")]

SOURCES_URL = "/api/admin/plugin-market-sources/"
OTHER_URL = "https://other.example/market/"
STREAM = "plugin_market.sync_requests"
GROUP = "django-plugin-market-sync"


@pytest.fixture(autouse=True)
def connections_kept(monkeypatch):
    """Keep the consumer from closing the test's connection between entries, as Django's test
    client keeps request_finished from doing: the test runs in one transaction, which a closed
    connection would end."""
    monkeypatch.setattr("plugins.market.market_sync_consumer.close_old_connections", lambda: None)


class RefusingForKey:
    """A check that fails for the source pinning `key` (with `error`) and passes the others."""

    def __init__(self, key, error: Exception):
        self._key = key
        self._error = error

    def check(self, files, pinned_keys) -> None:
        if self._key in pinned_keys:
            raise self._error


@pytest.fixture
def two_markets(superadmin_client, market, market_key, tmp_path_factory, monkeypatch):
    """Two markets, each with a plugin, added as sources and synced once; their ids and keys."""
    other_key = generate_secret_key()
    other = MarketFolder(tmp_path_factory.mktemp("other-market") / "market", other_key, name="Other market")
    serve_markets(monkeypatch, MarketServer(market), MarketServer(other, base_url=OTHER_URL))
    market.publish("weather", "0.1.0")
    other.publish("radar", "1.0.0")
    first = _add(superadmin_client, MARKET_URL, market_key)
    second = _add(superadmin_client, OTHER_URL, other_key)
    run_sync(first)
    run_sync(second)
    return (first, market_key.public_key), (second, other_key.public_key)


def _add(client, url, key):
    response = client.post(SOURCES_URL, {"url": url, "public_key": key.public_key.to_text()}, format="json")
    assert response.status_code == 201, response.json()
    return response.json()["id"]


def _consumer(sync_stream, check=None, job=None):
    consumer = MarketSyncConsumer(
        sync_stream,
        "host-a",
        job=job or MarketSyncJob(service=MarketSyncService(check=check or PassingMarketCheck())),
        schedule=MarketSyncSchedule(),
    )
    consumer.start()
    return consumer


def _serve_everything(consumer, capture):
    """Serve entries until none is left, committing after each so the entries it queues arrive."""
    served = 0
    while True:
        with capture(execute=True):
            count = consumer.process_new(block_milliseconds=None)
        if not count:
            return served
        served += count


def _tick(sync_stream):
    sync_stream.xadd(STREAM, {"tick_requested_at": timezone.now().isoformat()})


def _source(source_id) -> MarketSource:
    return MarketSource.objects.get(pk=source_id)


def _make_due(*source_ids):
    MarketSource.objects.filter(pk__in=source_ids).update(next_sync_at=timezone.now() - timedelta(seconds=1))


def _pending(sync_stream) -> int:
    return sync_stream.xpending(STREAM, GROUP)["pending"]


# ---- one source's failure never stops another ----


def test_a_source_over_the_check_s_limit_fails_while_another_in_the_same_tick_syncs(
    two_markets, sync_stream, django_capture_on_commit_callbacks
):
    (first, first_key), (second, _) = two_markets
    listings_before = list(MarketListing.objects.filter(source_id=first).values_list("plugin_identifier", flat=True))
    over = MarketError(MarketFailureCode.OVER_LIMIT, "Checking index.json used more than 30 seconds of CPU time.")
    consumer = _consumer(sync_stream, check=RefusingForKey(first_key, over))
    _make_due(first, second)
    _tick(sync_stream)

    served = _serve_everything(consumer, django_capture_on_commit_callbacks)

    assert served == 3
    failed, synced = _source(first), _source(second)
    assert (failed.sync_status, failed.sync_error_code) == ("failing", "market_over_limit")
    assert list(MarketListing.objects.filter(source_id=first).values_list("plugin_identifier", flat=True)) == (
        listings_before
    )
    assert synced.sync_status == "ok"
    assert _pending(sync_stream) == 0


def test_an_unexpected_error_is_recorded_with_a_reference_and_the_next_source_still_syncs(
    two_markets, sync_stream, django_capture_on_commit_callbacks, log_messages
):
    (first, first_key), (second, _) = two_markets
    consumer = _consumer(sync_stream, check=RefusingForKey(first_key, RuntimeError("a bug in the check")))
    _make_due(first, second)
    _tick(sync_stream)
    before = timezone.now()

    _serve_everything(consumer, django_capture_on_commit_callbacks)

    failed = _source(first)
    assert (failed.sync_status, failed.sync_error_code) == ("failing", "market_sync_error")
    prefix = "An unexpected error stopped this sync (reference "
    assert failed.sync_error_message.startswith(prefix)
    reference = failed.sync_error_message.removeprefix(prefix)[:12]
    assert any(f"(reference {reference})" in message for message in log_messages)
    assert failed.sync_started_at is None and failed.sync_queued_at is None
    assert before + timedelta(minutes=59) < failed.next_sync_at < timezone.now() + timedelta(minutes=61)
    assert _source(second).sync_status == "ok"
    assert _pending(sync_stream) == 0


def test_an_entry_that_is_not_a_number_is_acknowledged_and_the_next_served(
    two_markets, superadmin_user, sync_stream, django_capture_on_commit_callbacks
):
    (first, _), _ = two_markets
    consumer = _consumer(sync_stream)
    sync_stream.xadd(STREAM, {"source_id": "not a number"})
    with django_capture_on_commit_callbacks(execute=True):
        MarketSyncSchedule().request(first, superadmin_user)

    assert _serve_everything(consumer, django_capture_on_commit_callbacks) == 2
    assert _pending(sync_stream) == 0
    assert _source(first).sync_queued_at is None


class RecordingFollowUp:
    """Stands in for the follow-up of failed automatic updates; counts its runs, failing if told."""

    def __init__(self, error: Exception | None = None):
        self.runs = 0
        self._error = error

    def run(self) -> None:
        self.runs += 1
        if self._error is not None:
            raise self._error


class BrokenSchedule(MarketSyncSchedule):
    def queue_due(self):
        raise RuntimeError("the schedule is broken")


def test_every_tick_follows_up_failed_automatic_updates_even_when_queuing_fails(
    sync_stream, django_capture_on_commit_callbacks, log_messages
):
    follow_up = RecordingFollowUp()
    consumer = MarketSyncConsumer(sync_stream, "host-a", schedule=BrokenSchedule(), follow_up=follow_up)
    consumer.start()
    _tick(sync_stream)
    _tick(sync_stream)

    _serve_everything(consumer, django_capture_on_commit_callbacks)

    assert follow_up.runs == 2
    assert _pending(sync_stream) == 0
    failed_entries = [message for message in log_messages if message.startswith("Plugin market sync entry ")]
    assert len(failed_entries) == 2 and all(message.endswith(" failed") for message in failed_entries)


def test_a_failing_follow_up_is_logged_and_the_tick_still_queues_what_is_due(
    two_markets, sync_stream, django_capture_on_commit_callbacks, log_messages
):
    (first, _), _ = two_markets
    _make_due(first)
    follow_up = RecordingFollowUp(RuntimeError("a bug in the follow-up"))
    consumer = MarketSyncConsumer(sync_stream, "host-a", schedule=MarketSyncSchedule(), follow_up=follow_up)
    consumer.start()
    _tick(sync_stream)

    with django_capture_on_commit_callbacks(execute=True):
        consumer.process_new(block_milliseconds=None)

    assert follow_up.runs == 1
    assert _source(first).sync_queued_at is not None
    assert "The follow-up of failed automatic plugin updates failed" in log_messages
    assert _pending(sync_stream) == 0


# ---- one sync per source ----


def test_a_duplicate_entry_is_skipped_by_the_claim(
    two_markets, superadmin_user, sync_stream, django_capture_on_commit_callbacks, log_messages
):
    (first, _), _ = two_markets
    consumer = _consumer(sync_stream)
    with django_capture_on_commit_callbacks(execute=True):
        assert MarketSyncSchedule().request(first, superadmin_user) is True
    sync_stream.xadd(STREAM, {"source_id": str(first), "requested_by": str(superadmin_user.pk)})
    log_messages.clear()

    _serve_everything(consumer, django_capture_on_commit_callbacks)

    assert len([message for message in log_messages if message.startswith("plugins.market.synced")]) == 1
    assert any("not queued or already syncing; entry skipped" in message for message in log_messages)


def test_a_tick_does_not_queue_a_source_queued_or_running(two_markets, sync_stream, django_capture_on_commit_callbacks):
    (first, _), (second, _) = two_markets
    _make_due(first, second)
    now = timezone.now()
    MarketSource.objects.filter(pk=first).update(sync_started_at=now)
    MarketSource.objects.filter(pk=second).update(sync_queued_at=now)

    with django_capture_on_commit_callbacks(execute=True):
        tick = MarketSyncSchedule().queue_due()

    assert (tick.queued, tick.requeued, tick.released) == (0, 0, 0)
    assert sync_entries(sync_stream) == []


def test_a_tick_queues_only_sources_whose_next_sync_has_passed_or_is_unset(
    two_markets, sync_stream, django_capture_on_commit_callbacks
):
    (first, _), (second, _) = two_markets
    MarketSource.objects.filter(pk=first).update(next_sync_at=timezone.now() + timedelta(minutes=1))
    MarketSource.objects.filter(pk=second).update(next_sync_at=None)

    with django_capture_on_commit_callbacks(execute=True):
        MarketSyncSchedule().queue_due()

    assert sync_entries(sync_stream) == [{"source_id": str(second)}]
    assert (_source(first).sync_queued_at, _source(second).sync_queued_at is not None) == (None, True)


def test_a_failed_stream_add_leaves_the_source_queued_for_recovery(
    two_markets, superadmin_user, django_capture_on_commit_callbacks
):
    (first, _), _ = two_markets

    def unavailable(source_id, requested_by):
        raise redis.ConnectionError("redis is down")

    with django_capture_on_commit_callbacks(execute=True):
        queued = MarketSyncSchedule(enqueue=unavailable).request(first, superadmin_user)

    assert queued is True and _source(first).sync_queued_at is not None


# ---- the schedule ----


@pytest.mark.parametrize(("minutes", "setting"), [(60, "60"), (5, "5"), (1440, "1440")])
def test_the_next_sync_is_the_interval_after_the_end_of_this_one(two_markets, settings, minutes, setting):
    (first, _), _ = two_markets
    settings.PLUGINS_MARKET_SYNC_INTERVAL_MINUTES = setting
    before = timezone.now()

    run_sync(first)

    after = timezone.now()
    next_sync_at = _source(first).next_sync_at
    assert before + timedelta(minutes=minutes) <= next_sync_at <= after + timedelta(minutes=minutes)


def test_a_failed_sync_is_scheduled_like_a_good_one(two_markets):
    (first, _), _ = two_markets
    MarketSource.objects.filter(pk=first).update(base_url="https://gone.example/market/")
    before = timezone.now()

    run_sync(first)

    source = _source(first)
    assert source.sync_status == "failing"
    assert source.next_sync_at >= before + timedelta(minutes=60)


# ---- recovery ----


def test_a_sync_claimed_more_than_fifteen_minutes_ago_is_released_and_recorded_failing(
    two_markets, sync_stream, django_capture_on_commit_callbacks
):
    (first, _), (second, _) = two_markets
    long_ago = timezone.now() - timedelta(minutes=16)
    recently = timezone.now() - timedelta(minutes=14)
    MarketSource.objects.filter(pk=first).update(sync_started_at=long_ago)
    MarketSource.objects.filter(pk=second).update(sync_started_at=recently)

    with django_capture_on_commit_callbacks(execute=True):
        tick = MarketSyncSchedule().queue_due()

    stopped, running = _source(first), _source(second)
    assert tick.released == 1
    assert (stopped.sync_started_at, stopped.sync_status, stopped.sync_error_code) == (
        None,
        "failing",
        "market_sync_error",
    )
    assert stopped.sync_error_message == STOPPED_SYNC_MESSAGE == (
        "The last sync stopped before it finished; the last good listing is kept."
    )
    assert stopped.next_sync_at > timezone.now() + timedelta(minutes=59)
    assert running.sync_started_at == recently and running.sync_status == "ok"


def test_a_stopped_sync_a_change_asked_to_run_again_is_queued_as_it_is_released(
    two_markets, superadmin_user, sync_stream, django_capture_on_commit_callbacks
):
    (first, _), (second, _) = two_markets
    long_ago = timezone.now() - timedelta(minutes=16)
    MarketSource.objects.filter(pk=first).update(
        sync_started_at=long_ago, sync_rerun_requested_at=long_ago, sync_rerun_requested_by=superadmin_user
    )
    MarketSource.objects.filter(pk=second).update(sync_started_at=long_ago)

    with django_capture_on_commit_callbacks(execute=True):
        MarketSyncSchedule().queue_due()

    assert sync_entries(sync_stream) == [{"source_id": str(first), "requested_by": str(superadmin_user.id)}]
    assert (_source(first).sync_rerun_requested_at, _source(second).sync_queued_at) == (None, None)
    assert _source(first).sync_queued_at is not None


def test_a_released_stopped_sync_is_logged_as_a_failed_sync(two_markets, log_messages):
    (first, _), (second, _) = two_markets
    MarketSource.objects.filter(pk=first).update(sync_started_at=timezone.now() - timedelta(minutes=16))
    MarketSource.objects.filter(pk=second).update(sync_started_at=timezone.now() - timedelta(minutes=14))
    log_messages.clear()

    MarketSyncSchedule().queue_due()

    assert [message for message in log_messages if message.startswith("plugins.market.sync_failed")] == [
        f"plugins.market.sync_failed actor=system (id None) source={first} trigger=scheduled code=market_sync_error",
        f"plugins.market.sync_failed source={first} message={STOPPED_SYNC_MESSAGE}",
    ]


def test_a_source_queued_more_than_fifteen_minutes_ago_gets_its_entry_again(
    two_markets, sync_stream, django_capture_on_commit_callbacks
):
    (first, _), (second, _) = two_markets
    MarketSource.objects.filter(pk=first).update(sync_queued_at=timezone.now() - timedelta(minutes=16))
    MarketSource.objects.filter(pk=second).update(sync_queued_at=timezone.now() - timedelta(minutes=14))
    MarketSource.objects.update(next_sync_at=timezone.now() + timedelta(hours=1))

    with django_capture_on_commit_callbacks(execute=True):
        tick = MarketSyncSchedule().queue_due()
    with django_capture_on_commit_callbacks(execute=True):
        again = MarketSyncSchedule().queue_due()

    assert (tick.requeued, again.requeued) == (1, 0)
    assert sync_entries(sync_stream) == [{"source_id": str(first)}]
    assert _source(first).sync_queued_at > timezone.now() - timedelta(minutes=1)


def test_a_stopped_sync_s_late_release_does_not_free_the_claim_of_the_run_after_it(two_markets):
    (first, _), _ = two_markets

    class ReclaimedMidway:
        """A sync during which recovery released this run and a new run claimed the source."""

        def sync(self, source, actor, trigger):
            MarketSource.objects.filter(pk=source.pk).update(sync_started_at=timezone.now() + timedelta(seconds=5))

    run_sync(first, job=MarketSyncJob(service=ReclaimedMidway()))

    assert _source(first).sync_started_at is not None


# ---- the worker keeps a request's guards ----


def _local_source(url):
    source = MarketSource.objects.create(base_url=url, name="Local market", market_document={})
    key = generate_secret_key().public_key
    MarketSourceKey.objects.create(
        source=source, key_id=key.display_id, public_key=key.to_text(), pinned_at=timezone.now()
    )
    return source.pk


def test_the_worker_refuses_a_market_on_a_private_address_outside_development_mode(settings):
    settings.PLUGINS_DEV_MODE = False
    source_id = _local_source("https://127.0.0.1:9/market/")

    run_sync(source_id)

    source = _source(source_id)
    assert (source.sync_status, source.sync_error_code) == ("failing", "market_unreachable")
    assert "127.0.0.1 resolves to 127.0.0.1, which is not a public internet address" in source.sync_error_message


def test_the_worker_reaches_a_private_address_in_development_mode(settings):
    settings.PLUGINS_DEV_MODE = True
    source_id = _local_source("https://127.0.0.1:9/market/")

    run_sync(source_id)

    # Port 9 has no listener: the socket was really opened, and refused by the host.
    source = _source(source_id)
    assert source.sync_error_code == "market_unreachable"
    assert "not a public internet address" not in source.sync_error_message


def test_the_worker_refuses_a_plain_http_market_outside_development_mode(settings):
    settings.PLUGINS_DEV_MODE = False
    source_id = _local_source("http://market.example/market/")

    run_sync(source_id)

    assert _source(source_id).sync_error_code == "market_url_refused"


# ---- the worker command ----


def test_the_worker_command_exits_at_once_while_plugins_are_off(settings, monkeypatch, log_messages):
    def must_not_run(*args, **kwargs):
        raise AssertionError("the consumer started")

    monkeypatch.setattr(MarketSyncConsumer, "from_settings", must_not_run)
    settings.PLUGINS_ENABLED = False

    call_command("run_plugin_market_sync")

    assert any("no market sync worker" in message for message in log_messages)
