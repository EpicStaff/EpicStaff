import itertools
import os
import signal
import sys
import time

import fakeredis
import pytest

from tables.services.background_job_launcher import (
    BackgroundJobLauncher,
    move_pending_entries,
)

STREAM = "requests"
GROUP = "workers"
OLD_CONSUMER = "django_app"
NEW_CONSUMER = "django_jobs"


@pytest.fixture
def redis_client():
    client = fakeredis.FakeRedis(decode_responses=True)
    yield client
    client.close()


def _read_without_ack(redis_client, consumer: str, count: int) -> list[str]:
    for index in range(count):
        redis_client.xadd(STREAM, {"job": str(index)})
    [(_stream, entries)] = redis_client.xreadgroup(GROUP, consumer, {STREAM: ">"}, count=count)
    return [entry_id for entry_id, _fields in entries]


def _pending_ids(redis_client, consumer: str) -> list[str]:
    pending = redis_client.xpending_range(
        STREAM, GROUP, min="-", max="+", count=1000, consumername=consumer
    )
    return [entry["message_id"] for entry in pending]


def _consumer_names(redis_client) -> set[str]:
    return {consumer["name"] for consumer in redis_client.xinfo_consumers(STREAM, GROUP)}


def _move(redis_client, from_consumer=OLD_CONSUMER, to_consumer=NEW_CONSUMER) -> int:
    return move_pending_entries(
        redis_client, [(STREAM, GROUP)], from_consumer=from_consumer, to_consumer=to_consumer
    )


# More than one batch, so the move has to page through the pending list.
@pytest.mark.parametrize("entry_count", [1, 150])
def test_entries_pending_under_the_old_consumer_move_to_the_new_one(redis_client, entry_count):
    redis_client.xgroup_create(STREAM, GROUP, id="0", mkstream=True)
    left_pending = _read_without_ack(redis_client, OLD_CONSUMER, entry_count)

    moved = _move(redis_client)

    assert moved == entry_count
    assert _pending_ids(redis_client, NEW_CONSUMER) == left_pending
    assert OLD_CONSUMER not in _consumer_names(redis_client)


def test_entries_pending_under_other_consumers_stay_where_they_are(redis_client):
    redis_client.xgroup_create(STREAM, GROUP, id="0", mkstream=True)
    own_pending = _read_without_ack(redis_client, NEW_CONSUMER, 2)
    other_pending = _read_without_ack(redis_client, "someone_else", 2)
    old_pending = _read_without_ack(redis_client, OLD_CONSUMER, 2)

    _move(redis_client)

    assert _pending_ids(redis_client, NEW_CONSUMER) == own_pending + old_pending
    assert _pending_ids(redis_client, "someone_else") == other_pending


def test_an_entry_trimmed_from_the_stream_does_not_stop_the_move(redis_client):
    redis_client.xgroup_create(STREAM, GROUP, id="0", mkstream=True)
    trimmed_id, kept_id = _read_without_ack(redis_client, OLD_CONSUMER, 2)
    redis_client.xdel(STREAM, trimmed_id)

    _move(redis_client)

    assert _pending_ids(redis_client, NEW_CONSUMER) == [kept_id]
    assert OLD_CONSUMER not in _consumer_names(redis_client)


@pytest.mark.parametrize("stream_exists", [False, True], ids=["no_stream", "no_group"])
def test_a_stream_without_the_group_is_skipped(redis_client, stream_exists):
    if stream_exists:
        redis_client.xadd(STREAM, {"job": "0"})

    assert _move(redis_client) == 0
    assert redis_client.exists(STREAM) == stream_exists


def test_the_same_name_on_both_sides_keeps_the_entries_pending(redis_client):
    redis_client.xgroup_create(STREAM, GROUP, id="0", mkstream=True)
    left_pending = _read_without_ack(redis_client, OLD_CONSUMER, 2)

    assert _move(redis_client, to_consumer=OLD_CONSUMER) == 0
    assert _pending_ids(redis_client, OLD_CONSUMER) == left_pending


class ScriptedCommands:
    """Commands run in the launcher's children, which record each start in a file.

    A child cannot change the test's memory, so the starts, the restart delays and what a
    command did are read back from files the children append to.
    """

    def __init__(self, directory, failures_before_success=None, fail=None):
        self._starts = directory / "starts"
        self._delays = directory / "delays"
        self._finished = directory / "finished"
        self._failures_before_success = failures_before_success or {}
        self._fail = fail or (lambda: _raise(RuntimeError("command failed")))

    def run(self, name, *args):
        _append(self._starts, name)
        if self.starts().count(name) <= self._failures_before_success.get(name, 0):
            self._fail()
        if name == "sleeper":
            time.sleep(30)
        if name == "stopper":
            os.kill(os.getppid(), signal.SIGTERM)
            time.sleep(30)
        _append(self._finished, name)

    def sleep(self, seconds):
        _append(self._delays, str(seconds))

    def starts(self) -> list[str]:
        return _lines(self._starts)

    def delays(self) -> list[float]:
        return [float(delay) for delay in _lines(self._delays)]

    def finished(self) -> list[str]:
        return _lines(self._finished)


def _raise(error):
    raise error


def _append(path, line):
    with path.open("a") as file:
        file.write(f"{line}\n")


def _lines(path) -> list[str]:
    return path.read_text().splitlines() if path.exists() else []


@pytest.fixture
def directory(tmp_path_factory):
    # Not tmp_path: tests/conftest.py makes it one directory shared by every test.
    return tmp_path_factory.mktemp("launcher")


def _launcher(commands, scripted, clock=time.monotonic) -> BackgroundJobLauncher:
    return BackgroundJobLauncher(
        commands, run_command=scripted.run, sleep=scripted.sleep, clock=clock
    )


def test_a_command_that_returns_is_not_started_again(directory):
    scripted = ScriptedCommands(directory)

    _launcher([("first",), ("second", "--lane", "light")], scripted).supervise()

    assert sorted(scripted.starts()) == ["first", "second"]


@pytest.mark.parametrize(
    "fail",
    [
        pytest.param(lambda: _raise(RuntimeError("command failed")), id="raises"),
        pytest.param(lambda: sys.exit(3), id="exits"),
        pytest.param(lambda: os.kill(os.getpid(), signal.SIGKILL), id="is_killed"),
    ],
)
def test_a_failed_command_starts_again(directory, fail):
    scripted = ScriptedCommands(directory, failures_before_success={"worker": 1}, fail=fail)

    _launcher([("worker",)], scripted).supervise()

    assert scripted.starts() == ["worker", "worker"]
    assert scripted.finished() == ["worker"]


def test_the_restart_delay_doubles_with_each_failure_in_a_row_up_to_the_maximum(directory):
    scripted = ScriptedCommands(directory, failures_before_success={"worker": 7})

    _launcher([("worker",)], scripted).supervise()

    assert scripted.delays() == [0, 1, 2, 4, 8, 16, 30, 30]


def test_a_command_that_ran_long_before_failing_restarts_after_the_initial_delay(directory):
    scripted = ScriptedCommands(directory, failures_before_success={"worker": 3})
    two_minutes_per_reading = itertools.count(step=120).__next__

    _launcher([("worker",)], scripted, clock=two_minutes_per_reading).supervise()

    assert scripted.delays() == [0, 1, 1, 1]


def test_a_stop_signal_ends_every_child_and_starts_none_again(directory):
    scripted = ScriptedCommands(directory)
    started_at = time.monotonic()

    _launcher([("sleeper",), ("stopper",)], scripted).supervise()

    assert sorted(scripted.starts()) == ["sleeper", "stopper"]
    assert scripted.finished() == []
    assert time.monotonic() - started_at < 10
