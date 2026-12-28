"""Label import and the built-in Tool labels.

A built-in label is an org-less Tool label shipped with the product. An import never makes
or reuses one, and an imported top-level Tool label never takes a built-in label's name.
"""

import pytest
from django.db import transaction

from tables.import_export.enums import EntityType
from tables.import_export.id_mapper import IDMapper
from tables.import_export.registry import entity_registry
from tables.import_export.schemas import ImportSettings
from tables.models.label_models import Label
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


def _import_label(name, scope, org_id):
    return entity_registry.get_strategy(EntityType.LABEL).import_entity(
        {"id": 7001, "name": name, "parent": None, "metadata": {"color": "red"}, "scope": scope},
        IDMapper(),
        settings=ImportSettings(import_labels=True),
        org_id=org_id,
    )


@pytest.fixture
def built_in_storage(db):
    return Label.objects.create(name="Storage", org=None, scope=Label.Scope.TOOL)


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["Storage", "Fresh"], ids=["built-in-name", "new-name"])
def test_a_label_import_without_an_org_never_makes_or_reuses_a_built_in_label(built_in_storage, name):
    # Whether the strategy raises or skips is open; what must hold is no org-less label.
    try:
        with transaction.atomic():
            imported = _import_label(name, Label.Scope.TOOL, org_id=None)
    except Exception:
        imported = None

    assert imported is None or imported.org_id is not None
    assert list(Label.objects.filter(org__isnull=True).values_list("id", flat=True)) == [built_in_storage.id]


@pytest.mark.django_db
def test_an_imported_top_level_tool_label_with_a_built_in_name_is_suffixed_and_reused(built_in_storage, acme):
    first = _import_label("Storage", Label.Scope.TOOL, org_id=acme.id)
    second = _import_label("Storage", Label.Scope.TOOL, org_id=acme.id)
    flow = _import_label("Storage", Label.Scope.FLOW, org_id=acme.id)

    assert (first.name, first.org_id, first.parent_id) == ("Storage #1", acme.id, None)
    assert second.id == first.id
    assert (flow.name, flow.scope) == ("Storage", Label.Scope.FLOW)
    assert sorted(Label.objects.filter(org=acme).values_list("scope", "name")) == [
        (Label.Scope.FLOW, "Storage"),
        (Label.Scope.TOOL, "Storage #1"),
    ]
