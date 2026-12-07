"""Per-config token prices on LLM configs: stored as given, non-negative, and set
together; the optional cache prices only on top of both base prices."""

import pytest
from django.db import IntegrityError, transaction

from ai_models.models import LLMConfig
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

LLM_CONFIGS = "/api/llm-configs/"


@pytest.fixture
def client(client_as, admin_acme, acme):
    api_client = client_as(admin_acme)
    api_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return api_client


def _error_message(response) -> str:
    # The global exception handler folds field errors into the "message" string.
    return response.json()["message"]


@pytest.mark.django_db
def test_llm_config_prices_round_trip(client):
    created = client.post(
        LLM_CONFIGS,
        {
            "custom_name": "priced-llm",
            "input_cost_per_token": 0.0000025,
            "output_cost_per_token": 0.00001,
        },
        format="json",
    )

    assert created.status_code == 201, created.data
    assert created.data["input_cost_per_token"] == 0.0000025
    assert created.data["output_cost_per_token"] == 0.00001
    stored = LLMConfig.objects.get(pk=created.data["id"])
    assert (stored.input_cost_per_token, stored.output_cost_per_token) == (0.0000025, 0.00001)
    fetched = client.get(f"{LLM_CONFIGS}{created.data['id']}/")
    assert fetched.data["input_cost_per_token"] == 0.0000025
    assert fetched.data["output_cost_per_token"] == 0.00001


@pytest.mark.django_db
def test_zero_prices_are_accepted(client):
    created = client.post(
        LLM_CONFIGS,
        {"custom_name": "free-llm", "input_cost_per_token": 0, "output_cost_per_token": 0},
        format="json",
    )

    assert created.status_code == 201, created.data
    assert created.data["input_cost_per_token"] == 0
    assert created.data["output_cost_per_token"] == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "prices, rejected_field",
    [
        ({"input_cost_per_token": -0.1, "output_cost_per_token": 0.1}, "input_cost_per_token"),
        ({"input_cost_per_token": "nan", "output_cost_per_token": 0.1}, "input_cost_per_token"),
    ],
    ids=["negative-input", "nan-input"],
)
def test_invalid_llm_price_is_rejected(client, prices, rejected_field):
    response = client.post(LLM_CONFIGS, {"custom_name": "bad-price", **prices}, format="json")

    assert response.status_code == 400
    assert rejected_field in _error_message(response)
    assert not LLMConfig.objects.filter(custom_name="bad-price").exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "prices, missing_field",
    [
        ({"input_cost_per_token": 0.1}, "output_cost_per_token"),
        ({"input_cost_per_token": 0.1, "output_cost_per_token": None}, "output_cost_per_token"),
    ],
    ids=["input-only", "output-explicitly-null"],
)
def test_llm_config_with_only_one_price_is_rejected(client, prices, missing_field):
    response = client.post(LLM_CONFIGS, {"custom_name": "half-priced", **prices}, format="json")

    assert response.status_code == 400
    assert missing_field in _error_message(response)
    assert not LLMConfig.objects.filter(custom_name="half-priced").exists()


@pytest.mark.django_db
def test_patch_of_one_price_keeps_the_stored_other_one(client, acme):
    config = LLMConfig.objects.create(
        custom_name="patch-price",
        org=acme,
        input_cost_per_token=0.1,
        output_cost_per_token=0.2,
    )

    response = client.patch(
        f"{LLM_CONFIGS}{config.pk}/", {"input_cost_per_token": 0.3}, format="json"
    )

    assert response.status_code == 200, response.data
    config.refresh_from_db()
    assert (config.input_cost_per_token, config.output_cost_per_token) == (0.3, 0.2)


@pytest.mark.django_db
def test_patch_that_leaves_one_price_set_is_rejected(client, acme):
    config = LLMConfig.objects.create(custom_name="patch-unpriced", org=acme)

    response = client.patch(
        f"{LLM_CONFIGS}{config.pk}/", {"input_cost_per_token": 0.3}, format="json"
    )

    assert response.status_code == 400
    assert "output_cost_per_token" in _error_message(response)
    config.refresh_from_db()
    assert config.input_cost_per_token is None


@pytest.mark.django_db
def test_patch_clearing_both_prices_is_accepted(client, acme):
    config = LLMConfig.objects.create(
        custom_name="patch-clear",
        org=acme,
        input_cost_per_token=0.1,
        output_cost_per_token=0.2,
    )

    response = client.patch(
        f"{LLM_CONFIGS}{config.pk}/",
        {"input_cost_per_token": None, "output_cost_per_token": None},
        format="json",
    )

    assert response.status_code == 200, response.data
    config.refresh_from_db()
    assert config.input_cost_per_token is None
    assert config.output_cost_per_token is None


@pytest.mark.django_db
def test_patch_of_an_unrelated_field_on_an_unpriced_config_is_accepted(client, acme):
    config = LLMConfig.objects.create(custom_name="patch-other", org=acme)

    response = client.patch(f"{LLM_CONFIGS}{config.pk}/", {"timeout": 30.0}, format="json")

    assert response.status_code == 200, response.data


@pytest.mark.django_db
def test_database_rejects_a_half_priced_llm_config(acme):
    with pytest.raises(IntegrityError), transaction.atomic():
        LLMConfig.objects.create(custom_name="orm-half-priced", org=acme, input_cost_per_token=0.1)

    assert not LLMConfig.objects.filter(custom_name="orm-half-priced").exists()


CACHE_PRICE_FIELDS = ("cache_read_cost_per_token", "cache_write_cost_per_token")


@pytest.mark.django_db
def test_cache_prices_are_stored_on_a_priced_config(client, acme):
    config = LLMConfig.objects.create(
        custom_name="cache-priced",
        org=acme,
        input_cost_per_token=0.000001,
        output_cost_per_token=0.000002,
    )

    response = client.patch(
        f"{LLM_CONFIGS}{config.pk}/",
        {"cache_read_cost_per_token": 0.0000001, "cache_write_cost_per_token": 0.00000125},
        format="json",
    )

    assert response.status_code == 200, response.data
    fetched = client.get(f"{LLM_CONFIGS}{config.pk}/").json()
    # Compared as numbers: the field may be served as a JSON number or a decimal string.
    assert {field: float(fetched.get(field) or 0) for field in CACHE_PRICE_FIELDS} == {
        "cache_read_cost_per_token": 0.0000001,
        "cache_write_cost_per_token": 0.00000125,
    }


@pytest.mark.django_db
@pytest.mark.parametrize("cache_field", CACHE_PRICE_FIELDS)
def test_cache_price_without_both_base_prices_is_rejected(client, acme, cache_field):
    config = LLMConfig.objects.create(custom_name="cache-unpriced", org=acme)

    response = client.patch(f"{LLM_CONFIGS}{config.pk}/", {cache_field: 0.0000001}, format="json")

    assert response.status_code == 400
    assert cache_field in _error_message(response)


@pytest.mark.django_db
@pytest.mark.parametrize("cache_field", CACHE_PRICE_FIELDS)
def test_negative_cache_price_is_rejected(client, acme, cache_field):
    config = LLMConfig.objects.create(
        custom_name="cache-negative",
        org=acme,
        input_cost_per_token=0.000001,
        output_cost_per_token=0.000002,
    )

    response = client.patch(f"{LLM_CONFIGS}{config.pk}/", {cache_field: -0.0000001}, format="json")

    assert response.status_code == 400
    assert cache_field in _error_message(response)
