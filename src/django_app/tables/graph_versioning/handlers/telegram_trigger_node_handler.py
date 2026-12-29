from tables.graph_versioning.handlers.null_fk_handler import NullFkHandler
from tables.node_types import NodeType


class TelegramTriggerNodeHandler(NullFkHandler):
    node_type = NodeType.TELEGRAM_TRIGGER_NODE
    fk_field = "webhook_trigger"
    missing_set_attr = "webhooks"
    dependency_label = "Webhook Trigger"
