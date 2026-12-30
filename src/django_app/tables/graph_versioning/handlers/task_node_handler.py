from tables.graph_versioning.handlers.null_fk_handler import NullFkHandler
from tables.node_types import NodeType


class TaskNodeHandler(NullFkHandler):
    node_type = NodeType.TASK_NODE
    fk_field = "agent_definition"
    missing_set_attr = "agent_definitions"
    dependency_label = "Agent"
