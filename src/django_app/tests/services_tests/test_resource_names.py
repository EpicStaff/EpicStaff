import pytest
from django.contrib.auth import get_user_model

from rbac.governance.delete_resource_names import (
    known_excluded_resource_labels,
    known_resource_names,
)
from rbac.models import Organization


def _cascade_closure(root_model):
    """Return every model reachable from root_model by following only CASCADE-delete relations."""
    seen = {root_model}
    frontier = [root_model]
    while frontier:
        current = frontier.pop()
        for rel in current._meta.related_objects:
            on_delete = getattr(rel.field.remote_field, "on_delete", None)
            if getattr(on_delete, "__name__", "") != "CASCADE":
                continue
            if rel.related_model not in seen:
                seen.add(rel.related_model)
                frontier.append(rel.related_model)
    return seen


@pytest.mark.parametrize("root_model", [Organization, get_user_model()], ids=["organization", "user"])
def test_every_cascade_reachable_model_is_mapped_or_excluded(root_model):
    """A delete preview names every model the delete removes, or deliberately hides it."""
    unmapped = [
        label for label in (model._meta.label for model in _cascade_closure(root_model))
        if label not in known_resource_names() and label not in known_excluded_resource_labels()
    ]
    assert unmapped == [], f"CASCADE-reachable from {root_model.__name__} but unmapped: {sorted(unmapped)}"
