import pytest

from ai_models.domain.catalog import Catalog
from ai_models.management.commands import upload_models
from ai_models.models import EmbeddingModel, LLMModel, LLMModelFavorite, Provider
from ai_models.repository import CatalogRepository
from tables.models.llm_models import RealtimeModel, RealtimeTranscriptionModel
from rbac.models import Organization


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Org A")


@pytest.mark.django_db
@pytest.mark.parametrize("model_cls", [RealtimeModel, RealtimeTranscriptionModel])
def test_seeding_survives_and_never_adopts_an_org_row_named_like_a_builtin(org, model_cls):
    upload_models.Command().handle()
    provider = Provider.objects.get(name="openai")
    # Read the name from what was just seeded, so the collision is real whatever the catalog holds.
    collision_name = (
        model_cls.objects.filter(provider=provider, is_custom=False, org__isnull=True)
        .values_list("name", flat=True)
        .first()
    )
    assert collision_name, "upload_models must seed at least one built-in openai row"
    org_row = model_cls.objects.create(
        name=collision_name, provider=provider, org=org, is_custom=True
    )

    upload_models.Command().handle()

    org_row.refresh_from_db()
    assert (org_row.org_id, org_row.is_custom) == (org.id, True)
    assert (
        model_cls.objects.filter(name=collision_name, provider=provider, org__isnull=True).count()
        == 1
    )


@pytest.mark.django_db
def test_reseeding_keeps_a_catalog_model_and_its_favorites(django_user_model):
    """Favorites point at a catalog row by id, so a re-run must update the row in place."""
    upload_models.Command().handle()
    catalog_model = LLMModel.objects.filter(org__isnull=True, predefined=True).order_by("pk").first()
    assert catalog_model, "upload_models must seed at least one catalog LLM model"
    user = django_user_model.objects.create_user(
        email="favorite-reseed@example.com", password="StrongPass123!"
    )
    LLMModelFavorite.objects.create(user=user, llm_model=catalog_model)

    upload_models.Command().handle()

    assert LLMModel.objects.filter(
        pk=catalog_model.pk, name=catalog_model.name, org__isnull=True
    ).exists()
    assert LLMModelFavorite.objects.filter(user=user, llm_model_id=catalog_model.pk).exists()


@pytest.mark.django_db
def test_prune_never_deletes_an_org_row(org):
    """Seeding hides catalog rows that left the catalog. It must not reach rows
    an organization owns, whatever their flags."""
    upload_models.Command().handle()
    provider = Provider.objects.get(name="openai")

    keep = LLMModel.objects.create(
        name="not-in-any-json",
        llm_provider=provider,
        org=org,
        is_custom=True,
        predefined=True,
    )
    keep_emb = EmbeddingModel.objects.create(
        name="not-in-any-json-emb",
        embedding_provider=provider,
        org=org,
        is_custom=True,
        predefined=True,
    )

    upload_models.Command().handle()

    assert LLMModel.objects.filter(id=keep.id).exists()
    assert EmbeddingModel.objects.filter(id=keep_emb.id).exists()


@pytest.mark.django_db
def test_realtime_prune_matches_provider_name_pairs(org):
    """The prune's single exclude() ANDs its two __in lists into a cross-product
    rather than matching (provider, name) pairs, so a stale built-in survives
    whenever its name appears under another provider."""
    upload_models.Command().handle()

    gemini = Provider.objects.get(name="gemini")
    stale = RealtimeModel.objects.create(
        # a test model name under a different provider — not a valid pair
        name="test-realtime-model-stale",
        provider=gemini,
        is_custom=False,
    )

    upload_models.Command().handle()

    assert not RealtimeModel.objects.filter(id=stale.id).exists()


# ---- an empty/unreadable catalog file must never wipe the catalog ----


@pytest.mark.django_db
@pytest.mark.parametrize(
    "uploader_name,model_cls",
    [
        ("upload_realtime_agent_models", RealtimeModel),
        ("upload_realtime_transcription_models", RealtimeTranscriptionModel),
    ],
)
def test_an_empty_catalog_file_prunes_nothing(monkeypatch, uploader_name, model_cls):
    """`exclude(pk__in=[])` matches nothing, so NOT(nothing) is everything — an
    empty JSON would otherwise delete the whole shared catalog, cascading into
    every tenant's configs via LLMConfig.model."""
    upload_models.Command().handle()
    before = model_cls.objects.filter(org__isnull=True).count()
    assert before > 0, "seeding produced no catalog rows to protect"

    monkeypatch.setattr(upload_models, "load_json_from_file", lambda path: {})
    getattr(upload_models, uploader_name)()

    assert model_cls.objects.filter(org__isnull=True).count() == before


@pytest.mark.django_db
@pytest.mark.parametrize(
    "uploader_name,model_cls",
    [("upload_llm_models", LLMModel), ("upload_embedding_models", EmbeddingModel)],
)
def test_an_empty_model_catalog_hides_nothing(monkeypatch, uploader_name, model_cls):
    """Hiding every built-in the catalog does not list must not hide them all when the
    catalog is empty."""
    upload_models.Command().handle()
    before = model_cls.objects.filter(org__isnull=True, is_visible=True).count()
    assert before > 0, "seeding produced no catalog rows to protect"

    empty = CatalogRepository(
        Catalog(litellm_version="0", parameters={}, providers={}, models={})
    )
    monkeypatch.setattr(CatalogRepository, "default", classmethod(lambda cls: empty))
    getattr(upload_models, uploader_name)()

    assert model_cls.objects.filter(org__isnull=True, is_visible=True).count() == before
