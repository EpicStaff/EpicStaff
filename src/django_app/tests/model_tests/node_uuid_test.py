"""The stable per-node uuid: unique per graph among active rows, and never part of
the content hash."""

from uuid import uuid4

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from tests.graph_node_builders import (
    MULTIPLE_PER_GRAPH_NODE_MODELS,
    NODE_MODELS,
    create_node,
    node_fields,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("mock_telegram_service")]


def _constraint_name(model) -> str:
    return f"tables_{model._meta.model_name}_graph_uuid_unique"


@pytest.mark.parametrize("model", NODE_MODELS, ids=lambda model: model.__name__)
def test_changing_uuid_keeps_content_hash(model, graph):
    node = create_node(model, graph)
    hash_before = node.content_hash

    model._base_manager.filter(pk=node.pk).update(uuid=uuid4())
    reloaded = model._base_manager.get(pk=node.pk)

    assert reloaded.uuid != node.uuid
    assert reloaded.content_hash == hash_before


@pytest.mark.parametrize("model", MULTIPLE_PER_GRAPH_NODE_MODELS, ids=lambda model: model.__name__)
class TestUniquenessInOneGraph:
    def test_active_duplicate_raises(self, model, graph):
        node = create_node(model, graph)

        with pytest.raises(IntegrityError, match=_constraint_name(model)):
            with transaction.atomic():
                create_node(model, graph, uuid=node.uuid)

    def test_soft_deleted_duplicate_is_allowed(self, model, graph):
        node = create_node(model, graph)
        model._base_manager.filter(pk=node.pk).update(
            active=False, soft_deleted_at=timezone.now()
        )

        replacement = create_node(model, graph, uuid=node.uuid)

        assert set(model._base_manager.filter(graph=graph).values_list("uuid", flat=True)) == {
            node.uuid
        }
        assert replacement.pk != node.pk

    def test_bulk_create_sets_distinct_uuids(self, model, graph):
        created = model.objects.bulk_create(
            [model(graph=graph, **node_fields(model)) for _ in range(3)]
        )

        stored_uuids = set(model._base_manager.filter(graph=graph).values_list("uuid", flat=True))
        assert len(stored_uuids) == 3
        assert stored_uuids == {node.uuid for node in created}
