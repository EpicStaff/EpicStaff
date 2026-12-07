from ai_models.domain.catalog import Catalog

from tests.ai_models_tests.factories import make_catalog, make_thinking_catalog


def test_catalog_round_trips_through_json():
    catalog = make_catalog()

    assert Catalog.from_json(catalog.to_json()) == catalog


def test_default_thinking_round_trips_through_json():
    catalog = make_thinking_catalog()

    assert Catalog.from_json(catalog.to_json()) == catalog
