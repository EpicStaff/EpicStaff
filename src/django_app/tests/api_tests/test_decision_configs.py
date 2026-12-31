"""Decision configs are served at /api/decision-configs/, scoped to the caller's organization.

The old /api/system-one-configs/ address is gone, with no alias.
"""

from datetime import date

import pytest
from ai_models.domain.specs import ModelKind
from ai_models.models import (
    LLMConfig,
    LLMModel,
    OrganizationModelPolicy,
    Provider,
    DecisionConfig,
)
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from rbac.models import OrganizationUser
from tables.services.secrets import secret_service
from tests.ai_models_tests.factories import make_model, patch_decision_models
from tests.error_envelope import details_by_attr
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

URL = "/api/decision-configs/"


def _in_org(client, org):
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


@pytest.fixture
def admin_client(client_as, admin_acme, acme):
    return _in_org(client_as(admin_acme), acme)


@pytest.fixture
def beta_admin_client(db, django_user_model, client_as, beta, role_org_admin):
    user = django_user_model.objects.create_user(
        email="admin-beta-decision@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=beta, role=role_org_admin)
    return _in_org(client_as(user), beta)


@pytest.fixture
def acme_secret(acme):
    return secret_service.create(text="ts-key", org=acme, name="TYPESAFE_KEY")


@pytest.fixture
def acme_llm_config(acme):
    provider = Provider.objects.get_or_create(name="openai")[0]
    model = LLMModel.objects.create(name="gpt-4o", llm_provider=provider, predefined=True)
    return LLMConfig.objects.create(custom_name="acme-llm", model=model, org=acme)


def _typesafe(secret_id, **overrides):
    return {
        "custom_name": "jev",
        "provider": "typesafe",
        "model_name": "jev-1.14.0",
        "api_key_secret_id": secret_id,
        **overrides,
    }


OMIT = object()
LLM_CONFIG = object()
SECRET = object()

JEV_114 = {"provider": "typesafe", "model": "typesafe/jev-1.14.0"}
BLOCKED = "Model is not allowed in this organization."
LLM_FORBIDDEN = "LLM configurations are not allowed for decision models in this organization."
NOT_HTTP = "Must start with http:// or https://."
LLM_FIELD_UNUSED = "The LLM option does not use this field."
# LiteLLM signs a request to this address with the server's own AWS credentials.
AWS_ADDRESS = "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/decider"
BODIES = {
    "typesafe": {"model_name": "typesafe/jev-1.14.0", "api_key_secret_id": SECRET},
    "openai": {"model_name": "gpt-6-luna", "api_key_secret_id": SECRET},
    "cloudflare": {
        "model_name": "cloudflare/clef",
        "api_key_secret_id": SECRET,
        "connection": {"base_url": "https://api.cloudflare.example/ai/run"},
    },
    "azure_ai": {
        "model_name": "azure_ai/Microsoft-Decision-1",
        "api_key_secret_id": SECRET,
        "connection": {"base_url": "https://acme.azure.example"},
    },
    "strands_decider": {
        "model_name": "strands_decider/strands-decider-2B-hobson-v19",
        "connection": {"base_url": "https://decider.internal.example"},
    },
    "llm": {"llm_config": LLM_CONFIG},
}


def _body(provider, secret_id, llm_config_id, overrides=None):
    body = {"custom_name": "config", "provider": provider, **BODIES[provider], **(overrides or {})}
    links = {LLM_CONFIG: llm_config_id, SECRET: secret_id}
    return {
        key: links[value] if value in (LLM_CONFIG, SECRET) else value
        for key, value in body.items()
        if value is not OMIT
    }


@pytest.mark.django_db
@pytest.mark.parametrize("provider", ["typesafe", "strands_decider", "llm"])
def test_create_stores_the_config_in_the_active_org_and_reads_it_back(
    admin_client, acme, admin_acme, acme_secret, acme_llm_config, provider
):
    body = _body(provider, acme_secret.id, acme_llm_config.id)

    created = admin_client.post(URL, body, format="json")

    assert created.status_code == 201, created.json()
    config = DecisionConfig.objects.get(id=created.json()["id"])
    assert (config.org_id, config.created_by_id) == (acme.id, admin_acme.id)
    read = admin_client.get(f"{URL}{config.id}/").json()
    expected = {
        "model_name": None,
        "api_key_secret_id": None,
        "llm_config": None,
        "connection": {},
        **body,
        "needs_review": False,
        "review_reasons": [],
        "model_allowed": True,
    }
    assert {field: read[field] for field in expected} == expected


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("provider", "model_name", "stored"),
    [
        ("typesafe", "jev-1.14.0", ("typesafe", "typesafe/jev-1.14.0")),
        ("typesafe", "typesafe/jev-1.14.0", ("typesafe", "typesafe/jev-1.14.0")),
        ("google_ai", "gemini-decision-1", ("gemini", "gemini/gemini-decision-1")),
    ],
)
def test_names_are_saved_and_read_as_the_catalog_writes_them(
    admin_client, acme_secret, provider, model_name, stored
):
    body = {
        "custom_name": "config",
        "provider": provider,
        "model_name": model_name,
        "api_key_secret_id": acme_secret.id,
    }

    response = admin_client.post(URL, body, format="json")

    assert response.status_code == 201, response.json()
    assert (response.json()["provider"], response.json()["model_name"]) == stored
    config = DecisionConfig.objects.get(id=response.json()["id"])
    assert (config.provider, config.model_name) == stored


@pytest.mark.django_db
def test_a_row_saved_under_the_old_model_name_reads_as_the_catalog_name(
    admin_client, acme, acme_secret
):
    config = DecisionConfig.objects.create(
        custom_name="old",
        provider="typesafe",
        model_name="jev-1.14.0",
        api_key_secret=acme_secret,
        org=acme,
    )

    body = admin_client.get(f"{URL}{config.id}/").json()

    assert body["model_name"] == "typesafe/jev-1.14.0"
    assert body["review_reasons"] == []


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("provider", "overrides", "policy", "attr", "message"),
    [
        ("typesafe", {"provider": ""}, None, "provider", "Not a decision model provider."),
        # A provider of LLMs only, and one LiteLLM lists but cannot call.
        ("typesafe", {"provider": "anthropic"}, None, "provider", "Not a decision model provider."),
        ("typesafe", {"provider": "nace"}, None, "provider", "Not a decision model provider."),
        ("llm", {}, {"decision_llm_allowed": False}, "provider", LLM_FORBIDDEN),
        ("typesafe", {"model_name": None}, None, "model_name", "Pick a model."),
        ("typesafe", {"model_name": "jev-9.9.9"}, None, "model_name", "Not in the model catalog."),
        ("typesafe", {"model_name": "gpt-6-luna"}, None, "model_name", "Not in the model catalog."),
        ("openai", {"model_name": "jev-1.14.0"}, None, "model_name", "Not in the model catalog."),
        ("openai", {}, {"enabled_decision_models": [JEV_114]}, "model_name", BLOCKED),
        # A name nobody can allow: the catalog refuses it, not the organization's list.
        pytest.param(
            "typesafe",
            {"model_name": "jev-9.9.9"},
            {"enabled_decision_models": [JEV_114]},
            "model_name",
            "Not in the model catalog.",
            id="unknown-model-in-an-org-with-a-list",
        ),
        ("cloudflare", {"connection": {}}, None, "connection.base_url", "This field is required."),
        (
            "strands_decider",
            {"connection": {"base_url": AWS_ADDRESS}},
            None,
            "connection.base_url",
            NOT_HTTP,
        ),
        # A client that strips these characters would still reach the AWS address.
        *(
            pytest.param(
                "strands_decider",
                {"connection": {"base_url": f"{prefix}{AWS_ADDRESS}"}},
                None,
                "connection.base_url",
                NOT_HTTP,
                id=f"aws-address-after-{name}",
            )
            for name, prefix in {
                "space": " ",
                "tab": "\t",
                "newline": "\n",
                "control-character": "\x1f",
            }.items()
        ),
        (
            "typesafe",
            {"connection": {"base_url": "api.typesafe.ai"}},
            None,
            "connection.base_url",
            NOT_HTTP,
        ),
        (
            "typesafe",
            {"connection": {"base_url": "https://x.example/epicstaff_secret(TYPESAFE_KEY)"}},
            None,
            "connection.base_url",
            "Secret markers are only allowed in secret fields.",
        ),
        (
            "typesafe",
            {"connection": {"region": "eu"}},
            None,
            "connection.region",
            "Not supported for this provider and model.",
        ),
        ("llm", {"llm_config": OMIT}, None, "llm_config", "Pick an LLM configuration."),
        (
            "typesafe",
            {"llm_config": LLM_CONFIG},
            None,
            "llm_config",
            "This provider does not use an LLM configuration.",
        ),
        ("llm", {"model_name": "jev-1.14.0"}, None, "model_name", LLM_FIELD_UNUSED),
        ("llm", {"api_key_secret_id": SECRET}, None, "api_key_secret_id", LLM_FIELD_UNUSED),
        (
            "llm",
            {"connection": {"base_url": "https://x.example"}},
            None,
            "connection",
            LLM_FIELD_UNUSED,
        ),
    ],
)
def test_an_invalid_config_is_refused_on_its_field(
    admin_client, acme, acme_secret, acme_llm_config, provider, overrides, policy, attr, message
):
    if policy is not None:
        OrganizationModelPolicy.objects.create(org=acme, **policy)

    response = admin_client.post(
        URL, _body(provider, acme_secret.id, acme_llm_config.id, overrides), format="json"
    )

    assert response.status_code == 400, response.json()
    assert details_by_attr(response.json()).get(attr) == [message]
    assert not DecisionConfig.objects.exists()


@pytest.mark.django_db
def test_every_broken_field_is_reported_once(admin_client):
    body = {"custom_name": "config", "provider": "cloudflare"}

    response = admin_client.post(URL, body, format="json")

    assert response.status_code == 400
    assert details_by_attr(response.json()) == {
        "model_name": ["Pick a model."],
        "connection.base_url": ["This field is required."],
    }


def _stored(org, **fields):
    """A config as an import, a deleted link or a catalog update leaves it: no save check runs."""
    return DecisionConfig.objects.create(
        **{"custom_name": "stored", "provider": "typesafe", "org": org, **fields}
    )


JEV = {"model_name": "typesafe/jev-1.14.0"}
NO_KEY = "No provider key is selected."


@pytest.mark.django_db
@pytest.mark.parametrize("provider", ["typesafe", "azure_ai"])
def test_a_config_saves_without_the_key_its_provider_needs_and_needs_review(
    admin_client, acme_secret, provider
):
    with_key = _body(provider, acme_secret.id, None, {"custom_name": "with key"})
    without_key = _body(provider, None, None, {"api_key_secret_id": OMIT})
    stored = admin_client.post(URL, with_key, format="json").json()
    assert stored["needs_review"] is False

    created = admin_client.post(URL, without_key, format="json")
    cleared = admin_client.patch(
        f"{URL}{stored['id']}/", {"api_key_secret_id": None}, format="json"
    )

    assert (created.status_code, cleared.status_code) == (201, 200), (created.json(), cleared.json())
    for body in (created.json(), cleared.json()):
        assert body["api_key_secret_id"] is None
        assert body["needs_review"] is True
        assert body["review_reasons"] == [NO_KEY]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("fields", "policy", "reasons", "model_allowed"),
    [
        pytest.param(
            {**JEV, "api_key_secret": SECRET},
            {"enabled_decision_models": []},
            [BLOCKED],
            False,
            id="model-blocked",
        ),
        pytest.param(
            {"provider": "llm", "llm_config": LLM_CONFIG},
            {"decision_llm_allowed": False},
            [LLM_FORBIDDEN],
            False,
            id="llm-forbidden",
        ),
        pytest.param({"provider": ""}, None, ["No provider is selected."], True, id="no-provider"),
        pytest.param(
            {"api_key_secret": SECRET}, None, ["No model is selected."], True, id="no-model"
        ),
        pytest.param(
            {"model_name": "typesafe/jev-0.1.0", "api_key_secret": SECRET},
            None,
            ["Model left the catalog."],
            True,
            id="model-left-the-catalog",
        ),
        pytest.param(
            {"model_name": "typesafe/jev-0.1.0", "api_key_secret": SECRET},
            {"enabled_decision_models": [JEV_114]},
            [BLOCKED, "Model left the catalog."],
            False,
            id="model-left-the-catalog-of-a-limited-organization",
        ),
        # It has no model and no key either, but only the provider is worth fixing first.
        pytest.param(
            {"provider": "gone"},
            None,
            ["Provider left the catalog."],
            True,
            id="provider-left-the-catalog",
        ),
        pytest.param(JEV, None, [NO_KEY], True, id="no-key"),
        pytest.param(
            {"provider": "cloudflare", "model_name": "cloudflare/clef", "api_key_secret": SECRET},
            None,
            ["base_url: This field is required."],
            True,
            id="no-base-url",
        ),
        pytest.param(
            {**JEV, "api_key_secret": SECRET, "connection": {"base_url": AWS_ADDRESS}},
            None,
            [f"base_url: {NOT_HTTP}"],
            True,
            id="base-url-is-not-http",
        ),
        pytest.param(
            {"provider": "llm"},
            None,
            ["No LLM configuration is linked."],
            True,
            id="llm-config-deleted",
        ),
        pytest.param(
            {"provider": "cloudflare"},
            None,
            ["No model is selected.", NO_KEY, "base_url: This field is required."],
            True,
            id="several-in-order",
        ),
    ],
)
def test_a_broken_config_lists_its_review_reasons(
    admin_client, acme, acme_secret, acme_llm_config, fields, policy, reasons, model_allowed
):
    if policy is not None:
        OrganizationModelPolicy.objects.create(org=acme, **policy)
    links = {SECRET: acme_secret, LLM_CONFIG: acme_llm_config}
    config = _stored(
        acme,
        **{
            name: links[value] if value in (SECRET, LLM_CONFIG) else value
            for name, value in fields.items()
        },
    )

    body = admin_client.get(f"{URL}{config.id}/").json()

    assert body["review_reasons"] == reasons
    assert body["needs_review"] is True
    assert body["model_allowed"] is model_allowed


@pytest.mark.django_db
def test_a_deprecated_model_needs_review(monkeypatch, admin_client, acme, acme_secret):
    patch_decision_models(
        monkeypatch,
        "typesafe",
        make_model(
            name="typesafe/jev-1.14.0",
            provider="typesafe",
            kind=ModelKind.DECISION,
            deprecation_date=date(2020, 1, 1),
        ),
    )
    config = _stored(acme, **JEV, api_key_secret=acme_secret)

    body = admin_client.get(f"{URL}{config.id}/").json()

    assert body["review_reasons"] == ["Deprecated model."]


@pytest.mark.django_db
def test_a_key_in_the_recycle_bin_needs_review_until_it_is_restored(
    admin_client, acme, acme_secret
):
    config = _stored(acme, **JEV, api_key_secret=acme_secret)
    url = f"{URL}{config.id}/"
    assert admin_client.delete(f"/api/secrets/{acme_secret.id}/").status_code in (200, 204)

    binned = admin_client.get(url).json()
    # A save that keeps the binned key is accepted, also when it changes another field.
    resaved = admin_client.patch(url, {"model_name": "typesafe/jev-1.13.0"}, format="json")
    assert admin_client.post(f"/api/secrets/{acme_secret.id}/restore/").status_code == 200
    restored = admin_client.get(url).json()

    assert binned["review_reasons"] == ["The provider key is in the recycle bin."]
    assert resaved.status_code == 200, resaved.json()
    assert restored["review_reasons"] == []


@pytest.mark.django_db
def test_a_linked_llm_config_passes_its_reasons_on(admin_client, acme, acme_llm_config):
    # gpt-4o's temperature ends at 2 in the committed catalog.
    acme_llm_config.parameters = {"temperature": 5}
    acme_llm_config.save()
    config = _stored(acme, provider="llm", llm_config=acme_llm_config)
    [llm_reason] = admin_client.get(f"/api/llm-configs/{acme_llm_config.id}/").json()[
        "review_reasons"
    ]

    body = admin_client.get(f"{URL}{config.id}/").json()

    assert body["review_reasons"] == [f'Linked LLM configuration "acme-llm": {llm_reason}']


@pytest.mark.django_db
def test_a_binned_linked_llm_config_is_a_review_reason(admin_client, acme, acme_llm_config):
    config = _stored(acme, provider="llm", llm_config=acme_llm_config)
    assert admin_client.delete(f"/api/llm-configs/{acme_llm_config.id}/").status_code == 204

    body = admin_client.get(f"{URL}{config.id}/").json()

    assert body["needs_review"] is True
    assert body["review_reasons"] == [
        'Linked LLM configuration "acme-llm": It is in the recycle bin.'
    ]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("fields", "resent"),
    [
        pytest.param({"model_name": "typesafe/jev-0.1.0"}, {}, id="model-left-and-no-key"),
        pytest.param({"provider": ""}, {}, id="no-provider"),
        pytest.param({"provider": "llm"}, {}, id="llm-config-deleted"),
        # Both names are one model, so the missing base URL is not asked for.
        pytest.param(
            {"provider": "cloudflare", "model_name": "clef"},
            {"model_name": "cloudflare/clef"},
            id="no-base-url-and-the-catalog-name-resent-over-the-old-one",
        ),
    ],
)
def test_a_config_that_only_needs_review_can_be_renamed(admin_client, acme, fields, resent):
    config = _stored(acme, **fields)

    response = admin_client.patch(
        f"{URL}{config.id}/", {"custom_name": "renamed", **resent}, format="json"
    )

    assert response.status_code == 200, response.json()
    config.refresh_from_db()
    assert config.custom_name == "renamed"


@pytest.mark.django_db
def test_a_blocked_config_cannot_be_renamed_until_its_model_changes(
    admin_client, acme, acme_secret
):
    OrganizationModelPolicy.objects.create(org=acme, enabled_decision_models=[JEV_114])
    config = _stored(acme, model_name="typesafe/jev-1.13.0", api_key_secret=acme_secret)
    url = f"{URL}{config.id}/"

    refused = admin_client.patch(url, {"custom_name": "renamed"}, format="json")
    moved = admin_client.patch(
        url, {"custom_name": "renamed", "model_name": "typesafe/jev-1.14.0"}, format="json"
    )

    assert refused.status_code == 400, refused.json()
    assert details_by_attr(refused.json()) == {"model_name": [BLOCKED]}
    assert moved.status_code == 200, moved.json()
    assert (moved.json()["custom_name"], moved.json()["model_allowed"]) == ("renamed", True)


@pytest.mark.django_db
def test_an_llm_backed_config_cannot_be_renamed_while_the_llm_option_is_forbidden(
    admin_client, acme, acme_llm_config
):
    OrganizationModelPolicy.objects.create(org=acme, decision_llm_allowed=False)
    config = _stored(acme, provider="llm", llm_config=acme_llm_config)

    response = admin_client.patch(
        f"{URL}{config.id}/", {"custom_name": "renamed"}, format="json"
    )

    assert response.status_code == 400, response.json()
    assert details_by_attr(response.json()) == {"provider": [LLM_FORBIDDEN]}


@pytest.mark.django_db
def test_typesafe_config_still_updates(admin_client, acme_secret):
    created = admin_client.post(URL, _typesafe(acme_secret.id), format="json").json()
    response = admin_client.patch(f"{URL}{created['id']}/", {"custom_name": "renamed"}, format="json")
    assert response.status_code == 200, response.json()
    assert response.json()["custom_name"] == "renamed"


@pytest.mark.django_db
def test_openai_config_with_llm_config_is_refused_by_the_database(acme, acme_llm_config):
    with pytest.raises(IntegrityError), transaction.atomic():
        DecisionConfig.objects.create(
            custom_name="luna", provider="openai", llm_config=acme_llm_config, org=acme
        )


@pytest.mark.django_db
def test_listing_more_configs_takes_no_more_queries(admin_client, acme, admin_acme, acme_secret):
    OrganizationModelPolicy.objects.create(
        org=acme, enabled_llm_models=[], enabled_decision_models=[JEV_114]
    )

    def add_pair(number):
        provider = Provider.objects.create(name=f"provider-{number}")
        model = LLMModel.objects.create(name=f"llm-{number}", llm_provider=provider, org=acme)
        llm_config = LLMConfig.objects.create(custom_name=f"llm-{number}", model=model, org=acme)
        _stored(
            acme,
            custom_name=f"llm-decision-{number}",
            provider="llm",
            llm_config=llm_config,
            created_by=admin_acme,
        )
        _stored(
            acme,
            **JEV,
            custom_name=f"jev-{number}",
            api_key_secret=acme_secret,
            created_by=admin_acme,
        )

    def listed():
        with CaptureQueriesContext(connection) as queries:
            response = admin_client.get(URL)
        assert response.status_code == 200, response.json()
        return response.json()["count"], len(queries)

    add_pair(1)
    listed()  # Fills the process-wide caches, which only the first request pays for.
    two, queries_for_two = listed()
    add_pair(2)
    add_pair(3)
    six, queries_for_six = listed()

    assert (two, six) == (2, 6)
    assert queries_for_six == queries_for_two


@pytest.mark.django_db
def test_llm_config_of_another_org_is_refused(admin_client, beta):
    theirs = LLMConfig.objects.create(custom_name="b-llm", org=beta)
    body = {"custom_name": "x", "provider": "llm", "llm_config": theirs.id}
    response = admin_client.post(URL, body, format="json")
    assert response.status_code == 400
    assert "llm_config" in str(response.json())


@pytest.mark.django_db
def test_secret_of_another_org_is_refused(admin_client, beta):
    theirs = secret_service.create(text="b-key", org=beta, name="B_KEY")
    response = admin_client.post(URL, _typesafe(theirs.id), format="json")
    assert response.status_code == 400
    assert "api_key_secret_id" in str(response.json())


@pytest.mark.django_db
def test_duplicate_name_is_refused_in_the_same_org_only(admin_client, acme, beta, acme_secret):
    DecisionConfig.objects.create(custom_name="jev", provider="llm", org=beta)
    assert admin_client.post(URL, _typesafe(acme_secret.id), format="json").status_code == 201
    assert admin_client.post(URL, _typesafe(acme_secret.id), format="json").status_code == 400


@pytest.mark.django_db
def test_deleting_the_llm_config_keeps_the_config_and_its_link(
    admin_client, acme, acme_llm_config
):
    config = DecisionConfig.objects.create(
        custom_name="llm-decision", provider="llm", llm_config=acme_llm_config, org=acme
    )
    assert admin_client.delete(f"/api/llm-configs/{acme_llm_config.id}/").status_code == 204
    config.refresh_from_db()
    assert config.llm_config_id == acme_llm_config.id


@pytest.mark.django_db
def test_switching_provider_with_old_fields_is_refused(admin_client, acme_secret, acme_llm_config):
    created = admin_client.post(URL, _typesafe(acme_secret.id), format="json").json()
    response = admin_client.patch(
        f"{URL}{created['id']}/",
        {"provider": "llm", "llm_config": acme_llm_config.id},
        format="json",
    )
    assert response.status_code == 400
    body = str(response.json())
    assert "model_name" in body
    assert "api_key_secret_id" in body


def _create_llm_backed(client, org, name):
    provider = Provider.objects.get_or_create(name="openai")[0]
    model = LLMModel.objects.get_or_create(
        name="gpt-4o", llm_provider=provider, defaults={"predefined": True}
    )[0]
    llm_config = LLMConfig.objects.create(custom_name=f"{name}-llm", model=model, org=org)
    response = client.post(
        URL,
        {"custom_name": name, "provider": "llm", "llm_config": llm_config.id},
        format="json",
    )
    assert response.status_code == 201, (response.status_code, response.content[:120])
    return response.json()


def _listed_names(client):
    response = client.get(URL)
    assert response.status_code == 200, response.content
    return [config["custom_name"] for config in response.json()["results"]]


@pytest.mark.django_db
def test_a_config_created_in_an_org_is_listed_there_only(
    admin_client, beta_admin_client, acme, beta
):
    _create_llm_backed(admin_client, acme, "acme-judge")
    _create_llm_backed(beta_admin_client, beta, "beta-judge")

    assert _listed_names(admin_client) == ["acme-judge"]
    assert _listed_names(beta_admin_client) == ["beta-judge"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("method", "body"),
    [("get", None), ("patch", {"custom_name": "taken-over"}), ("delete", None)],
)
def test_another_orgs_config_is_404_and_left_as_it_was(
    admin_client, beta_admin_client, beta, method, body
):
    theirs = _create_llm_backed(beta_admin_client, beta, "beta-judge")

    response = getattr(admin_client, method)(f"{URL}{theirs['id']}/", body, format="json")

    assert response.status_code == 404, response.content
    assert _listed_names(beta_admin_client) == ["beta-judge"]


@pytest.mark.django_db
def test_the_old_address_is_gone(admin_client):
    assert admin_client.get("/api/system-one-configs/").status_code == 404
