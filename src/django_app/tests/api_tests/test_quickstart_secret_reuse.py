"""Quickstart creates ONE Secret per run, shared by every config in the bundle,
and lets the caller reuse a Secret they already own instead of minting another.

Regression target: before this, every config in a bundle got its own Secret row
holding an identical copy of the key — four rows per openai run, growing
unbounded across runs, because _attach_api_key_secret ran once per config.
"""

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from tables.models import Secret
from ai_models.domain.specs import ModelKind
from ai_models.models import (
    EmbeddingConfig,
    EmbeddingModel,
    LLMConfig,
    LLMModel,
    OrganizationModelPolicy,
    Provider,
    DecisionConfig,
)
from ai_models.services.catalog_model_resolver import CatalogModelResolver
from realtime.models import OpenAIRealtimeConfig
from rbac.models import Organization, OrganizationUser, Role
from rbac.models.enums import BuiltInRole
from tables.services.quickstart_service import QuickstartService
from tables.services.secrets import secret_encryption, secret_service
from tests.ai_models_tests.factories import make_model, patch_decision_models
from tests.error_envelope import error_codes, error_text


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Org QuickstartReuse")


@pytest.fixture
def other_org(db):
    return Organization.objects.create(name="Org QuickstartReuse Other")


@pytest.fixture
def client_a(db, django_user_model, org):
    """The project's `auth_client` fixture is inert under tests/settings.py
    (DEFAULT_AUTHENTICATION_CLASSES is cleared), so build the client directly."""
    role = Role.objects.get(
        name=BuiltInRole.ORG_ADMIN, is_built_in=True, org__isnull=True
    )
    user = django_user_model.objects.create_user(
        email="admin_quickstart_reuse@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org, role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


@pytest.fixture
def quickstart_url():
    return reverse("quickstart")


@pytest.fixture
def openai_seeded(db):
    """Quickstart resolves its models among the provider's built-in rows.
    Mirrors `openai_provider_seeded` in quickstart_test.py."""
    provider = Provider.objects.create(name="openai")
    LLMModel.objects.get_or_create(name="gpt-6-luna", llm_provider=provider)
    EmbeddingModel.objects.get_or_create(
        name="text-embedding-3-small", embedding_provider=provider
    )
    return provider


@pytest.mark.django_db
def test_cold_start_creates_one_secret_shared_by_the_whole_bundle(
    client_a, org, openai_seeded, quickstart_url
):
    resp = client_a.post(
        quickstart_url,
        {"provider": "openai", "api_key": "sk-cold-start"},
        format="json",
    )
    assert resp.status_code == 200, resp.content

    secrets = Secret.objects.filter(org=org)
    assert secrets.count() == 1, "one Secret per run, not one per config"
    secret = secrets.get()

    name = "quickstart_openai"
    assert LLMConfig.objects.get(custom_name=name).api_key_secret_id == secret.id
    assert EmbeddingConfig.objects.get(custom_name=name).api_key_secret_id == secret.id
    realtime = OpenAIRealtimeConfig.objects.get(custom_name=name)
    assert realtime.api_key_secret_id == secret.id
    assert realtime.transcription_api_key_secret_id == secret.id
    assert DecisionConfig.objects.get(custom_name=name).api_key_secret_id == secret.id
    assert secret_encryption.decrypt(encryptedtext=secret.value) == "sk-cold-start"


@pytest.mark.django_db
def test_second_run_gets_its_own_bundle_named_secret(
    client_a, org, openai_seeded, quickstart_url
):
    client_a.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-1"}, format="json"
    )
    client_a.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-2"}, format="json"
    )

    # Two runs, two secrets — it was eight before this change.
    assert Secret.objects.filter(org=org).count() == 2
    assert set(Secret.objects.filter(org=org).values_list("name", flat=True)) == {
        "quickstart-openai-api-key",
        "quickstart-openai-1-api-key",
    }


@pytest.mark.django_db
def test_reuse_by_id_creates_no_new_secret(
    client_a, org, openai_seeded, quickstart_url
):
    existing = secret_service.create(text="sk-mine", org=org, name="my-openai-key")

    resp = client_a.post(
        quickstart_url,
        {"provider": "openai", "api_key_secret_id": existing.id},
        format="json",
    )
    assert resp.status_code == 200, resp.content

    assert Secret.objects.filter(org=org).count() == 1, "reuse must create nothing"

    name = "quickstart_openai"
    for model in (LLMConfig, EmbeddingConfig, OpenAIRealtimeConfig, DecisionConfig):
        assert model.objects.get(custom_name=name).api_key_secret_id == existing.id
    assert (
        OpenAIRealtimeConfig.objects.get(custom_name=name).transcription_api_key_secret_id
        == existing.id
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "credentials",
    [
        {"api_key": "sk-plain", "api_key_secret_id": "existing"},
        {},
        # "" must not slip past the exactly-one-of check as "no api_key".
        {"api_key": ""},
    ],
    ids=["both", "neither", "blank-api-key"],
)
def test_quickstart_needs_exactly_one_credential_form(
    client_a, org, openai_seeded, quickstart_url, credentials
):
    existing = secret_service.create(text="sk-mine", org=org, name="my-openai-key")
    if credentials.get("api_key_secret_id") == "existing":
        credentials = {**credentials, "api_key_secret_id": existing.id}

    resp = client_a.post(quickstart_url, {"provider": "openai", **credentials}, format="json")

    assert resp.status_code == 400, resp.content
    assert not LLMConfig.objects.filter(custom_name="quickstart_openai").exists()
    assert Secret.objects.filter(org=org).count() == 1


@pytest.mark.django_db
def test_foreign_org_secret_is_refused_like_a_nonexistent_id(
    client_a, org, other_org, openai_seeded, quickstart_url
):
    """Existence in another org must not be revealed: the rejection for a foreign
    secret is indistinguishable from one for an id that does not exist."""
    foreign = secret_service.create(text="sk-theirs", org=other_org, name="their-key")
    missing_id = foreign.pk + 1000

    foreign_response = client_a.post(
        quickstart_url,
        {"provider": "openai", "api_key_secret_id": foreign.id},
        format="json",
    )
    missing_response = client_a.post(
        quickstart_url,
        {"provider": "openai", "api_key_secret_id": missing_id},
        format="json",
    )

    assert foreign_response.status_code == missing_response.status_code == 400
    assert "does not exist" in str(foreign_response.data)

    def without_digits(detail):
        return "".join(ch for ch in str(detail) if not ch.isdigit())

    assert without_digits(foreign_response.data) == without_digits(missing_response.data)
    assert not LLMConfig.objects.filter(custom_name="quickstart_openai").exists()
    assert not Secret.objects.filter(org=org).exists()


# ---- which model the bundle secret is attached to ----
#
# A model row holds no endpoint, so whichever row quickstart picks, its configs send the
# bundle secret to the provider's own endpoint.

OPENAI_LLM_MODEL_NAME = "gpt-6-luna"
OPENAI_EMBEDDING_MODEL_NAME = "text-embedding-3-small"

MODEL_KINDS = [
    pytest.param(
        LLMModel, "llm_provider", OPENAI_LLM_MODEL_NAME, LLMConfig, id="llm"
    ),
    pytest.param(
        EmbeddingModel,
        "embedding_provider",
        OPENAI_EMBEDDING_MODEL_NAME,
        EmbeddingConfig,
        id="embedding",
    ),
]


def _seed_built_in_models_except(provider, skipped_model_class):
    """Seed the openai catalog models, leaving out the one under test."""
    if skipped_model_class is not LLMModel:
        LLMModel.objects.create(name=OPENAI_LLM_MODEL_NAME, llm_provider=provider)
    if skipped_model_class is not EmbeddingModel:
        EmbeddingModel.objects.create(
            name=OPENAI_EMBEDDING_MODEL_NAME, embedding_provider=provider
        )


@pytest.mark.django_db
@pytest.mark.parametrize("model_class, provider_field, model_name, config_class", MODEL_KINDS)
def test_quickstart_prefers_built_in_model_over_custom_with_same_name(
    client_a, org, openai_seeded, quickstart_url,
    model_class, provider_field, model_name, config_class,
):
    built_in = model_class.objects.get(name=model_name, org__isnull=True)
    model_class.objects.create(
        name=model_name, org=org, is_custom=True, **{provider_field: openai_seeded}
    )

    resp = client_a.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-cold-start"}, format="json"
    )

    assert resp.status_code == 200, resp.content
    assert config_class.objects.get(custom_name="quickstart_openai").model_id == built_in.id


@pytest.mark.django_db
@pytest.mark.parametrize("model_class, provider_field, model_name, config_class", MODEL_KINDS)
def test_quickstart_uses_the_org_s_own_model_when_no_built_in_and_sends_to_the_provider(
    client_a, org, quickstart_url, model_class, provider_field, model_name, config_class,
):
    provider = Provider.objects.create(name="openai")
    _seed_built_in_models_except(provider, model_class)
    own_model = model_class.objects.create(
        name=model_name, org=org, is_custom=True, **{provider_field: provider}
    )

    resp = client_a.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-cold-start"}, format="json"
    )

    assert resp.status_code == 200, resp.content
    config = config_class.objects.get(custom_name="quickstart_openai")
    assert (config.model_id, config.connection) == (own_model.id, {})
    assert model_class.objects.filter(name=model_name).count() == 1


def _change_row_after_resolving(monkeypatch, own_model, *, changed_tries):
    """Make a concurrent rename land between `resolve` and the row lock on the first tries.

    The rename swaps the bare and the provider-prefixed name, two forms of the same catalog
    model, so the next try finds the row again. Returns the resolves of the row's kind; the
    first one is the policy check before the transaction and is left alone.
    """
    model_class, bare_name = type(own_model), own_model.name
    resolve = CatalogModelResolver.resolve
    resolves = []

    def resolve_then_rename(self, *args, **kwargs):
        resolved = resolve(self, *args, **kwargs)
        if isinstance(resolved, model_class):
            resolves.append(resolved.pk)
            if 1 < len(resolves) <= 1 + changed_tries:
                other_name = f"openai/{bare_name}" if resolved.name == bare_name else bare_name
                model_class.objects.filter(pk=own_model.pk).update(name=other_name)
        return resolved

    monkeypatch.setattr(CatalogModelResolver, "resolve", resolve_then_rename)
    return resolves


def _give_up_saving_new_row(monkeypatch, model_class):
    """Make `save_if_new` give up on every new row of the kind; returns the kind's resolves."""
    resolve, save_if_new = CatalogModelResolver.resolve, CatalogModelResolver.save_if_new
    resolves = []

    def counting_resolve(self, *args, **kwargs):
        resolved = resolve(self, *args, **kwargs)
        if isinstance(resolved, model_class):
            resolves.append(resolved.pk)
        return resolved

    def give_up(self, model):
        if isinstance(model, model_class) and model.pk is None:
            raise model_class.DoesNotExist("changed twice while it was being saved")
        return save_if_new(self, model)

    monkeypatch.setattr(CatalogModelResolver, "resolve", counting_resolve)
    monkeypatch.setattr(CatalogModelResolver, "save_if_new", give_up)
    return resolves


@pytest.mark.django_db
@pytest.mark.parametrize("has_own_row", [True, False], ids=["own-row-changes", "new-row-not-saved"])
@pytest.mark.parametrize("model_class, provider_field, model_name, config_class", MODEL_KINDS)
def test_quickstart_refuses_with_a_conflict_when_its_model_changes_on_every_try(
    client_a, org, quickstart_url, monkeypatch,
    model_class, provider_field, model_name, config_class, has_own_row,
):
    provider = Provider.objects.create(name="openai")
    _seed_built_in_models_except(provider, model_class)
    if has_own_row:
        own_model = model_class.objects.create(
            name=model_name, org=org, is_custom=True, **{provider_field: provider}
        )
        resolves = _change_row_after_resolving(monkeypatch, own_model, changed_tries=1000)
    else:
        resolves = _give_up_saving_new_row(monkeypatch, model_class)
    models_before = list(model_class.objects.values_list("pk", "name"))

    resp = client_a.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-cold-start"}, format="json"
    )

    assert resp.status_code == 409, resp.content
    assert error_codes(resp.data) == ["quickstart_conflict"]
    assert error_text(resp.data) == (
        f"The model '{model_name}' was changed while quickstart was running. Try again."
    )
    # The policy check resolves once before the transaction, then three tries.
    assert len(resolves) == 1 + 3
    assert list(model_class.objects.values_list("pk", "name")) == models_before
    for created_class in (Secret, LLMConfig, EmbeddingConfig, OpenAIRealtimeConfig, DecisionConfig):
        assert not created_class.objects.filter(org=org).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("model_class, provider_field, model_name, config_class", MODEL_KINDS)
def test_quickstart_succeeds_when_its_model_stops_changing_on_the_third_try(
    client_a, org, quickstart_url, monkeypatch,
    model_class, provider_field, model_name, config_class,
):
    provider = Provider.objects.create(name="openai")
    _seed_built_in_models_except(provider, model_class)
    own_model = model_class.objects.create(
        name=model_name, org=org, is_custom=True, **{provider_field: provider}
    )
    resolves = _change_row_after_resolving(monkeypatch, own_model, changed_tries=2)

    resp = client_a.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-cold-start"}, format="json"
    )

    assert resp.status_code == 200, resp.content
    assert len(resolves) == 1 + 3
    model = config_class.objects.get(custom_name="quickstart_openai").model
    assert (model.pk, model.name) == (own_model.pk, model_name)


def _openai_decision_model(name, *, recommended):
    return make_model(
        name=name, provider="openai", kind=ModelKind.DECISION, recommended=recommended
    )


@pytest.mark.django_db
def test_quickstart_takes_the_recommended_openai_decision_model_of_the_catalog(
    monkeypatch, client_a, openai_seeded, quickstart_url
):
    patch_decision_models(
        monkeypatch,
        "openai",
        _openai_decision_model("gpt-6-luna", recommended=False),
        _openai_decision_model("gpt-7-decider", recommended=True),
    )

    resp = client_a.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-cold-start"}, format="json"
    )

    assert resp.status_code == 200, resp.content
    config = DecisionConfig.objects.get(custom_name="quickstart_openai")
    assert (config.provider, config.model_name) == ("openai", "gpt-7-decider")


@pytest.mark.django_db
@pytest.mark.parametrize("blocked", [True, False], ids=["blocked-by-the-org", "none-recommended"])
def test_quickstart_succeeds_without_a_decision_config_when_no_model_can_be_taken(
    monkeypatch, client_a, org, openai_seeded, quickstart_url, blocked
):
    if blocked:
        OrganizationModelPolicy.objects.create(org=org, enabled_decision_models=[])
    else:
        patch_decision_models(
            monkeypatch, "openai", _openai_decision_model("gpt-6-luna", recommended=False)
        )

    resp = client_a.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-cold-start"}, format="json"
    )

    assert resp.status_code == 200, resp.content
    assert LLMConfig.objects.filter(org=org, custom_name="quickstart_openai").exists()
    assert not DecisionConfig.objects.filter(org=org).exists()


@pytest.mark.django_db
def test_quickstart_unsupported_provider_returns_its_reason(
    client_a, org, quickstart_url
):
    # The provider exists, so the serializer accepts it, but quickstart has no
    # model defaults for it: a refusal the user can act on, returned as written.
    Provider.objects.create(name="anthropic")

    resp = client_a.post(
        quickstart_url, {"provider": "anthropic", "api_key": "sk-cold-start"}, format="json"
    )

    assert resp.status_code == 400, resp.content
    assert error_codes(resp.data) == ["quickstart_refused"]
    assert "anthropic" in error_text(resp.data)
    assert not Secret.objects.filter(org=org).exists()


@pytest.mark.django_db
def test_quickstart_unexpected_error_does_not_leak_exception_text(
    client_a, org, openai_seeded, quickstart_url, monkeypatch
):
    # Fails after the secret and every config are written, so the rollback is
    # observable too.
    def fail_with_internal_detail(*args, **kwargs):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(QuickstartService, "_apply_quickstart_tag", fail_with_internal_detail)

    resp = client_a.post(
        quickstart_url, {"provider": "openai", "api_key": "sk-cold-start"}, format="json"
    )

    assert resp.status_code == 500, resp.content
    assert b"secret internal detail" not in resp.content
    assert not Secret.objects.filter(org=org).exists()
    assert not LLMConfig.objects.filter(org=org).exists()
    assert not EmbeddingConfig.objects.filter(org=org).exists()
    assert not OpenAIRealtimeConfig.objects.filter(org=org).exists()
