import pytest

from rest_framework import serializers

from tables.serializers.utils.bulk_ids import BulkIdListField

# Nothing here touches the database, but the session-scoped autouse flush in
# tests/conftest.py needs the test database set up (see test_env_bool.py).
pytestmark = pytest.mark.django_db


class ItemIdsSerializer(serializers.Serializer):
    item_ids = BulkIdListField()


@pytest.mark.parametrize(
    "item_ids",
    [[7, 3, 7], list(range(1, 501))],
    ids=["order-and-repeats-kept", "exactly-500"],
)
def test_accepts_a_list_of_positive_integers(item_ids):
    serializer = ItemIdsSerializer(data={"item_ids": item_ids})

    assert serializer.is_valid(), serializer.errors
    assert serializer.validated_data["item_ids"] == item_ids


LIST_OF_IDS = "Must be a list of positive integers."


@pytest.mark.parametrize(
    "body",
    [
        {"item_ids": [True]},
        {"item_ids": ["1"]},
        {"item_ids": [1.0]},
        {"item_ids": [0]},
        {"item_ids": [None]},
        {"item_ids": "1"},
        {"item_ids": []},
        {"item_ids": list(range(1, 502))},
    ],
    ids=["bool", "numeric-string", "whole-float", "zero", "null-item", "not-a-list", "empty", "501-ids"],
)
def test_refuses_a_body_that_is_not_a_bounded_list_of_positive_ids(body):
    serializer = ItemIdsSerializer(data=body)

    assert not serializer.is_valid()
    assert list(serializer.errors) == ["item_ids"]
