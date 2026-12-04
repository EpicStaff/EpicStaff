from django.apps import apps

from tables.models.node_storage_access_models import NodeStorageAccessItem, NodeStorageAccessList
from tables.services.machine_file_access.node_lists import _MACHINE_SLOTS


def test_every_node_field_holding_a_file_access_list_is_a_machine_slot():
    # A list field missing from `_MACHINE_SLOTS` would be saved, copied and versioned by
    # nobody, and its code would run with rows no check ever saw.
    list_fields = {
        (model, field.name)
        for model in apps.get_models()
        if model is not NodeStorageAccessItem
        for field in model._meta.fields
        if field.related_model is NodeStorageAccessList
    }

    assert list_fields == {
        (model, slot.list_field) for model, slots in _MACHINE_SLOTS.items() for slot in slots
    }
