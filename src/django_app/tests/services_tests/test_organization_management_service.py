"""OrganizationManagementService: deleting an organization removes exactly what it owns."""

import pytest

from rbac.models import Organization, OrganizationUser, Role
from rbac.models.enums import BuiltInRole
from rbac.governance.organizations import (
    OrganizationManagementService,
)
from rbac.exceptions import LastOrganizationError
from tests.knowledge_content import stored_document_content


@pytest.fixture
def actor(db, django_user_model):
    user = django_user_model.objects.create_user(
        email="org-delete-actor@x.com", password="StrongPass123!"
    )
    user.is_superadmin = True
    user.save(update_fields=["is_superadmin"])
    return user


@pytest.fixture
def populated_org(db):
    from tables.models.graph_models import Graph
    from tables.models.label_models import Label

    org = Organization.objects.create(name="Doomed Org")
    Graph.objects.create(name="doomed-graph", org=org)
    Label.objects.create(name="doomed-label", org=org)
    return org


@pytest.fixture
def _surviving_org(db):
    """A second org so `populated_org` is never the last one."""
    return Organization.objects.create(name="Survivor Org")


@pytest.fixture(autouse=True)
def _no_storage_calls(mocker):
    """Storage is a network dependency; stub it for every service test in this file."""
    backend = mocker.MagicMock()
    backend.list_all_objects.return_value = [("a.txt", 10, ""), ("b.txt", 5, "")]
    return mocker.patch(
        "tables.services.organization_deletion.get_storage_backend",
        return_value=backend,
    )


@pytest.fixture(autouse=True)
def _no_org_storage_deprovision_calls(mocker):
    """`OrgStorageProvisioningService.deprovision_for_organization` is a network
    dependency called from `deactivate_organization` and, since the delete-path
    fix, from `delete_organization`'s post-commit cleanup -- without this stub
    those tests would reach real MinIO/RustFS via `asyncio.run()`."""
    return mocker.patch(
        "rbac.governance.organizations.org_storage_provisioning_service.deprovision_for_organization"
    )


def _grouped_row_counts() -> dict[str, int]:
    """Count every installed model's rows through its base manager (so soft-delete filters cannot hide a row), folded under the same friendly resource name `affected_resources` reports under."""
    from django.apps import apps

    from rbac.governance.delete_resource_names import resource_name

    counts: dict[str, int] = {}
    for model in apps.get_models():
        name = resource_name(model._meta.label)
        if name is None:
            continue
        counts[name] = counts.get(name, 0) + model._base_manager.count()
    return counts


def _assert_report_matched_reality(predicted: dict[str, int], before: dict, after: dict):
    """Assert every resource lost exactly the rows the report predicted, and no resource lost unpredicted rows."""
    for name, before_count in before.items():
        removed = before_count - after[name]
        expected = predicted.get(name, 0)
        assert removed == expected, (
            f"{name}: report predicted {expected} removed, actually removed {removed}"
        )
    assert set(predicted) <= set(before), "report named a resource that does not exist"


@pytest.mark.django_db
def test_org_dry_run_prediction_matches_what_the_delete_actually_removes(
    actor, populated_org, _surviving_org, django_user_model, issue_api_key
):
    """The load-bearing guarantee: the delete removes exactly the rows the preview predicted, and nothing else."""
    role = Role.objects.get(name=BuiltInRole.MEMBER, is_built_in=True, org__isnull=True)
    member = django_user_model.objects.create_user(
        email="cross-check-member@x.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=member, org=populated_org, role=role)
    issue_api_key(user=member, name="cross-check-member-key")
    Role.objects.create(name="Cross-check Custom Role", is_built_in=False, org=populated_org)

    service = OrganizationManagementService()
    preview = service.preview_delete(actor=actor, org_id=populated_org.pk)

    # storage_files counts MinIO objects, not a Django model row, so it has
    # no counterpart in _grouped_row_counts() and is excluded from this
    # DB-reality cross-check.
    predicted = {k: v for k, v in preview.affected_resources.items() if k != "storage_files"}
    before = _grouped_row_counts()

    service.delete_organization(
        actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
    )

    _assert_report_matched_reality(predicted, before, _grouped_row_counts())


@pytest.mark.django_db
def test_org_report_agrees_for_a_delete_touching_the_rag_family(
    actor, populated_org, _surviving_org
):
    """A preview and the real delete report identical affected_resources when the org owns a NaiveRag under a SourceCollection (RAG-family rows are excluded sub-detail, folded into "knowledge_collections")."""
    from tables.models.knowledge_models.collection_models import BaseRagType, SourceCollection
    from tables.models.knowledge_models.naive_rag_models import NaiveRag

    collection = SourceCollection.objects.create(
        org=populated_org, collection_name="rag-divergence-check-docs"
    )
    base_rag_type = BaseRagType.objects.create(
        source_collection=collection, rag_type=BaseRagType.RagType.NAIVE
    )
    NaiveRag.objects.create(base_rag_type=base_rag_type)

    service = OrganizationManagementService()
    preview = service.preview_delete(actor=actor, org_id=populated_org.pk)
    actual = service.delete_organization(
        actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
    )
    assert preview.affected_resources == actual.affected_resources


@pytest.mark.django_db
def test_org_delete_removes_key_value_tables_entries_and_nodes(
    actor, populated_org, _surviving_org
):
    from tables.models import KeyValueNode, KeyValueTable, KeyValueTableEntry
    from tables.models.graph_models import Graph
    from tables.models.session_models import Session

    graph = Graph.objects.create(name="key-value-graph", org=populated_org)
    session = Session.objects.create(graph=graph, status=Session.SessionStatus.END)
    table = KeyValueTable.objects.create(org=populated_org, name="doomed-table")
    KeyValueTableEntry.objects.create(
        table=table, key="customer", value={"tier": "gold"}, updated_by_session=session
    )
    node = KeyValueNode.objects.create(graph=graph, node_name="kv", key_value_table=table)
    keeper_table = KeyValueTable.objects.create(org=_surviving_org, name="keeper-table")
    keeper_entry = KeyValueTableEntry.objects.create(table=keeper_table, key="kept", value=1)

    service = OrganizationManagementService()
    preview = service.preview_delete(actor=actor, org_id=populated_org.pk)
    report = service.delete_organization(
        actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
    )

    assert preview.affected_resources["key_value_tables"] == 1
    assert report.affected_resources == preview.affected_resources
    assert not KeyValueTable.objects.filter(pk=table.pk).exists()
    assert not KeyValueTableEntry.objects.filter(table_id=table.pk).exists()
    assert not KeyValueNode.all_objects.filter(pk=node.pk).exists()
    assert KeyValueTableEntry.objects.filter(pk=keeper_entry.pk).exists()


@pytest.mark.django_db
def test_org_report_names_filter_presets_venvs_and_custom_libraries(
    actor, populated_org, _surviving_org
):
    from proxies.sandbox.models import SandboxCustomLibraryBinding, SandboxVenvBinding
    from tables.models import FlowFilterPreset, ToolFilterPreset

    FlowFilterPreset.objects.create(org=populated_org, created_by=actor, name="Mine")
    ToolFilterPreset.objects.create(org=populated_org, created_by=actor, name="Mine")
    SandboxVenvBinding.objects.create(org=populated_org, resource_id="1")
    SandboxCustomLibraryBinding.objects.create(org=populated_org, resource_id="2")

    service = OrganizationManagementService()
    preview = service.preview_delete(actor=actor, org_id=populated_org.pk)
    report = service.delete_organization(
        actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
    )

    named = ("flow_filter_presets", "tool_filter_presets", "venvs", "custom_libraries")
    assert {name: preview.affected_resources.get(name) for name in named} == dict.fromkeys(named, 1)
    assert report.affected_resources == preview.affected_resources


@pytest.mark.django_db
def test_org_delete_removes_custom_roles_and_keeps_built_in_ones(actor, populated_org, _surviving_org):
    built_in_before = Role.objects.filter(is_built_in=True, org__isnull=True).count()
    custom = Role.objects.create(name="Custom", is_built_in=False, org=populated_org)

    OrganizationManagementService().delete_organization(
        actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
    )

    assert not Role.objects.filter(pk=custom.pk).exists()
    assert Role.objects.filter(is_built_in=True, org__isnull=True).count() == built_in_before


@pytest.mark.django_db
def test_org_delete_sweeps_orphaned_document_content(
    actor, populated_org, _surviving_org, knowledge_bucket, django_capture_on_commit_callbacks
):
    """A real org delete hard-deletes the org's SourceCollections, so neither the recycle bin nor orphaned DocumentContent rows and stored files survive it."""
    from tables.models.knowledge_models.collection_models import (
        DocumentContent,
        DocumentMetadata,
        SourceCollection,
    )

    collection = SourceCollection.objects.create(org=populated_org, collection_name="docs")
    content = stored_document_content(b"hello world")
    DocumentMetadata.objects.create(
        source_collection=collection,
        document_content=content,
        file_name="hello.txt",
    )

    with django_capture_on_commit_callbacks(execute=True):
        OrganizationManagementService().delete_organization(
            actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
        )

    assert not SourceCollection.all_objects.filter(pk=collection.pk).exists()
    assert not DocumentContent.objects.filter(pk=content.pk).exists()
    assert content.object_key not in knowledge_bucket.files


@pytest.mark.django_db
def test_org_delete_sweeps_conversation_recordings_and_purges_their_files(
    actor, populated_org, _surviving_org, settings, tmp_path, django_capture_on_commit_callbacks
):
    """A real org delete removes ConversationRecording rows cascaded from swept RealtimeAgentChat rows and purges their audio files from storage, and the preview discloses the combined storage_files count identically in dry-run and real mode."""
    # `_no_storage_calls` (autouse) stubs the MinIO listing at 2 objects, so
    # `storage_files` is expected to be 2 (MinIO) + 1 (this recording) = 3.
    from pathlib import Path

    from django.core.files.uploadedfile import SimpleUploadedFile

    from tables.models.realtime_models import (
        ConversationRecording,
        OpenAIRealtimeConfig,
        RealtimeAgentChat,
    )

    settings.MEDIA_ROOT = str(tmp_path)
    openai_config = OpenAIRealtimeConfig.objects.create(
        org=populated_org, custom_name="doomed-openai"
    )
    chat = RealtimeAgentChat.objects.create(connection_key="k", openai_config=openai_config)
    recording = ConversationRecording.objects.create(
        rt_agent_chat=chat, recording_type=ConversationRecording.RecordingType.INBOUND
    )
    recording.file.save("clip.wav", SimpleUploadedFile("clip.wav", b"fake-audio"), save=True)
    stored = Path(settings.MEDIA_ROOT) / recording.file.name
    assert stored.exists(), "fixture failed to write the recording file"

    service = OrganizationManagementService()
    preview = service.preview_delete(actor=actor, org_id=populated_org.pk)
    assert preview.affected_resources.get("storage_files") == 3
    assert stored.exists(), "a dry run must not touch the file"

    with django_capture_on_commit_callbacks(execute=True):
        actual = service.delete_organization(
            actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
        )

    assert actual.affected_resources.get("storage_files") == 3
    assert not ConversationRecording.objects.filter(pk=recording.pk).exists()
    assert not RealtimeAgentChat.objects.filter(pk=chat.pk).exists()
    assert not stored.exists()


@pytest.mark.django_db
def test_org_delete_sweeps_already_soft_deleted_collections(actor, populated_org, _surviving_org):
    """A collection soft-deleted before the org delete started is still swept: the enumeration must use SourceCollection.all_objects, not the soft-delete-filtered .objects, or its DocumentContent survives as an orphan."""
    from tables.models.knowledge_models.collection_models import (
        DocumentContent,
        DocumentMetadata,
        SourceCollection,
    )

    collection = SourceCollection.objects.create(org=populated_org, collection_name="already-gone-docs")
    content = stored_document_content(b"hello world")
    DocumentMetadata.objects.create(
        source_collection=collection, document_content=content, file_name="hello.txt"
    )
    collection.delete()
    assert not SourceCollection.objects.filter(pk=collection.pk).exists()
    assert SourceCollection.all_objects.filter(
        pk=collection.pk
    ).exists(), "fixture failed to produce a soft-deleted (not hard-deleted) row"

    OrganizationManagementService().delete_organization(
        actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
    )

    assert not SourceCollection.all_objects.filter(pk=collection.pk).exists()
    assert not DocumentContent.objects.filter(pk=content.pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("with_inactive_org", [False, True], ids=["last-org", "last-active-org"])
def test_the_last_active_org_is_refused_with_a_400_and_kept(db, actor, with_inactive_org):
    """An inactive org does not count: the only active org still can't go, in preview or for real."""
    Organization.objects.all().delete()
    org = Organization.objects.create(name="Only Active Org")
    if with_inactive_org:
        Organization.objects.create(name="Inactive Org", is_active=False)
    service = OrganizationManagementService()

    for attempt in (
        lambda: service.preview_delete(actor=actor, org_id=org.pk),
        lambda: service.delete_organization(
            actor=actor, org_id=org.pk, verification_phrase=f"delete-{org.name}"
        ),
    ):
        with pytest.raises(LastOrganizationError) as raised:
            attempt()
        assert (raised.value.status_code, raised.value.default_code) == (400, "last_organization")

    assert Organization.objects.filter(pk=org.pk).exists()


@pytest.mark.django_db
def test_org_report_leaves_files_out_when_the_storage_backend_cannot_be_built(
    actor, populated_org, _surviving_org, _no_storage_calls
):
    """Storage failing degrades its count to nothing instead of failing the preview."""
    _no_storage_calls.side_effect = RuntimeError("bad credentials")

    report = OrganizationManagementService().preview_delete(actor=actor, org_id=populated_org.pk)

    assert "storage_files" not in report.affected_resources


@pytest.mark.django_db
def test_storage_deprovision_runs_after_a_real_delete(
    actor,
    populated_org,
    _surviving_org,
    _no_org_storage_deprovision_calls,
    django_capture_on_commit_callbacks,
):
    """Deleting an org deprovisions its MinIO/RustFS IAM user, same as deactivation.

    Asserts the call carries the org's real integer id, not None: Django's
    deletion Collector nulls out `instance.pk` once `collector.delete()` runs,
    and this cleanup fires later, via `transaction.on_commit`, so a call-count
    assertion alone would pass even if the id had regressed to None."""
    org_id = populated_org.pk

    with django_capture_on_commit_callbacks(execute=True):
        OrganizationManagementService().delete_organization(
            actor=actor, org_id=org_id, verification_phrase=f"delete-{populated_org.name}"
        )

    _no_org_storage_deprovision_calls.assert_called_once_with(org_id)


@pytest.mark.django_db
def test_storage_deprovision_failure_does_not_undo_the_delete(
    actor,
    populated_org,
    _surviving_org,
    _no_org_storage_deprovision_calls,
    django_capture_on_commit_callbacks,
):
    from storage_credentials.exceptions import OrgStorageProvisioningError

    _no_org_storage_deprovision_calls.side_effect = OrgStorageProvisioningError("minio down")

    with django_capture_on_commit_callbacks(execute=True):
        OrganizationManagementService().delete_organization(
            actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
        )

    assert not Organization.objects.filter(pk=populated_org.pk).exists()


@pytest.mark.django_db
def test_a_storage_backend_that_cannot_be_built_refuses_the_delete(
    actor, populated_org, _surviving_org, _no_storage_calls
):
    from tables.exceptions import OrganizationStoragePurgeError
    from tables.models.label_models import Label

    label = Label.objects.create(name="kept", org=populated_org)
    _no_storage_calls.side_effect = RuntimeError("bad credentials")

    with pytest.raises(OrganizationStoragePurgeError):
        OrganizationManagementService().delete_organization(
            actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
        )

    assert Organization.objects.filter(pk=populated_org.pk).exists()
    assert Label.objects.filter(pk=label.pk).exists()


@pytest.mark.django_db
def test_a_recording_that_cannot_be_deleted_refuses_the_delete(
    mocker, actor, populated_org, _surviving_org, settings, tmp_path
):
    """Recording audio lives outside the organization's prefix, so it is purged on its own."""
    from django.core.files.storage import default_storage
    from django.core.files.uploadedfile import SimpleUploadedFile

    from tables.exceptions import OrganizationStoragePurgeError
    from tables.models.realtime_models import (
        ConversationRecording,
        OpenAIRealtimeConfig,
        RealtimeAgentChat,
    )

    settings.MEDIA_ROOT = str(tmp_path)
    openai_config = OpenAIRealtimeConfig.objects.create(org=populated_org, custom_name="kept")
    chat = RealtimeAgentChat.objects.create(connection_key="k", openai_config=openai_config)
    recording = ConversationRecording.objects.create(
        rt_agent_chat=chat, recording_type=ConversationRecording.RecordingType.INBOUND
    )
    recording.file.save("clip.wav", SimpleUploadedFile("clip.wav", b"fake-audio"), save=True)
    mocker.patch.object(default_storage, "delete", side_effect=PermissionError("read-only"))

    with pytest.raises(OrganizationStoragePurgeError):
        OrganizationManagementService().delete_organization(
            actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
        )

    assert Organization.objects.filter(pk=populated_org.pk).exists()
    assert ConversationRecording.objects.filter(pk=recording.pk).exists()
    assert RealtimeAgentChat.objects.filter(pk=chat.pk).exists()


def _s3_backend_listing(mocker, prefix: str, keys: list[str]):
    """A real S3StorageBackend whose S3 client is a mock that lists `keys` under `prefix`."""
    from datetime import datetime, timezone
    from unittest.mock import patch

    from tables.services.storage_service.s3_backend import S3StorageBackend

    with patch("tables.services.storage_service.s3_backend.boto3"):
        backend = S3StorageBackend(
            bucket_name="test",
            access_key="k",
            secret_key="s",
            organization_prefix=prefix,
            endpoint_url=None,
            part_size=8,
        )
    backend.client = mocker.MagicMock()
    paginator = mocker.MagicMock()
    paginator.paginate.return_value = [
        {
            "Contents": [
                {"Key": key, "Size": 10, "LastModified": datetime.now(timezone.utc)}
                for key in keys
            ]
        }
    ]
    backend.client.get_paginator.return_value = paginator
    return backend


@pytest.mark.django_db
def test_a_key_that_delete_objects_refuses_refuses_the_delete(
    mocker, actor, populated_org, _surviving_org, _no_storage_calls
):
    """DeleteObjects answers 200 and lists the keys it could not delete; one such key keeps the organization."""
    from tables.exceptions import OrganizationStoragePurgeError
    from tables.models.label_models import Label

    label = Label.objects.create(name="kept", org=populated_org)
    prefix = f"org_{populated_org.pk}/"
    backend = _s3_backend_listing(mocker, prefix, [f"{prefix}a.txt", f"{prefix}b.txt"])
    backend.client.delete_objects.return_value = {
        "Errors": [{"Key": f"{prefix}b.txt", "Code": "AccessDenied", "Message": "Access Denied"}]
    }
    _no_storage_calls.return_value = backend

    with pytest.raises(OrganizationStoragePurgeError):
        OrganizationManagementService().delete_organization(
            actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
        )

    assert Organization.objects.filter(pk=populated_org.pk).exists()
    assert Label.objects.filter(pk=label.pk).exists()


@pytest.mark.django_db
def test_storage_purge_does_not_short_circuit_on_a_folder_marker(
    mocker,
    actor,
    populated_org,
    _surviving_org,
    _no_storage_calls,
    django_capture_on_commit_callbacks,
):
    """A zero-byte `org_{id}/` marker must not divert the purge into a single-object delete."""
    prefix = f"org_{populated_org.pk}/"
    backend = _s3_backend_listing(mocker, prefix, [prefix, f"{prefix}a.txt"])
    # head_object succeeding is exactly the case that used to swallow the purge.
    backend.client.head_object.return_value = {"ContentLength": 0}
    # DeleteObjects answers with no "Errors" key when every key was deleted.
    backend.client.delete_objects.return_value = {}
    _no_storage_calls.return_value = backend

    with django_capture_on_commit_callbacks(execute=True):
        OrganizationManagementService().delete_organization(
            actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
        )

    backend.client.delete_object.assert_not_called()
    deleted_keys = {
        entry["Key"]
        for call in backend.client.delete_objects.call_args_list
        for entry in call.kwargs["Delete"]["Objects"]
    }
    assert deleted_keys == {prefix, f"{prefix}a.txt"}


@pytest.mark.django_db
def test_org_delete_clears_the_platform_default_config_cache(
    actor, populated_org, _surviving_org, django_capture_on_commit_callbacks
):
    """Platform defaults pointing at the org's configs are nulled, and the process cache stops serving the dead row."""
    from tables.models.crew_models import DefaultAgentConfig
    from ai_models.models import LLMConfig

    config = LLMConfig.objects.create(custom_name="doomed-llm", org=populated_org)
    defaults = DefaultAgentConfig.load()
    defaults.llm_config = config
    defaults.save()
    assert DefaultAgentConfig.load().llm_config_id == config.pk

    with django_capture_on_commit_callbacks(execute=True):
        OrganizationManagementService().delete_organization(
            actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
        )

    assert not LLMConfig.objects.filter(pk=config.pk).exists()
    assert DefaultAgentConfig.objects.get(pk=1).llm_config_id is None
    assert DefaultAgentConfig.load().llm_config_id is None


@pytest.mark.django_db
def test_org_delete_cascades_the_orgs_default_models_row(
    actor, populated_org, _surviving_org, django_capture_on_commit_callbacks
):
    """The deleted org's DefaultModels row goes with it; another org's row and its configs survive."""
    from ai_models.models import DefaultModels, LLMConfig

    doomed_config = LLMConfig.objects.create(custom_name="doomed-llm", org=populated_org)
    doomed_defaults = DefaultModels.load_for_org(populated_org.pk)
    doomed_defaults.agent_llm_config = doomed_config
    doomed_defaults.save()
    surviving_config = LLMConfig.objects.create(custom_name="surviving-llm", org=_surviving_org)
    surviving_defaults = DefaultModels.load_for_org(_surviving_org.pk)
    surviving_defaults.agent_llm_config = surviving_config
    surviving_defaults.save()

    with django_capture_on_commit_callbacks(execute=True):
        OrganizationManagementService().delete_organization(
            actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
        )

    assert not DefaultModels.objects.filter(pk=doomed_defaults.pk).exists()
    assert DefaultModels.objects.get(org=_surviving_org).agent_llm_config_id == surviving_config.pk


@pytest.mark.django_db
def test_org_delete_removes_its_spend_limits_from_redis(
    actor, populated_org, _surviving_org, django_capture_on_commit_callbacks
):
    """A deleted org's limits copy in Redis goes too; another org's stays."""
    from unittest.mock import patch

    import fakeredis

    from tables.services.redis_service import RedisService

    redis = fakeredis.FakeRedis(server=fakeredis.FakeServer())
    redis.hset(f"org:{populated_org.pk}:spend:limits", mapping={"day": "50.00"})
    redis.hset(f"org:{_surviving_org.pk}:spend:limits", mapping={"day": "10.00"})

    with patch.object(RedisService(), "_redis_client", redis), django_capture_on_commit_callbacks(execute=True):
        OrganizationManagementService().delete_organization(
            actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
        )

    assert not redis.exists(f"org:{populated_org.pk}:spend:limits")
    assert redis.exists(f"org:{_surviving_org.pk}:spend:limits")
