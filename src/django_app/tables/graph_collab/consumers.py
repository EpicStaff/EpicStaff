import asyncio
import time

from asgiref.sync import sync_to_async
from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.contrib.auth.models import AnonymousUser
from rbac.identity.tickets import reload_active_user
from rest_framework.exceptions import PermissionDenied
from utils.logger import logger

from tables.exceptions import GraphNotFoundError
from tables.graph_collab.presence_service import (
    PRESENCE_HEARTBEAT_INTERVAL_SECONDS,
    PresenceSocket,
    presence_service,
)
from tables.graph_collab.protocol import (
    ErrorMessage,
    PresenceStateMessage,
    UserJoinedMessage,
    UserLeftMessage,
)
from tables.services.session_access import (
    ACCESS_RECHECK_INTERVAL_SECONDS,
    assert_graph_readable,
)

CLOSE_CODE_BAD_REQUEST = 4400
CLOSE_CODE_UNAUTHENTICATED = 4401
CLOSE_CODE_FORBIDDEN = 4403
CLOSE_CODE_NOT_FOUND = 4404
CLOSE_CODE_INTERNAL_ERROR = 1011

# How long a user who lost access keeps the socket while a stalled Redis delays the leave.
LEAVE_WAIT_BEFORE_CLOSE_SECONDS = 3


def _group_name(graph_id: int) -> str:
    return f"graph_edit_{graph_id}"


class GraphEditConsumer(AsyncJsonWebsocketConsumer):
    """
    WebSocket consumer for graph co-editing events.

    Clients connect to /ws/graphs/{graph_id}/edit/?ticket=<token>.
    After connect they can send graph_modified messages which are broadcast
    to all other consumers for the same graph. graph_saved events are pushed
    from HTTP views via GraphEditNotifier.

    Access is checked when the socket opens and again every
    `access_recheck_interval` seconds while it is open, against the user's current
    row: a user deactivated, removed from the org or stripped of FLOWS READ is
    closed with the code `connect()` would refuse them with, and the other editors
    see them leave.

    Every `presence_heartbeat_interval` seconds the socket's presence entry is renewed and
    the client gets the current editors, which corrects a list left wrong by a lost or late
    `user_joined` / `user_left`. That runs apart from the access re-check: a re-check that
    cannot run closes the socket, a heartbeat that fails is only logged and tried again at
    the next one.

    Presence calls run with `thread_sensitive=False`. The default is one thread shared by the
    whole worker, where a stalled Redis would hold up every ticket and access check.
    """

    access_recheck_interval: float = ACCESS_RECHECK_INTERVAL_SECONDS
    presence_heartbeat_interval: float = PRESENCE_HEARTBEAT_INTERVAL_SECONDS

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._access_recheck_task: asyncio.Task | None = None
        self._presence_heartbeat_task: asyncio.Task | None = None
        self._presence_heartbeat_stopped = asyncio.Event()
        self._in_graph = False
        self._leave_task: asyncio.Task | None = None

    async def connect(self):
        user = self.scope.get("user")
        if not user or isinstance(user, AnonymousUser):
            await self.close(code=CLOSE_CODE_UNAUTHENTICATED)
            return

        graph_id_str = self.scope["url_route"]["kwargs"]["graph_id"]
        try:
            self.graph_id = int(graph_id_str)
        except (ValueError, TypeError):
            await self.close(code=CLOSE_CODE_BAD_REQUEST)
            return

        refusal_code = await self._graph_access_refusal_code(user)
        if refusal_code is not None:
            await self.close(code=refusal_code)
            return

        self._presence_socket = PresenceSocket(
            graph_id=self.graph_id,
            user_id=user.pk,
            channel_name=self.channel_name,
            joined_at=time.time(),
        )
        self.group = _group_name(self.graph_id)
        self._in_graph = True
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()
        logger.info("User {} connected to graph {} edit channel", user.pk, self.graph_id)

        await self._refresh_presence()

        self._presence_heartbeat_task = asyncio.create_task(self._refresh_presence_periodically())
        self._access_recheck_task = asyncio.create_task(self._recheck_access_periodically())

    async def __call__(self, scope, receive, send):
        # The heartbeat and the access re-check run in their own tasks, and an event already
        # queued for this channel may still be dispatched after the re-check closed the socket,
        # while an ASGI server rejects any frame after the close. The guard wraps the ASGI
        # `send` itself, the one call every frame goes through: channels' `send_json` and
        # `close` reach the lower sends via `super()`, so an override of `send` on this class
        # would be skipped.
        async def send_unless_left(message):
            if message["type"] == "websocket.send" and not self._in_graph:
                return
            await send(message)

        try:
            await super().__call__(scope, receive, send_unless_left)
        finally:
            # Not in `disconnect`: channels skips it when a handler or the channel layer raises,
            # and the heartbeat would then list the user as present forever.
            await self._stop_access_recheck()
            await self._leave_graph_once()

    async def _stop_access_recheck(self) -> None:
        if self._access_recheck_task is None:
            return
        self._access_recheck_task.cancel()
        try:
            await self._access_recheck_task
        except asyncio.CancelledError:
            pass
        except Exception:
            # The task may have finished by failing to close the socket; the graph still has
            # to be left.
            logger.exception("Graph {} edit access re-check task failed", self.graph_id)

    async def _graph_access_refusal_code(self, user) -> int | None:
        # A graph of another org closes with the same code as a missing one, so the
        # close code never reveals that the graph exists.
        try:
            await database_sync_to_async(assert_graph_readable)(
                user, self.graph_id, api_key_org_id=self.scope.get("api_key_org_id")
            )
        except GraphNotFoundError:
            return CLOSE_CODE_NOT_FOUND
        except PermissionDenied:
            return CLOSE_CODE_FORBIDDEN
        return None

    async def _current_access_refusal_code(self) -> int | None:
        # The user in the scope is the row read when the socket opened; a deactivation,
        # a deletion or a revoked superadmin flag since then shows only on a fresh one.
        user = await database_sync_to_async(reload_active_user)(self.scope["user"].pk)
        if user is None:
            return CLOSE_CODE_UNAUTHENTICATED
        return await self._graph_access_refusal_code(user)

    async def _recheck_access_periodically(self) -> None:
        try:
            while True:
                await asyncio.sleep(self.access_recheck_interval)
                close_code = await self._current_access_refusal_code()
                if close_code is not None:
                    break
        except Exception:
            # A check that cannot run must not leave the socket open unchecked.
            logger.exception("Graph {} edit access re-check failed", self.graph_id)
            close_code = CLOSE_CODE_INTERNAL_ERROR

        logger.info(
            "Closing graph {} edit channel of user {} with {} after the access re-check",
            self.graph_id,
            self.scope["user"].pk,
            close_code,
        )
        await self._leave_graph_once(wait_seconds=LEAVE_WAIT_BEFORE_CLOSE_SECONDS)
        await self.close(code=close_code)

    async def _refresh_presence_periodically(self) -> None:
        """Refresh the socket's presence until `_leave_graph` stops the heartbeat.

        Stopped by an event, never cancelled: a cancelled task would leave its Redis call
        running in a thread, which could add the entry back after the socket left.
        """
        while not await self._heartbeat_stopped_within(self.presence_heartbeat_interval):
            try:
                await self._refresh_presence()
            except Exception:
                # The socket itself is healthy, and the entry outlives several heartbeats.
                logger.exception("Graph {} presence heartbeat failed", self.graph_id)

    async def _heartbeat_stopped_within(self, seconds: float) -> bool:
        try:
            async with asyncio.timeout(seconds):
                await self._presence_heartbeat_stopped.wait()
        except TimeoutError:
            return False
        return True

    async def _refresh_presence(self) -> None:
        """Renew the socket's presence entry and send its client the current editors.

        The others are told of the user if they had no live entry before: the socket has just
        opened, or its entry was lost while it stayed open.
        """
        user_arrived = await sync_to_async(presence_service.mark_present, thread_sensitive=False)(
            self._presence_socket
        )
        editors = await database_sync_to_async(
            presence_service.get_editors, thread_sensitive=False
        )(self.graph_id)
        if user_arrived:
            for editor in editors:
                if editor.user_id == self._presence_socket.user_id:
                    await self.channel_layer.group_send(
                        self.group, UserJoinedMessage(editor=editor).model_dump()
                    )
        await self.send_json(PresenceStateMessage(editors=editors).model_dump())

    async def _leave_graph_once(self, wait_seconds: float | None = None) -> None:
        """Leave the graph if the socket is in it, and wait for that leave to finish.

        Called when the access re-check closes the socket and when the socket ends; the later
        call waits for the leave of the earlier one, so the other editors get one `user_left`.
        The leave is a task of its own: running out of `wait_seconds`, or a cancellation of the
        caller, does not cut it short.
        """
        if self._in_graph:
            self._in_graph = False
            self._leave_task = asyncio.create_task(self._leave_graph())
        if self._leave_task is not None:
            await asyncio.wait({self._leave_task}, timeout=wait_seconds)

    async def _leave_graph(self) -> None:
        """Leave presence and the group, announcing the user if it was their last socket.

        Logs a failure instead of raising it: the caller may have stopped waiting.
        """
        self._presence_heartbeat_stopped.set()
        if self._presence_heartbeat_task is not None:
            # A heartbeat already under way finishes first, or it would add the entry back.
            await asyncio.wait({self._presence_heartbeat_task})
        # Presence goes first: a failing channel layer must not leave a ghost editor behind.
        try:
            is_last_socket_of_user = await sync_to_async(
                presence_service.leave, thread_sensitive=False
            )(self._presence_socket)
        except Exception:
            # Whether the user has another tab open is unknown, so nothing is announced. Once
            # the entry expires, the next heartbeat of each other editor drops the user.
            logger.exception("Graph {} edit channel failed to leave presence", self.graph_id)
            is_last_socket_of_user = False
        try:
            try:
                await self.channel_layer.group_discard(self.group, self.channel_name)
            finally:
                # Sent even when leaving the group failed: no later call announces the user.
                if is_last_socket_of_user:
                    await self.channel_layer.group_send(
                        self.group,
                        UserLeftMessage(user_id=self._presence_socket.user_id).model_dump(),
                    )
        except Exception:
            logger.exception("Graph {} edit channel failed to leave the group", self.graph_id)

    async def receive_json(self, content, **kwargs):
        """
        Fallback for messages that sended from FE
        (not available right now, so marked as unknown)
        """
        message_type = content.get("type")

        await self.send_json(
            ErrorMessage(
                code="unknown_message_type",
                message=f"Unknown message type: {message_type!r}",
            ).model_dump()
        )

    # --- Channel layer handlers ---

    async def graph_modified(self, event):
        await self.send_json(event)

    async def graph_saved(self, event):
        await self.send_json(event)

    async def user_joined(self, event):
        await self.send_json(event)

    async def user_left(self, event):
        await self.send_json(event)

    async def presence_state(self, event):
        await self.send_json(event)

    async def presence_state_updated(self, event):
        await self.send_json(event)
