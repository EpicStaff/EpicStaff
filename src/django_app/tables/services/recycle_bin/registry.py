"""The models that have a recycle bin, and how to name and scope their rows.

Adding a resource to the recycle bin, and the test that fails if a step is missed:

1. Model: add SoftDeleteMixin with its three managers (caught by
   test_soft_delete_managers.py) and run `make django-makemigrations` by hand: no
   test or CI job catches a missing migration. Decide `soft_delete_keeps_references`:
   True when other rows keep their link to it while it's binned (a secret), so a
   restore reconnects them. The cost: every writable PrimaryKeyRelatedField pointing
   at the model must become a KeptLinkPrimaryKeyRelatedField or get an EXEMPT entry,
   caught by test_kept_reference_coverage.py.
2. Registry: a RecycleBinSource member (sources.py), and a BinResource under it in
   `bin_resources()` below. A model of another app is registered from that app's
   `ready()` with `registration.register_bin` instead, under a key of its own, with its
   presentation and its place in the empty order (steps 3 and 5).
3. Presentation: a BinPresentation in `presentation.bin_presentations()` under the
   same key, even with no contents. Caught by
   test_recycle_bin_api.py::test_every_bin_resource_has_a_presentation. Each
   ContentSource gives its rows' ResourceType, a DetailField naming an item of
   another type sets `names`, and an extra-details builder asks
   `DetailContext.can_read` before naming one: the bin names an item only to a
   user with READ on its type. A text DetailField whose path crosses a relation
   without `names` fails
   test_recycle_bin_contents_access.py::test_every_related_detail_line_says_what_it_names
   unless it's the item's own data in OWN_RELATED_PATHS there.
4. Viewset: RecycleBinActionsMixin, `recycle_bin_resource_key` and
   RECYCLE_BIN_ACTION_MAP in its `rbac_action_map`. The map has no purge entries:
   the mixin gates the purges as superadmin-only. Add it to WIRED_VIEWSETS and a
   BinCase to CASES in test_recycle_bin_api.py: test_every_bin_resource_has_a_viewset
   and test_every_bin_resource_has_a_lifecycle_case fail until you do, and the
   cases then run the restore, purge and cross-org checks (and, in
   test_recycle_bin_deleted_by.py, the "Deleted by" checks). The mixin's
   perform_destroy records who deleted the row; a destroy that bypasses it, or
   any other delete path (a bulk delete, a service), calls
   deleting.move_to_recycle_bin instead of `delete()`. When the bin actions live on
   a viewset of their own (flow versions), the viewset that reads and deletes the
   rows gets RecycleBinDestroyMixin, so its DELETE still records the deleter.
5. Empty order: the key in `empty_service.TABLES_EMPTY_ORDER`. Caught by
   test_recycle_bin_empty.py::test_empty_names_every_bin_the_registry_has.
6. Frontend: the key in RecycleBinSourceKey and the maps in
   frontend/src/app/features/recycle-bin/constants (source path and kind, tab).
   The TypeScript build fails on a map that misses it.
7. Plugin ownership: registering a bin resource makes its model plugin-ownable
   (`plugins/ownership/ownership_recorder.ownable_models()`), unless it's listed in
   NOT_OWNABLE_BIN_MODELS there, as a row that only belongs to another root is.
"""

from agents.models import AgentDefinition, Surface
from ai_models.models import DecisionConfig, EmbeddingConfig, LLMConfig
from django.db.models import Model, Q
from knowledge.models import SourceCollection
from rbac.models.enums import ResourceType
from tables.graph_versioning.bin_restore import restore_version_into_new_flow
from tables.models import Graph, GraphVersion, KeyValueTable, Secret, WebhookTrigger
from tables.services.recycle_bin.purge_hooks import delete_flow_sessions
from tables.services.recycle_bin.registration import BinResource, registered_bins
from tables.services.recycle_bin.restore_hooks import (
    end_old_url_unless_still_its_own,
    register_telegram_bots,
)
from tables.services.recycle_bin.sources import RecycleBinSource
from tools.models import McpTool, PythonCodeTool


def bin_resources() -> dict[str, BinResource]:
    """Every recycle-bin resource, keyed by the name the bin API uses."""
    return {
        RecycleBinSource.FLOW: BinResource(
            Graph, "name", "org", ResourceType.FLOWS, before_purge=delete_flow_sessions
        ),
        # Version names repeat within a flow ("Before release"), so a restore never renames.
        RecycleBinSource.FLOW_VERSION: BinResource(
            GraphVersion,
            "name",
            "org",
            ResourceType.FLOWS,
            owner_field="graph",
            unique_names=False,
            # A version can't exist without its flow.
            restore_without_owner=restore_version_into_new_flow,
        ),
        RecycleBinSource.PYTHON_TOOL: BinResource(
            PythonCodeTool, "name", "org", ResourceType.TOOLS, also_taken=Q(built_in=True)
        ),
        RecycleBinSource.MCP_TOOL: BinResource(McpTool, "name", "org", ResourceType.TOOLS),
        RecycleBinSource.AGENT: BinResource(AgentDefinition, "name", "org", ResourceType.AGENTS),
        RecycleBinSource.SURFACE: BinResource(
            Surface, "name", "org", ResourceType.SURFACES, owner_field="owner_agent"
        ),
        RecycleBinSource.KEY_VALUE_TABLE: BinResource(
            KeyValueTable, "name", "org", ResourceType.KEY_VALUE_TABLES, case_insensitive_names=True
        ),
        RecycleBinSource.COLLECTION: BinResource(
            SourceCollection, "collection_name", "org", ResourceType.KNOWLEDGE_SOURCES
        ),
        RecycleBinSource.DECISION_CONFIG: BinResource(
            DecisionConfig, "custom_name", "org", ResourceType.LLM_CONFIGS
        ),
        RecycleBinSource.LLM_CONFIG: BinResource(
            LLMConfig, "custom_name", "org", ResourceType.LLM_CONFIGS
        ),
        RecycleBinSource.EMBEDDING_CONFIG: BinResource(
            EmbeddingConfig, "custom_name", "org", ResourceType.LLM_CONFIGS
        ),
        # validate_secret_name rejects "#".
        RecycleBinSource.SECRET: BinResource(
            Secret, "name", "org", ResourceType.SECRETS, slug_names=True
        ),
        RecycleBinSource.WEBHOOK_TRIGGER: BinResource(
            WebhookTrigger,
            "path",
            "org",
            ResourceType.WEBHOOKS,
            slug_names=True,
            before_restore=end_old_url_unless_still_its_own,
            after_restore=register_telegram_bots,
        ),
        **{key: registered.resource for key, registered in registered_bins().items()},
    }


def bin_resource_for(model: type[Model]) -> BinResource:
    """The resource for `model`. Raises LookupError for a model without a recycle bin."""
    for resource in bin_resources().values():
        if resource.model is model:
            return resource
    raise LookupError(f"{model.__name__} has no recycle bin")
