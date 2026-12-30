from unittest.mock import call

import pytest

from proxies.sandbox.models import SandboxVenvBinding
from proxies.sandbox.organization_deletion import SandboxOrganizationDeletion
from rbac.exceptions import OrganizationNotFoundError
from rbac.governance import organization_deletion
from rbac.governance.organization_deletion import OrganizationDeletionCounts, participants
from rbac.governance.organizations import OrganizationManagementService
from rbac.models import Organization
from tables.clients.errors import (
    ClientNotAvailableError,
    ClientResourceNotFoundError,
    ClientTimeoutError,
)
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.knowledge_content import stored_document_content


@pytest.fixture(autouse=True)
def _no_storage_calls(mocker):
    """Storage is a network dependency; stub it for every test in this file."""
    backend = mocker.MagicMock()
    backend.list_all_objects.return_value = [("a.txt", 10, ""), ("b.txt", 5, "")]
    return mocker.patch(
        "tables.services.organization_deletion.get_storage_backend",
        return_value=backend,
    )


@pytest.fixture
def actor(superadmin):
    superadmin.is_superadmin = True
    superadmin.save(update_fields=["is_superadmin"])
    return superadmin


class _FailingCleanupParticipant:
    """A participant whose post-commit cleanup always raises."""

    cleanup_calls = 0

    def count_external_artifacts(self, organization):
        return {}

    def count(self, organization):
        return OrganizationDeletionCounts()

    def sweep(self, organization):
        def failing_cleanup():
            _FailingCleanupParticipant.cleanup_calls += 1
            raise RuntimeError("cleanup exploded")

        return failing_cleanup

    def resource_names(self):
        return {}

    def excluded_resource_labels(self):
        return frozenset()


class _FailingSweepParticipant(_FailingCleanupParticipant):
    """A participant whose sweep raises after earlier participants already swept."""

    def sweep(self, organization):
        raise RuntimeError("sweep exploded")


@pytest.fixture
def extra_participant(monkeypatch):
    """Run the registered participants followed by one test participant for the duration of a test."""

    def _add(participant):
        monkeypatch.setattr(
            organization_deletion, "_participants", [*participants(), participant]
        )

    return _add


@pytest.mark.django_db
def test_agent_definitions_with_a_fallback_config_survive_deleting_the_org_that_owns_the_fallback(
    actor, acme, beta
):
    from agents.models import AgentDefinition
    from ai_models.models import LLMConfig

    acme_primary = LLMConfig.objects.create(custom_name="acme-primary", org=acme)
    acme_fallback = LLMConfig.objects.create(custom_name="acme-fallback", org=acme)
    beta_primary = LLMConfig.objects.create(custom_name="beta-primary", org=beta)
    AgentDefinition.objects.create(
        org=acme, name="acme-agent", llm_config=acme_primary, fallback_llm_config=acme_fallback
    )
    # Only reachable through the database: the API refuses another org's config.
    beta_agent = AgentDefinition.objects.create(
        org=beta, name="beta-agent", llm_config=beta_primary, fallback_llm_config=acme_fallback
    )

    OrganizationManagementService().delete_organization(
        actor=actor, org_id=acme.pk, verification_phrase=f"delete-{acme.name}"
    )

    assert not AgentDefinition.all_objects.filter(org=acme).exists()
    beta_agent.refresh_from_db()
    assert beta_agent.llm_config_id == beta_primary.pk
    assert beta_agent.fallback_llm_config_id is None


@pytest.mark.django_db
def test_realtime_agent_chat_referencing_two_organizations_survives_deleting_one_of_them(
    actor, acme, beta
):
    from realtime.models import (
        ElevenLabsRealtimeConfig,
        OpenAIRealtimeConfig,
        RealtimeAgentChat,
    )

    acme_openai = OpenAIRealtimeConfig.objects.create(org=acme, custom_name="acme-openai")
    beta_elevenlabs = ElevenLabsRealtimeConfig.objects.create(
        org=beta, custom_name="beta-elevenlabs"
    )
    shared_chat = RealtimeAgentChat.objects.create(
        connection_key="shared", openai_config=acme_openai, elevenlabs_config=beta_elevenlabs
    )
    acme_only_chat = RealtimeAgentChat.objects.create(
        connection_key="acme-only", openai_config=acme_openai
    )

    report = OrganizationManagementService().delete_organization(
        actor=actor, org_id=acme.pk, verification_phrase=f"delete-{acme.name}"
    )

    assert report.affected_resources.get("realtime_agent_chats") == 1
    assert not RealtimeAgentChat.objects.filter(pk=acme_only_chat.pk).exists()
    shared_chat.refresh_from_db()
    assert shared_chat.openai_config_id is None
    assert shared_chat.elevenlabs_config_id == beta_elevenlabs.pk


@pytest.mark.django_db
def test_preview_counts_equal_real_delete_counts_with_the_participant_in_place(actor, acme, beta):
    from knowledge.models.collection_models import DocumentMetadata, SourceCollection
    from realtime.models import OpenAIRealtimeConfig, RealtimeAgentChat

    openai_config = OpenAIRealtimeConfig.objects.create(org=acme, custom_name="acme-openai")
    RealtimeAgentChat.objects.create(connection_key="k", openai_config=openai_config)
    collection = SourceCollection.objects.create(org=acme, collection_name="acme-docs")
    content = stored_document_content(b"hello")
    DocumentMetadata.objects.create(
        source_collection=collection, document_content=content, file_name="hello.txt"
    )

    service = OrganizationManagementService()
    preview = service.preview_delete(actor=actor, org_id=acme.pk)
    actual = service.delete_organization(
        actor=actor, org_id=acme.pk, verification_phrase=f"delete-{acme.name}"
    )

    assert preview.affected_resources == actual.affected_resources
    assert actual.affected_resources["realtime_agent_chats"] == 1
    assert actual.affected_resources["knowledge_collections"] == 1
    assert actual.affected_resources["knowledge_documents"] == 2
    assert actual.affected_resources["storage_files"] == 2


@pytest.mark.django_db
def test_a_failing_participant_cleanup_is_contained_after_commit(
    actor, acme, beta, extra_participant, _no_storage_calls, django_capture_on_commit_callbacks
):
    extra_participant(_FailingCleanupParticipant())
    _FailingCleanupParticipant.cleanup_calls = 0

    with django_capture_on_commit_callbacks(execute=True):
        OrganizationManagementService().delete_organization(
            actor=actor, org_id=acme.pk, verification_phrase=f"delete-{acme.name}"
        )

    assert not Organization.objects.filter(pk=acme.pk).exists()
    assert _FailingCleanupParticipant.cleanup_calls == 1
    # Once inside the delete, and once more by the tables cleanup after commit.
    assert _no_storage_calls.return_value.delete_prefix.call_args_list == [call(""), call("")]


@pytest.mark.django_db
def test_a_failing_participant_sweep_rolls_back_the_whole_delete(
    actor, acme, beta, extra_participant
):
    from knowledge.models.collection_models import SourceCollection

    collection = SourceCollection.objects.create(org=acme, collection_name="acme-docs")
    extra_participant(_FailingSweepParticipant())

    with pytest.raises(RuntimeError, match="sweep exploded"):
        OrganizationManagementService().delete_organization(
            actor=actor, org_id=acme.pk, verification_phrase=f"delete-{acme.name}"
        )

    assert Organization.objects.filter(pk=acme.pk).exists()
    assert SourceCollection.objects.filter(pk=collection.pk).exists()


@pytest.mark.django_db
def test_unknown_org_is_not_found_before_the_phrase_is_checked(actor, acme, beta):
    with pytest.raises(OrganizationNotFoundError):
        OrganizationManagementService().delete_organization(
            actor=actor, org_id=999_999, verification_phrase=None
        )


def _graph_rag_in_collection_of(org, name):
    from knowledge.models import BaseRagType, GraphRag, GraphRagIndexConfig
    from knowledge.models.collection_models import SourceCollection

    collection = SourceCollection.objects.create(org=org, collection_name=name)
    base_rag_type = BaseRagType.objects.create(
        rag_type=BaseRagType.RagType.GRAPH, source_collection=collection
    )
    index_config = GraphRagIndexConfig.objects.create()
    graph_rag = GraphRag.objects.create(base_rag_type=base_rag_type, index_config=index_config)
    return collection, graph_rag, index_config


@pytest.mark.django_db
def test_deleting_an_organization_drops_the_graph_rag_indexes_of_its_collections_only(
    actor, acme, beta, mocker, django_capture_on_commit_callbacks
):
    from src.shared.enums.knowledge_new import RAGStrategy

    _, live_graph_rag, _ = _graph_rag_in_collection_of(acme, "acme-live")
    binned_collection, binned_graph_rag, _ = _graph_rag_in_collection_of(acme, "acme-binned")
    binned_collection.delete()
    _, beta_graph_rag, _ = _graph_rag_in_collection_of(beta, "beta-docs")
    knowledge_delete = mocker.patch("knowledge.clients.KnowledgeClient.delete")

    with django_capture_on_commit_callbacks(execute=True):
        OrganizationManagementService().delete_organization(
            actor=actor, org_id=acme.pk, verification_phrase=f"delete-{acme.name}"
        )

    deleted = {
        (call.kwargs["strategy"], call.kwargs["rag_id"]) for call in knowledge_delete.call_args_list
    }
    assert deleted == {
        (RAGStrategy.GRAPH, live_graph_rag.pk),
        (RAGStrategy.GRAPH, binned_graph_rag.pk),
    }


@pytest.mark.django_db
def test_deleting_an_organization_drops_its_graph_rag_index_configs(actor, acme, beta, mocker):
    from knowledge.models import GraphRagIndexConfig

    _, _, acme_index_config = _graph_rag_in_collection_of(acme, "acme-docs")
    _, _, beta_index_config = _graph_rag_in_collection_of(beta, "beta-docs")
    mocker.patch("knowledge.clients.KnowledgeClient.delete")

    OrganizationManagementService().delete_organization(
        actor=actor, org_id=acme.pk, verification_phrase=f"delete-{acme.name}"
    )

    assert not GraphRagIndexConfig.objects.filter(pk=acme_index_config.pk).exists()
    assert GraphRagIndexConfig.objects.filter(pk=beta_index_config.pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "error",
    [
        pytest.param(ClientNotAvailableError("down"), id="unreachable"),
        pytest.param(ClientTimeoutError("hung"), id="timed-out"),
    ],
)
def test_a_down_knowledge_service_costs_one_call_and_does_not_stop_the_organization_delete(
    actor, acme, beta, mocker, _no_storage_calls, django_capture_on_commit_callbacks, error
):
    from knowledge.models import GraphRag

    _, first_graph_rag, _ = _graph_rag_in_collection_of(acme, "acme-first")
    _, second_graph_rag, _ = _graph_rag_in_collection_of(acme, "acme-second")
    knowledge_delete = mocker.patch("knowledge.clients.KnowledgeClient.delete", side_effect=error)

    with django_capture_on_commit_callbacks(execute=True):
        OrganizationManagementService().delete_organization(
            actor=actor, org_id=acme.pk, verification_phrase=f"delete-{acme.name}"
        )

    assert not Organization.objects.filter(pk=acme.pk).exists()
    assert not GraphRag.all_objects.filter(
        pk__in=[first_graph_rag.pk, second_graph_rag.pk]
    ).exists()
    assert knowledge_delete.call_count == 1
    # Once inside the delete, and once more by the tables cleanup after commit.
    assert _no_storage_calls.return_value.delete_prefix.call_args_list == [call(""), call("")]


@pytest.mark.django_db
def test_an_index_the_knowledge_service_rejects_does_not_stop_the_rest(
    actor, acme, beta, mocker, django_capture_on_commit_callbacks
):
    _, first_graph_rag, _ = _graph_rag_in_collection_of(acme, "acme-first")
    _, second_graph_rag, _ = _graph_rag_in_collection_of(acme, "acme-second")
    knowledge_delete = mocker.patch(
        "knowledge.clients.KnowledgeClient.delete", side_effect=ClientResourceNotFoundError("gone")
    )

    with django_capture_on_commit_callbacks(execute=True):
        OrganizationManagementService().delete_organization(
            actor=actor, org_id=acme.pk, verification_phrase=f"delete-{acme.name}"
        )

    attempted = {call.kwargs["rag_id"] for call in knowledge_delete.call_args_list}
    assert attempted == {first_graph_rag.pk, second_graph_rag.pk}


@pytest.mark.django_db
def test_the_sandbox_sweep_removes_venvs_in_the_recycle_bin_too(acme, mocker):
    SandboxVenvBinding.objects.create(org=acme, resource_id="801")
    binned = SandboxVenvBinding.objects.create(org=acme, resource_id="802")
    binned.delete()
    client_class = mocker.patch("proxies.sandbox.organization_deletion.SandboxVenvClient")

    remove_from_sandbox = SandboxOrganizationDeletion().sweep(acme)
    remove_from_sandbox()

    client = client_class.return_value.__enter__.return_value
    assert sorted(called.args[0] for called in client.remove.call_args_list) == ["801", "802"]
