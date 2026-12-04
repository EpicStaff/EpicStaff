"""OrganizationManagementService: deactivating and deleting organizations.

Concurrent deactivation is covered in test_organization_management_service_concurrency.py.
"""

import pytest

from rbac.models import Organization, OrganizationUser, Role
from rbac.models.enums import BuiltInRole
from rbac.governance.organizations import (
    OrganizationManagementService,
)
from rbac.exceptions import (
    DefaultOrganizationNotDeletableError,
    LastActiveOrganizationError,
    LastOrganizationError,
    OrganizationNotFoundError,
)
from tests.knowledge_content import stored_document_content


@pytest.fixture
def service():
    return OrganizationManagementService()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("other_active", "target_active", "error"),
    [
        (True, True, None),
        (False, True, LastActiveOrganizationError),
        # Already inactive: a no-op, even though only one active org is left.
        (True, False, None),
    ],
    ids=["one-of-two-active", "last-active-refused", "already-inactive-no-op"],
)
def test_deactivate_never_leaves_no_active_org(service, other_active, target_active, error):
    Organization.objects.filter(is_active=True).update(is_active=False)
    other = Organization.objects.create(name="SeqOther", is_active=other_active)
    target = Organization.objects.create(name="SeqTarget", is_active=target_active)

    if error:
        with pytest.raises(error):
            service.deactivate_organization(target.pk)
    else:
        assert service.deactivate_organization(target.pk).pk == target.pk

    target.refresh_from_db()
    other.refresh_from_db()
    assert target.is_active is (error is not None)
    assert other.is_active is other_active


@pytest.mark.django_db
def test_deactivate_unknown_org_is_not_found(service):
    with pytest.raises(OrganizationNotFoundError):
        service.deactivate_organization(999_999)


# ---------------------------------------------------------------------------
# delete_organization
#
# build_affected_resources unit tests live in test_delete_collector.py --
# it's shared with UserManagementService, not specific to this service.
# ---------------------------------------------------------------------------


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
def test_delete_organization_unknown_id_raises_not_found(db, actor):
    with pytest.raises(OrganizationNotFoundError):
        OrganizationManagementService().preview_delete(
            actor=actor, org_id=999999
        )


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
def test_delete_organization_report_passes_through_the_documented_serializer(
    actor, populated_org, _surviving_org
):
    """OrganizationDeleteReportSerializer must accept the real preview_delete output, not just a hand-written fixture."""
    import dataclasses

    from rbac.serializers.delete import OrganizationDeleteReportSerializer

    report = OrganizationManagementService().preview_delete(
        actor=actor, org_id=populated_org.pk
    )

    serializer = OrganizationDeleteReportSerializer(data=dataclasses.asdict(report))
    assert serializer.is_valid(), serializer.errors


@pytest.mark.django_db
def test_org_report_is_stable_across_calls(actor, populated_org, _surviving_org):
    """Two service calls against the same org report an identical affected_resources block."""
    from tables.models.crew_models import Agent, Crew, Task
    from tables.models.knowledge_models.collection_models import SourceCollection

    # Enriched with a `SourceCollection` and a `Task` linked to the org --
    # both swept outside the Collector's own closure before the real delete's
    # cascade runs -- so this pins the merged-count invariant the sweep-report
    # fix depends on. A thinner fixture (as this test previously used) cannot
    # catch a regression where the dry-run and real reports diverge only on
    # swept rows.
    SourceCollection.objects.create(org=populated_org, collection_name="stability-check-docs")
    crew = Crew.objects.create(org=populated_org, name="stability-check-crew")
    agent = Agent.objects.create(org=populated_org, role="r", goal="g", backstory="b")
    Task.objects.create(
        crew=crew, agent=agent, name="t", instructions="i", expected_output="e"
    )

    service = OrganizationManagementService()
    preview = service.preview_delete(actor=actor, org_id=populated_org.pk)
    actual = service.delete_organization(
        actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
    )
    assert preview.affected_resources == actual.affected_resources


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
def test_org_delete_removes_owned_rows(actor, populated_org, _surviving_org):
    from tables.models.graph_models import Graph
    from tables.models.label_models import Label

    OrganizationManagementService().delete_organization(
        actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
    )
    assert not Organization.objects.filter(pk=populated_org.pk).exists()
    assert not Graph.all_objects.filter(org_id=populated_org.pk).exists()
    # Label has no soft-delete capability, so _base_manager is identical to
    # .objects here -- unlike the Graph.all_objects check above, this isn't
    # closing a real soft-delete blind spot, just matching the file's
    # _base_manager convention for consistency.
    assert not Label._base_manager.filter(org_id=populated_org.pk).exists()


@pytest.mark.django_db
def test_org_delete_leaves_other_orgs_untouched(actor, populated_org, _surviving_org):
    from tables.models.graph_models import Graph

    keeper_graph = Graph.objects.create(name="keeper", org=_surviving_org)

    OrganizationManagementService().delete_organization(
        actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
    )

    assert Organization.objects.filter(pk=_surviving_org.pk).exists()
    assert Graph.objects.filter(pk=keeper_graph.pk).exists()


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
def test_built_in_roles_survive_an_org_delete(actor, populated_org, _surviving_org):
    before = Role.objects.filter(is_built_in=True, org__isnull=True).count()
    OrganizationManagementService().delete_organization(
        actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
    )
    assert Role.objects.filter(is_built_in=True, org__isnull=True).count() == before


@pytest.mark.django_db
def test_custom_roles_of_the_org_are_deleted(actor, populated_org, _surviving_org):
    custom = Role.objects.create(name="Custom", is_built_in=False, org=populated_org)
    OrganizationManagementService().delete_organization(
        actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
    )
    assert not Role.objects.filter(pk=custom.pk).exists()


@pytest.mark.django_db
def test_org_delete_preview_reports_custom_roles(actor, populated_org, _surviving_org):
    Role.objects.create(name="Preview Custom Role", is_built_in=False, org=populated_org)

    preview = OrganizationManagementService().preview_delete(
        actor=actor, org_id=populated_org.pk
    )

    assert preview.affected_resources["roles"] == 1


@pytest.mark.django_db
def test_org_delete_sweeps_orphaned_document_content(
    actor, populated_org, _surviving_org, knowledge_bucket, django_capture_on_commit_callbacks
):
    """A real org delete sweeps the org's SourceCollections so their DocumentContent rows and stored files don't survive as orphans."""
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

    assert not SourceCollection.objects.filter(pk=collection.pk).exists()
    assert not DocumentContent.objects.filter(pk=content.pk).exists()
    assert content.object_key not in knowledge_bucket.files


@pytest.mark.django_db
def test_org_delete_sweeps_orphan_prone_deprecated_rows(actor, populated_org, _surviving_org):
    """A real org delete removes Task/TemplateAgent/RealtimeAgentChat rows currently linked to the org's Crew/Agent/LLMConfig/realtime configs, instead of leaving them behind with nulled FKs and unreachable prompt/config text."""
    from tables.models.crew_models import Agent, Crew, Task, TemplateAgent
    from ai_models.models import LLMConfig
    from tables.models.realtime_models import OpenAIRealtimeConfig, RealtimeAgentChat

    crew = Crew.objects.create(org=populated_org, name="c")
    agent = Agent.objects.create(org=populated_org, role="r", goal="g", backstory="b")
    task = Task.objects.create(
        crew=crew, agent=agent, name="t", instructions="i", expected_output="e"
    )

    llm_config = LLMConfig.objects.create(custom_name="doomed-llm", org=populated_org)
    template_agent = TemplateAgent.objects.create(
        role="r", goal="g", backstory="b", llm_config=llm_config
    )

    openai_config = OpenAIRealtimeConfig.objects.create(
        org=populated_org, custom_name="doomed-openai"
    )
    chat = RealtimeAgentChat.objects.create(connection_key="k", openai_config=openai_config)

    OrganizationManagementService().delete_organization(
        actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
    )

    assert not Task.objects.filter(pk=task.pk).exists()
    assert not TemplateAgent.objects.filter(pk=template_agent.pk).exists()
    assert not RealtimeAgentChat.objects.filter(pk=chat.pk).exists()


@pytest.mark.django_db
def test_dry_run_reports_the_sweep_as_removed_rows(actor, populated_org, _surviving_org):
    """The dry-run preview must report the swept Task/TemplateAgent/RealtimeAgentChat/SourceCollection rows as removed resources, not silently drop them -- the exact misreport the critical fix closes."""
    from tables.models.crew_models import Agent, Crew, Task
    from tables.models.knowledge_models.collection_models import SourceCollection

    SourceCollection.objects.create(org=populated_org, collection_name="preview-docs")
    crew = Crew.objects.create(org=populated_org, name="preview-crew")
    agent = Agent.objects.create(org=populated_org, role="r", goal="g", backstory="b")
    Task.objects.create(crew=crew, agent=agent, name="t", instructions="i", expected_output="e")

    preview = OrganizationManagementService().preview_delete(
        actor=actor, org_id=populated_org.pk
    )

    assert preview.affected_resources.get("tasks") == 1
    assert preview.affected_resources.get("knowledge_collections") == 1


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
def test_org_delete_purges_collection_content(actor, populated_org, _surviving_org):
    """The org sweep hard-deletes SourceCollection content: a permanently-deleted org's content must not survive it in the recycle bin."""
    from tables.models.knowledge_models.collection_models import (
        DocumentContent,
        DocumentMetadata,
        SourceCollection,
    )

    collection = SourceCollection.objects.create(org=populated_org, collection_name="soft-delete-docs")
    content = stored_document_content(b"hello world")
    DocumentMetadata.objects.create(
        source_collection=collection, document_content=content, file_name="hello.txt"
    )

    OrganizationManagementService().delete_organization(
        actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
    )

    assert not SourceCollection.all_objects.filter(pk=collection.pk).exists()
    assert not DocumentContent.objects.filter(pk=content.pk).exists()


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
@pytest.mark.parametrize("dry_run", [True, False], ids=["preview", "delete"])
@pytest.mark.parametrize(
    ("make_orgs", "error", "code"),
    [
        (
            lambda: [Organization.objects.create(name="Default Org", is_default=True),
                     Organization.objects.create(name="Survivor Org")][0],
            DefaultOrganizationNotDeletableError, "default_organization_not_deletable",
        ),
        (lambda: Organization.objects.create(name="Only Org"), LastOrganizationError, "last_organization"),
        # An inactive org does not count: the only active org still can't go.
        (
            lambda: [Organization.objects.create(name="Only Active Org"),
                     Organization.objects.create(name="Inactive Org", is_active=False)][0],
            LastOrganizationError, "last_organization",
        ),
    ],
    ids=["default-org", "last-org", "last-active-org"],
)
def test_protected_org_is_refused_with_a_400_and_kept(db, actor, dry_run, make_orgs, error, code):
    Organization.objects.all().delete()
    org = make_orgs()
    service = OrganizationManagementService()

    with pytest.raises(error) as raised:
        if dry_run:
            service.preview_delete(actor=actor, org_id=org.pk)
        else:
            service.delete_organization(actor=actor, org_id=org.pk, verification_phrase=f"delete-{org.name}")

    assert (raised.value.status_code, raised.value.default_code) == (400, code)
    assert Organization.objects.filter(pk=org.pk).exists()


@pytest.mark.django_db
def test_org_report_includes_storage_totals(actor, populated_org, _surviving_org):
    """`storage_files` is the MinIO object count (2, per `_no_storage_calls`) plus the recording count (0, no recordings here)."""
    report = OrganizationManagementService().preview_delete(
        actor=actor, org_id=populated_org.pk
    )
    assert report.affected_resources.get("storage_files") == 2


@pytest.mark.django_db
@pytest.mark.parametrize("failure", ["listing", "backend-construction"])
def test_org_report_survives_storage_being_unreachable(
    actor, populated_org, _surviving_org, _no_storage_calls, failure
):
    """Storage failing degrades its count to nothing instead of failing the preview;
    with no recordings either, `storage_files` is simply absent."""
    if failure == "listing":
        _no_storage_calls.return_value.list_all_objects.side_effect = RuntimeError("minio down")
    else:
        _no_storage_calls.side_effect = RuntimeError("bad credentials")

    report = OrganizationManagementService().preview_delete(actor=actor, org_id=populated_org.pk)

    assert "storage_files" not in report.affected_resources


@pytest.mark.django_db
def test_storage_purge_runs_before_the_delete_commits(
    actor, populated_org, _surviving_org, _no_storage_calls
):
    """No on-commit callback runs here, so the purge seen is the one inside the delete."""
    OrganizationManagementService().delete_organization(
        actor=actor, org_id=populated_org.pk, verification_phrase=f"delete-{populated_org.name}"
    )

    _no_storage_calls.return_value.delete_prefix.assert_called_once_with("")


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
@pytest.mark.parametrize("failure", ["unreachable", "bad_credentials"])
def test_a_storage_purge_failure_refuses_the_delete(
    failure, actor, populated_org, _surviving_org, _no_storage_calls
):
    from tables.exceptions import OrganizationStoragePurgeError
    from tables.models.label_models import Label
    from tables.services.storage_service.base import StorageUnreachable

    label = Label.objects.create(name="kept", org=populated_org)
    if failure == "unreachable":
        _no_storage_calls.return_value.delete_prefix.side_effect = StorageUnreachable("down")
    else:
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
