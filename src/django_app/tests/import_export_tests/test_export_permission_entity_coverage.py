"""Every importable entity type is either gated by an export permission or exempt from it.

A strategy whose `resource_type` offers `export` would otherwise
be bundled into every flow export without any permission check.
"""

from rbac.access.catalog import RESOURCE_TYPE_METADATA
from import_export.permissions import EXPORT_EXEMPT_TYPES, EXPORT_RESOURCE_MAP
from import_export.registry import entity_registry

RESOURCES_OFFERING_EXPORT = {
    entry["code"] for entry in RESOURCE_TYPE_METADATA if "export" in entry["applicable_actions"]
}


def test_every_type_on_an_exportable_resource_is_gated_or_exempt():
    undecided = {
        strategy.entity_type
        for strategy in entity_registry.strategies()
        if strategy.resource_type is not None
        and strategy.resource_type.value in RESOURCES_OFFERING_EXPORT
        and strategy.entity_type not in EXPORT_RESOURCE_MAP
        and strategy.entity_type not in EXPORT_EXEMPT_TYPES
    }

    assert not undecided, f"Decide whether export gates these types: {sorted(undecided)}"

