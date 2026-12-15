"""`async_chunks`: a sync byte iterator served on ASGI one item at a time, and always closed."""

import asyncio
import threading

import pytest

from tables.utils.streaming import async_chunks

pytestmark = pytest.mark.asyncio


class ClosableSource:
    """A sync iterator like a storage stream: counts pulls, records `close()`."""

    def __init__(self, items, fail_after=None):
        self._items = iter(items)
        self._fail_after = fail_after
        self.pulled = 0
        self.closed = False

    def __iter__(self):
        return self

    def __next__(self):
        if self._fail_after is not None and self.pulled == self._fail_after:
            raise RuntimeError("storage went away")
        item = next(self._items)
        self.pulled += 1
        return item

    def close(self):
        self.closed = True


async def test_it_pulls_one_item_per_step_not_the_whole_source():
    source = ClosableSource([b"a", b"b", b"c"])
    stream = async_chunks(source)

    first = await anext(stream)
    await stream.aclose()

    assert first == b"a"
    assert source.pulled == 1


async def test_it_yields_every_item_in_order_then_stops():
    source = ClosableSource([b"a", b"b", b"c"])

    assert [chunk async for chunk in async_chunks(source)] == [b"a", b"b", b"c"]


async def test_it_closes_the_source_once_exhausted():
    source = ClosableSource([b"a"])

    assert [chunk async for chunk in async_chunks(source)] == [b"a"]

    assert source.closed


async def test_it_closes_the_source_and_propagates_when_the_source_fails():
    source = ClosableSource([b"a", b"b"], fail_after=1)
    received = []

    with pytest.raises(RuntimeError, match="storage went away"):
        async for chunk in async_chunks(source):
            received.append(chunk)

    assert received == [b"a"]
    assert source.closed


async def test_it_closes_the_source_when_the_consumer_stops_early():
    source = ClosableSource([b"a", b"b", b"c"])
    stream = async_chunks(source)

    await anext(stream)
    await stream.aclose()

    assert source.closed
    assert source.pulled == 1


async def test_it_serves_a_source_without_close():
    assert [chunk async for chunk in async_chunks(iter([b"a", b"b"]))] == [b"a", b"b"]
    assert [chunk async for chunk in async_chunks(chunk for chunk in [b"x"])] == [b"x"]


class BlockingSource:
    """Second read blocks on a thread until the test releases it; records `close()` overlap."""

    def __init__(self):
        self.reading = threading.Event()
        self.release = threading.Event()
        self.closed = threading.Event()
        self.in_read = False
        self.closed_during_read = False
        self._step = 0

    def __iter__(self):
        return self

    def __next__(self):
        self._step += 1
        if self._step == 1:
            return b"a"
        self.in_read = True
        try:
            self.reading.set()
            self.release.wait(5)
        finally:
            self.in_read = False
        return b"b"

    def close(self):
        self.closed_during_read = self.in_read
        self.closed.set()


async def _cancel_mid_read(stream, reading, release):
    assert await anext(stream) == b"a"
    task = asyncio.ensure_future(anext(stream))
    await asyncio.wait_for(asyncio.to_thread(reading.wait, 5), 5)
    task.cancel()
    await asyncio.sleep(0.1)
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 5)


async def test_cancel_during_a_blocking_read_raises_cancelled_and_closes_a_plain_generator():
    reading, release, closed = threading.Event(), threading.Event(), threading.Event()

    def generator():
        try:
            yield b"a"
            reading.set()
            release.wait(5)
            yield b"b"
        finally:
            closed.set()

    await _cancel_mid_read(async_chunks(generator()), reading, release)

    assert closed.is_set()


async def test_cancel_during_a_blocking_read_closes_the_source_only_after_the_read_returns():
    source = BlockingSource()

    await _cancel_mid_read(async_chunks(source), source.reading, source.release)

    assert source.closed.is_set()
    assert not source.closed_during_read
