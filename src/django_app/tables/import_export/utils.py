from import_export.enums import EntityType
from import_export.id_mapper import IDMapper

from tables.models.label_models import Label


def attach_labels(instance, id_mapper: IDMapper, label_ids: list, scope: str) -> None:
    """Attach previously-exported labels of `scope` to a freshly-imported instance.

    The ids map to labels the LabelStrategy matched or created in the importing org.
    An id with no Label entry in the file, or a label of another scope, is left off:
    both only come from a crafted file.
    """
    new_label_ids = [
        new_id
        for old_id in label_ids
        if (new_id := id_mapper.get_or_none(EntityType.LABEL, old_id)) is not None
    ]
    if new_label_ids:
        instance.labels.add(*Label.objects.filter(id__in=new_label_ids, scope=scope))
