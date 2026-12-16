"""LLM config token prices travel through import/export; an export made before the
price columns existed imports as null and still matches its existing config."""

from copy import deepcopy

import pytest
from rest_framework.exceptions import ValidationError

from tables.import_export.enums import EntityType
from tables.import_export.id_mapper import IDMapper
from tables.import_export.registry import entity_registry
from ai_models.models import LLMConfig
from tests.helpers import UNRESTRICTED_EXPORT_POLICY
from tests.rbac_cross_org_fixtures import beta  # noqa: F401

PRICE_FIELDS = ("input_cost_per_token", "output_cost_per_token")


@pytest.fixture
def llm_config_to_export(gpt_4o_llm, default_org):
    return LLMConfig.objects.create(
        custom_name="ImportPricedLLM", model=gpt_4o_llm, org=default_org
    )


@pytest.fixture
def strategy():
    return entity_registry.get_strategy(EntityType.LLM_CONFIG)


def _identity_mapper(export_data) -> IDMapper:
    mapper = IDMapper()
    for entity_type, entities in export_data.items():
        if isinstance(entities, list):
            for entity in entities:
                if isinstance(entity, dict) and "id" in entity:
                    mapper.map(entity_type, entity["id"], entity["id"], was_created=False)
    return mapper


def _export(export_service, config) -> tuple[dict, dict]:
    export_data = export_service.export_entities(
        EntityType.LLM_CONFIG, [config.id], policy=UNRESTRICTED_EXPORT_POLICY
    ).data
    return export_data, deepcopy(export_data[EntityType.LLM_CONFIG][0])


def _set_prices(config, value) -> None:
    for field in PRICE_FIELDS:
        setattr(config, field, value)
    config.save(update_fields=list(PRICE_FIELDS))


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("exported_price", "drop_fields", "imported_price"),
    [
        pytest.param(0.0000025, False, 0.0000025, id="priced"),
        pytest.param(None, True, None, id="pre-prices export"),
    ],
)
def test_import_creates_the_config_with_its_prices(
    export_service, default_org, strategy, llm_config_to_export,
    exported_price, drop_fields, imported_price,
):
    if exported_price is not None:
        _set_prices(llm_config_to_export, exported_price)
    export_data, config_data = _export(export_service, llm_config_to_export)
    if drop_fields:
        for field in PRICE_FIELDS:
            config_data.pop(field)

    new_config = strategy.create_entity(
        config_data, _identity_mapper(export_data), org_id=default_org.id
    )

    new_config.refresh_from_db()
    assert new_config.pk != llm_config_to_export.pk
    for field in PRICE_FIELDS:
        assert getattr(new_config, field) == imported_price


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("stored_price", "file_prices", "matches"),
    [
        pytest.param(None, "as exported", True, id="unpriced"),
        pytest.param(None, "dropped", True, id="pre-prices export"),
        pytest.param(0.0000025, "as exported", True, id="priced"),
        pytest.param(None, 0.5, False, id="different price"),
    ],
)
def test_reimport_finds_the_existing_config_only_when_prices_agree(
    export_service, default_org, strategy, llm_config_to_export,
    stored_price, file_prices, matches,
):
    if stored_price is not None:
        _set_prices(llm_config_to_export, stored_price)
    export_data, config_data = _export(export_service, llm_config_to_export)
    for field in PRICE_FIELDS:
        if file_prices == "dropped":
            config_data.pop(field)
        elif file_prices != "as exported":
            config_data[field] = file_prices

    found = strategy.find_existing(
        config_data, _identity_mapper(export_data), org_id=default_org.id
    )

    assert (found.id if found else None) == (llm_config_to_export.id if matches else None)


@pytest.mark.django_db
def test_import_with_only_one_price_is_rejected(
    export_service, default_org, strategy, llm_config_to_export
):
    export_data, config_data = _export(export_service, llm_config_to_export)
    config_data["input_cost_per_token"] = 0.1
    count_before = LLMConfig.objects.count()

    with pytest.raises(ValidationError) as error:
        strategy.create_entity(config_data, _identity_mapper(export_data), org_id=default_org.id)

    assert "output_cost_per_token" in error.value.detail
    assert LLMConfig.objects.count() == count_before


@pytest.mark.django_db
def test_cache_prices_survive_export_and_import_into_another_organization(
    export_service, strategy, llm_config_to_export, beta
):
    _set_prices(llm_config_to_export, 0.000001)
    LLMConfig.objects.filter(pk=llm_config_to_export.pk).update(
        cache_read_cost_per_token=0.0000001, cache_write_cost_per_token=0.00000125
    )
    export_data, config_data = _export(export_service, llm_config_to_export)

    imported = strategy.create_entity(config_data, _identity_mapper(export_data), org_id=beta.id)

    imported.refresh_from_db()
    assert imported.org_id == beta.id
    assert (
        float(imported.cache_read_cost_per_token),
        float(imported.cache_write_cost_per_token),
    ) == (0.0000001, 0.00000125)
