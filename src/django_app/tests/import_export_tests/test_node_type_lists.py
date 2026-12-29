"""The flow node types are listed three times and the lists must agree.

`NodeType` (tables) names a node in a flow version and an export, `EntityType` (the
import/export framework) names it in the file format, and `NODE_ENTITY_TYPES_IN_ORDER` is
the order nodes are imported in. A node type added to one list but not the others is
silently left out of exports, imports or flow versions.
"""

from import_export.constants import NODE_ENTITY_TYPES_IN_ORDER
from import_export.enums import EntityType
from tables.node_types import NodeType


def test_every_node_type_is_an_entity_type_in_import_order():
    assert [EntityType(node_type) for node_type in NodeType] == list(NODE_ENTITY_TYPES_IN_ORDER)
