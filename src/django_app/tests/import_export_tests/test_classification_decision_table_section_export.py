"""Regression: `section` in exported condition_groups serializes as a string UUID (or null),
not a raw uuid.UUID object that breaks the JSON export file."""

import json

import pytest

from tables.import_export.enums import EntityType
from tests.helpers import UNRESTRICTED_EXPORT_POLICY


@pytest.mark.django_db
@pytest.mark.parametrize("with_section", [True, False], ids=["section", "no-section"])
def test_section_field_serializes_as_string_or_null(
    default_org, export_service, cdt_condition_group_factory, with_section
):
    _, cdt_node, section, _ = cdt_condition_group_factory(default_org, with_section=with_section)

    export_data = export_service.export_entities(
        EntityType.CLASSIFICATION_DECISION_TABLE_NODE,
        [cdt_node.id],
        policy=UNRESTRICTED_EXPORT_POLICY,
    ).data
    parsed = json.loads(json.dumps(export_data))
    exported_cdt = next(
        node
        for node in parsed[EntityType.CLASSIFICATION_DECISION_TABLE_NODE]
        if node["id"] == cdt_node.id
    )

    expected = str(section.id) if with_section else None
    assert exported_cdt["condition_groups"][0]["section"] == expected
