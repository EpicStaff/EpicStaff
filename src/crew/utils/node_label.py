from src.shared.runtime_node_name import runtime_node_name_to_label


def display_name(label: str, node_name: str) -> str:
    """Name a node the way a message to the user does, e.g. `Python node "Clean data #2"`."""
    return f'{label} "{runtime_node_name_to_label(node_name)}"'
