import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from django.contrib.auth import get_user_model
from django_redis import get_redis_connection

from tables.graph_collab.protocol import EditorInfo
from tables.graph_collab.utils import build_editor_info

PRESENCE_HEARTBEAT_INTERVAL_SECONDS = 30
# Four heartbeats: a live socket keeps its entry through two failed ones, even when each of
# them waited for the Redis timeout first. A killed worker's editors stay listed this long,
# and in an open client until its next heartbeat.
PRESENCE_ENTRY_TTL_SECONDS = 4 * PRESENCE_HEARTBEAT_INTERVAL_SECONDS


@dataclass(frozen=True)
class PresenceSocket:
    """One open editor socket; the same value must be used from connect until disconnect.

    Attributes:
        joined_at: Unix time the socket opened. Orders the editors of a graph.
    """

    graph_id: int
    user_id: int
    channel_name: str
    joined_at: float

    @property
    def graph_member(self) -> str:
        """Return the entry of this socket in its graph's sorted set."""
        return f"{self.user_id}:{self.joined_at}:{self.channel_name}"

    @property
    def user_member(self) -> str:
        """Return the entry of this socket in its user's sorted set."""
        return f"{self.graph_id}:{self.channel_name}"


class GraphPresenceService:
    """Tracks which users have which graph open, across every Django worker.

    Redis holds one entry per open socket, in two sorted sets scored by the time the entry
    expires: one per graph (who is in it) and one per user (which graphs they are in). A
    socket renews its entry while it is open, so the entries of a killed worker expire. No
    name or avatar is stored: they are read from the database when an editor list is built.

    Every method does blocking I/O and must not run on the event loop thread.
    """

    def __init__(
        self,
        entry_ttl_seconds: float = PRESENCE_ENTRY_TTL_SECONDS,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.entry_ttl_seconds = entry_ttl_seconds
        # Wall-clock time: expiry times are compared across workers, which share one host.
        self.clock = clock

    def mark_present(self, socket: PresenceSocket) -> bool:
        """Add `socket` to its graph or renew its entry; return whether its user just arrived.

        Used both when a socket opens and on every heartbeat, so an entry lost while the
        socket is alive comes back. One transaction reads and writes: of the sockets of a
        user opening at once exactly one gets True, the one whose caller tells the others.
        """
        graph_key = self._graph_key(socket.graph_id)
        user_key = self._user_key(socket.user_id)
        now = self.clock()
        expires_at = now + self.entry_ttl_seconds
        # A key lives as long as its newest entry, so an abandoned graph leaves nothing.
        key_ttl_milliseconds = int(self.entry_ttl_seconds * 1000)
        with get_redis_connection("default").pipeline(transaction=True) as pipeline:
            pipeline.zrangebyscore(graph_key, f"({now}", "+inf")
            pipeline.zadd(graph_key, {socket.graph_member: expires_at})
            pipeline.zremrangebyscore(graph_key, "-inf", now)
            pipeline.pexpire(graph_key, key_ttl_milliseconds)
            pipeline.zadd(user_key, {socket.user_member: expires_at})
            pipeline.zremrangebyscore(user_key, "-inf", now)
            pipeline.pexpire(user_key, key_ttl_milliseconds)
            live_members, *_ = pipeline.execute()
        return socket.user_id not in self._user_ids_in_join_order(live_members)

    def leave(self, socket: PresenceSocket) -> bool:
        """Remove `socket` and return whether its user has no live socket left in the graph.

        One transaction removes and reads: of the sockets of a user closing at once exactly
        one gets True. A socket whose entry is already gone also gets True, so that after a
        loss of the Redis data the others are still told at once.
        """
        graph_key = self._graph_key(socket.graph_id)
        with get_redis_connection("default").pipeline(transaction=True) as pipeline:
            pipeline.zrem(graph_key, socket.graph_member)
            pipeline.zrangebyscore(graph_key, f"({self.clock()}", "+inf")
            pipeline.zrem(self._user_key(socket.user_id), socket.user_member)
            _, live_members, _ = pipeline.execute()
        return socket.user_id not in self._user_ids_in_join_order(live_members)

    def get_editors(self, graph_id: int) -> list[EditorInfo]:
        """Return each user with a live socket in the graph once, in the order they joined.

        Names and avatars are the current ones in the database; a deleted user is left out.
        """
        user_ids = self._user_ids_in_join_order(self._live_members(self._graph_key(graph_id)))
        users_by_id = get_user_model().objects.in_bulk(user_ids)
        return [
            build_editor_info(users_by_id[user_id])
            for user_id in user_ids
            if user_id in users_by_id
        ]

    def get_graph_ids_of_user(self, user_id: int) -> list[int]:
        """Return the ids of the graphs the user has a live socket in, on any worker."""
        members = self._live_members(self._user_key(user_id))
        return sorted({int(member.decode().partition(":")[0]) for member in members})

    def _live_members(self, key: str) -> list[bytes]:
        return get_redis_connection("default").zrangebyscore(key, f"({self.clock()}", "+inf")

    @staticmethod
    def _graph_key(graph_id: int) -> str:
        return f"graph_collab:presence:graph:{graph_id}"

    @staticmethod
    def _user_key(user_id: int) -> str:
        return f"graph_collab:presence:user:{user_id}"

    @staticmethod
    def _user_ids_in_join_order(graph_members: Iterable[bytes]) -> list[int]:
        """Return the distinct users of `graph_members`, by the time their first socket joined."""
        sockets = []
        for member in graph_members:
            user_id, joined_at, _ = member.decode().split(":", 2)
            sockets.append((float(joined_at), int(user_id)))
        return list(dict.fromkeys(user_id for _, user_id in sorted(sockets)))


presence_service = GraphPresenceService()
