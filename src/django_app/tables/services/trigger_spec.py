from dataclasses import dataclass, field, replace
from typing import Any

from tables.models.graph_models import (
    GraphOrganizationUser,
    ScheduleTriggerNode,
    TelegramTriggerNode,
    WebhookTriggerNode,
)
from tables.models.session_models import SessionTrigger
from utils.graph_utils import node_label


@dataclass(frozen=True)
class TriggerSpec:
    """Describes what started a Session, in a form that materializes onto
    `SessionTrigger` columns via `to_fields()`.

    `node_name` and `node_number` are the trigger node's own fields: they build the
    session entrypoint (the node's runtime name) and the `SessionTrigger.node_name`
    snapshot (the node's "Name #N" label).

    `trigger_type` always agrees with whichever node id is populated, because
    the only intended way to build one is through the named constructors below
    (`manual`, `schedule`, `webhook`, `telegram`, `parent_flow`, `dispatched_by_flow`). There is no
    check constraint on `SessionTrigger` enforcing this — the invariant holds
    by construction instead.
    """

    trigger_type: str
    node_name: str | None = None
    node_number: int | None = None
    schedule_trigger_node_id: int | None = None
    webhook_trigger_node_id: int | None = None
    telegram_trigger_node_id: int | None = None
    triggered_by_session_id: int | None = None
    dispatch_root_session_id: int | None = None
    triggered_by_user: GraphOrganizationUser | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def manual(cls, graph_user: GraphOrganizationUser | None = None) -> "TriggerSpec":
        return cls(
            trigger_type=SessionTrigger.TriggerType.MANUAL,
            triggered_by_user=graph_user,
        )

    @classmethod
    def schedule(cls, node: ScheduleTriggerNode) -> "TriggerSpec":
        return cls(
            trigger_type=SessionTrigger.TriggerType.SCHEDULE,
            node_name=node.node_name,
            node_number=node.node_number,
            schedule_trigger_node_id=node.id,
        )

    @classmethod
    def webhook(
        cls, node: WebhookTriggerNode, path: str | None, config_id: str | None = None
    ) -> "TriggerSpec":
        return cls(
            trigger_type=SessionTrigger.TriggerType.WEBHOOK,
            node_name=node.node_name,
            node_number=node.node_number,
            webhook_trigger_node_id=node.id,
            extra={"path": path, "config_id": config_id},
        )

    @classmethod
    def telegram(cls, node: TelegramTriggerNode, payload: dict) -> "TriggerSpec":
        extra = {}
        chat_id = cls._extract_telegram_chat_id(payload)
        if chat_id is not None:
            extra["chat_id"] = chat_id
        return cls(
            trigger_type=SessionTrigger.TriggerType.TELEGRAM,
            node_name=node.node_name,
            node_number=node.node_number,
            telegram_trigger_node_id=node.id,
            extra=extra,
        )

    @classmethod
    def parent_flow(cls, parent_session_id: int) -> "TriggerSpec":
        return cls(
            trigger_type=SessionTrigger.TriggerType.PARENT_FLOW,
            triggered_by_session_id=parent_session_id,
        )

    @classmethod
    def dispatched_by_flow(
        cls, parent_session_id: int, dispatch_root_session_id: int
    ) -> "TriggerSpec":
        return cls(
            trigger_type=SessionTrigger.TriggerType.DISPATCHED_BY_FLOW,
            triggered_by_session_id=parent_session_id,
            dispatch_root_session_id=dispatch_root_session_id,
        )

    @staticmethod
    def _extract_telegram_chat_id(payload: dict) -> int | None:
        """Telegram update payloads carry the chat id at `message.chat.id` or,
        for inline-keyboard callbacks, `callback_query.message.chat.id`."""
        payload = payload or {}
        message = payload.get("message")
        if message is None:
            message = (payload.get("callback_query") or {}).get("message")
        if not isinstance(message, dict):
            return None
        chat = message.get("chat")
        if not isinstance(chat, dict):
            return None
        return chat.get("id")

    def as_test_run(self) -> "TriggerSpec":
        """Return a copy flagged as an editor test run; the original spec is left unchanged."""
        return replace(self, extra={**self.extra, SessionTrigger.TEST_RUN_EXTRA_KEY: True})

    @property
    def node_id(self) -> int | None:
        """Id of the node that triggered the session, whichever type applies."""
        return (
            self.schedule_trigger_node_id
            or self.webhook_trigger_node_id
            or self.telegram_trigger_node_id
        )

    def _node_label(self) -> str | None:
        if self.node_name is None:
            return None
        return node_label(node_name=self.node_name, node_number=self.node_number)

    def to_fields(self) -> dict:
        """Kwargs for `SessionTrigger.objects.create(session=session, **spec.to_fields())`."""
        return {
            "trigger_type": self.trigger_type,
            "node_name": self._node_label(),
            "schedule_trigger_node_id": self.schedule_trigger_node_id,
            "webhook_trigger_node_id": self.webhook_trigger_node_id,
            "telegram_trigger_node_id": self.telegram_trigger_node_id,
            "triggered_by_session_id": self.triggered_by_session_id,
            "dispatch_root_session_id": self.dispatch_root_session_id,
            "triggered_by_user": self.triggered_by_user,
            "extra": self.extra,
        }
