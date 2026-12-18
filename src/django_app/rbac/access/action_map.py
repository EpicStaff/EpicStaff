"""Mappings from DRF action names to required `Permission` bits.

`HasOrgPermission` reads a view's `rbac_action_map` and falls back to
`DEFAULT_ACTION_MAP` when the view declares none. `CONTENT_FOLLOWS_ROOT_ACTION_MAP`
is for the viewsets whose rows belong to an item: a flow's nodes, edges and
notes, an agent's realtime settings, a python tool's configurations, a
knowledge source's documents and RAG configurations.
"""

from rbac.models.enums import Permission

DEFAULT_ACTION_MAP = {
    "list": Permission.READ,  # TODO: refactor for list permissions
    "retrieve": Permission.READ,
    "create": Permission.CREATE,
    "update": Permission.UPDATE,
    "partial_update": Permission.UPDATE,
    "destroy": Permission.DELETE,
}

# For viewsets whose rows belong to an item (a flow's nodes, edges and notes, a
# tool's configurations, a knowledge source's documents...): the content follows its
# root item. Adding, changing or removing one edits the item, so every write needs
# UPDATE, the same bit the bulk flow save needs. Creating or deleting the item itself
# stays on DEFAULT_ACTION_MAP.
CONTENT_FOLLOWS_ROOT_ACTION_MAP = {
    "list": Permission.READ,
    "retrieve": Permission.READ,
    "create": Permission.UPDATE,
    "update": Permission.UPDATE,
    "partial_update": Permission.UPDATE,
    "destroy": Permission.UPDATE,
}


def _gated_action(view) -> Permission | None:
    """Return the action the view's current DRF action needs: per-view map > default map > None.

    The one reading of a view's action map: the gate asks it of the resource type, and a
    view asks it again for the item the request reaches.
    """
    action_map = getattr(view, "rbac_action_map", None) or DEFAULT_ACTION_MAP
    action_name = getattr(view, "action", None)
    return action_map.get(action_name) if action_name else None
