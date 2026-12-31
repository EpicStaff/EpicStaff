from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import transaction
from django.utils import timezone
from utils.logger import logger

from tables.graph_collab.presence_service import presence_service
from tables.graph_collab.protocol import (
    GraphSavedMessage,
    PresenceStateUpdatedMessage,
)
from tables.graph_collab.utils import build_editor_info


def _group_name(graph_id: int) -> str:
    return f"graph_edit_{graph_id}"


class GraphEditNotifier:
    """
    Synchronous helpers for broadcasting graph collaboration events from
    HTTP views (which are sync). Uses async_to_sync to bridge into the
    channel layer.
    """

    @staticmethod
    def notify_graph_saved(
        graph_id: int,
        new_save_version: int,
        user,
        saved_at: str,
    ) -> None:
        editor = build_editor_info(user=user)
        message = GraphSavedMessage(
            graph_id=graph_id,
            new_save_version=new_save_version,
            saved_by=editor,
            saved_at=saved_at,
        )
        GraphEditNotifier._send(graph_id, message.model_dump())

    @staticmethod
    def notify_graph_saved_after_commit(*, graph_id: int, new_save_version: int, user) -> None:
        """Tell the flow's open editors about the save once the current transaction commits."""
        transaction.on_commit(
            lambda: GraphEditNotifier.notify_graph_saved(
                graph_id=graph_id,
                new_save_version=new_save_version,
                user=user,
                saved_at=timezone.now().isoformat(),
            ),
            # The save is already committed; a failed broadcast must not turn it into a 500.
            robust=True,
        )

    @staticmethod
    def notify_profile_updated(user) -> None:
        """Send the user's new name and avatar to every graph they have open, on any worker.

        Best effort: the profile is already saved, so a Redis failure is logged, not raised.
        """
        try:
            graph_ids = presence_service.get_graph_ids_of_user(user.pk)
        except Exception as exc:
            logger.error("Failed to look up the graphs open by user {}: {}", user.pk, exc)
            return
        if not graph_ids:
            return
        message = PresenceStateUpdatedMessage(editor=build_editor_info(user)).model_dump()
        for graph_id in graph_ids:
            GraphEditNotifier._send(graph_id, message)

    @staticmethod
    def _send(graph_id: int, message: dict) -> None:
        layer = get_channel_layer()
        if layer is None:
            logger.warning(
                "Channel layer is not configured — skipping broadcast for graph {}",
                graph_id,
            )
            return
        try:
            async_to_sync(layer.group_send)(_group_name(graph_id), message)
        except Exception as exc:
            logger.error("Failed to broadcast to graph {} group: {}", graph_id, exc)
