import asyncio

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.contrib.auth.models import AnonymousUser
from rbac.identity.tickets import reload_active_user
from rest_framework.exceptions import PermissionDenied
from utils.logger import logger

from tables.exceptions import GraphNotFoundError
from tables.graph_collab.presence_service import presence_service
from tables.graph_collab.protocol import (
    ErrorMessage,
    PresenceStateMessage,
    UserJoinedMessage,
    UserLeftMessage,
)
from tables.graph_collab.utils import build_editor_info
from tables.services.session_access import (
    ACCESS_RECHECK_INTERVAL_SECONDS,
    assert_graph_readable,
)

CLOSE_CODE_BAD_REQUEST = 4400
CLOSE_CODE_UNAUTHENTICATED = 4401
CLOSE_CODE_FORBIDDEN = 4403
CLOSE_CODE_NOT_FOUND = 4404
CLOSE_CODE_INTERNAL_ERROR = 1011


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
    """

    access_recheck_interval: float = ACCESS_RECHECK_INTERVAL_SECONDS

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._access_recheck_task: asyncio.Task | None = None
        self._closed_by_server = False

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

        self.group = _group_name(self.graph_id)
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()
        logger.info("User {} connected to graph {} edit channel", user.pk, self.graph_id)

        editor = build_editor_info(user)
        already_present = presence_service.has_user(self.graph_id, user.pk)
        presence_service.add(self.graph_id, self.channel_name, editor)

        await self.send_json(
            PresenceStateMessage(
                editors=presence_service.get_editors(self.graph_id),
            ).model_dump()
        )

        if not already_present:
            await self.channel_layer.group_send(
                self.group,
                UserJoinedMessage(editor=editor).model_dump(),
            )

        self._access_recheck_task = asyncio.create_task(self._recheck_access_periodically())

    async def disconnect(self, code):
        if self._access_recheck_task is not None:
            self._access_recheck_task.cancel()
            try:
                await self._access_recheck_task
            except asyncio.CancelledError:
                pass
            except Exception:
                # The task may have finished by failing to close the socket; the disconnect
                # still has to leave the graph.
                logger.exception("Graph {} edit access re-check task failed", self.graph_id)
        await self._leave_graph()

    async def __call__(self, scope, receive, send):
        # The access re-check closes the socket from its own task, while an event already
        # queued for this channel may still be dispatched, and an ASGI server rejects any
        # frame after the close. The guard wraps the ASGI `send` itself, the one call every
        # frame goes through: channels' `send_json` and `close` reach the lower sends via
        # `super()`, so an override of `send` on this class would be skipped.
        async def send_unless_closed_by_server(message):
            if self._closed_by_server and message["type"] != "websocket.close":
                return
            await send(message)

        await super().__call__(scope, receive, send_unless_closed_by_server)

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
        self._closed_by_server = True
        # Shielded: a disconnect arriving meanwhile cancels this task, and the other
        # editors must still be told that the user left. A failure to leave must not keep
        # the socket open; a cancellation still propagates.
        # The reference keeps the leave alive when this task is cancelled: the event loop
        # holds a shielded task only weakly.
        leave_task = asyncio.ensure_future(self._leave_graph())
        try:
            await asyncio.shield(leave_task)
        except Exception:
            logger.exception("Graph {} edit channel failed to leave the group", self.graph_id)
        await self.close(code=close_code)

    async def _leave_graph(self) -> None:
        """Leave the graph's group and presence once, announcing the user if it was their last socket.

        Runs on disconnect and when the access re-check closes the socket, whichever
        comes first; the later call finds the group already left and does nothing, so
        the other editors get one `user_left`.
        """
        group = getattr(self, "group", None)
        if group is None:
            return
        self.group = None
        # Presence is in memory and cannot fail, so it goes first: a failing channel layer
        # must not leave a ghost editor behind.
        presence_service.remove(self.graph_id, self.channel_name)
        user = self.scope.get("user")
        is_last_socket_of_user = (
            user
            and not isinstance(user, AnonymousUser)
            and not presence_service.has_user(self.graph_id, user.pk)
        )
        try:
            # Left before the announcement, so the socket does not receive its own user_left.
            await self.channel_layer.group_discard(group, self.channel_name)
        finally:
            # Sent even when leaving the group failed: the group is already marked as left,
            # so no later call would announce the user. A socket the server closed receives
            # nothing either way, as `__call__` drops it.
            if is_last_socket_of_user:
                await self.channel_layer.group_send(
                    group,
                    UserLeftMessage(user_id=user.pk).model_dump(),
                )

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
