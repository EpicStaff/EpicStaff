"""The name a flow node runs under, and the label read back from it.

django_app builds the name when it turns a flow into session data; crew reads the label
back out of it to name the node in a message to the user. Both sides import these two
functions, so the format is written once.
"""

import re

__all__ = ["format_runtime_node_name", "runtime_node_name_to_label"]

# `format_runtime_node_name` appends exactly one " #<node id>" to the label.
_NODE_ID_SUFFIX = re.compile(r" #\d+\Z")


def format_runtime_node_name(label: str, node_id: int) -> str:
    """Return the name a node runs under: its label followed by " #<node id>".

    The label alone is not unique -- two nodes can share one -- so the id makes the name
    the node's key in a session: LangGraph node, edge ends, routes, entrypoint, message
    name.
    """
    return f"{label} #{node_id}"


def runtime_node_name_to_label(node_name: str) -> str:
    """Return the label the user gave a node: "Writer #1 #352" becomes "Writer #1".

    Same rule as the frontend `runtimeNodeNameToLabel`; a name without the id suffix
    comes back unchanged. Display only: the runtime name stays the node's key, since two
    nodes can share a label.
    """
    return _NODE_ID_SUFFIX.sub("", node_name)
