"""The manager's job queue: first in, first out within a scope, scopes served in turn.

A single first-in-first-out queue lets one organization that queues a large backlog
put every other organization's job behind all of it, so they wait (or are refused by
the intake prediction) until that backlog drains. Here each scope has its own lane and
the worker's pulls take one job from each lane in turn, so another organization's job
starts as soon as a worker slot frees, however long the backlog ahead of it is.

The scope is not on the job message -- the worker is never told whose job it runs --
so the queue looks it up in the execution registry by execution id. Jobs without a
scope share one lane of their own.

It is an ``asyncio.Queue`` with a different store, the way the standard library's
``PriorityQueue`` and ``LifoQueue`` are, so every consumer keeps the ``Queue`` contract:
``get`` waits, ``get_nowait`` raises ``QueueEmpty``, and a job put back goes to the
tail of its own lane.
"""

import asyncio
from collections import OrderedDict, deque
from collections.abc import Callable, Iterator

from common.contracts import ExecutionJobMessage

__all__ = ["ScopeFairJobQueue"]

type ScopeOf = Callable[[str], str | None]


class _ScopeLanes:
    """The store ``asyncio.Queue`` keeps its items in: one lane per scope, taken in turn.

    It offers the deque operations ``asyncio.Queue`` uses on its store: ``append``,
    ``popleft``, ``len`` and iteration.
    """

    def __init__(self, scope_of: ScopeOf) -> None:
        self._scope_of = scope_of
        # Scope -> its waiting jobs, oldest first. Ordered by whose turn is next: a lane
        # just served moves to the back, an emptied lane is dropped, and a scope that
        # was not waiting joins at the back.
        self._lanes: OrderedDict[str | None, deque[ExecutionJobMessage]] = OrderedDict()
        self._size = 0

    def __len__(self) -> int:
        return self._size

    def __iter__(self) -> Iterator[ExecutionJobMessage]:
        for lane in self._lanes.values():
            yield from lane

    def append(self, job: ExecutionJobMessage) -> None:
        scope = self._scope_of(job.execution_id)
        lane = self._lanes.get(scope)
        if lane is None:
            lane = self._lanes[scope] = deque()
        lane.append(job)
        self._size += 1

    def popleft(self) -> ExecutionJobMessage:
        if not self._lanes:
            raise IndexError("pop from an empty job queue")
        scope, lane = next(iter(self._lanes.items()))
        job = lane.popleft()
        self._size -= 1
        if lane:
            self._lanes.move_to_end(scope)
        else:
            del self._lanes[scope]
        return job


class ScopeFairJobQueue(asyncio.Queue[ExecutionJobMessage]):
    """Unbounded job queue that serves one job per scope in turn.

    Args:
        scope_of: The scope a job was submitted under, by execution id; None for a job
            without one. Read once, when the job is put.
    """

    def __init__(self, scope_of: ScopeOf) -> None:
        # Set before the base initializer, which calls `_init`.
        self._scope_of = scope_of
        super().__init__()

    def _init(self, maxsize: int) -> None:
        self._queue = _ScopeLanes(self._scope_of)
