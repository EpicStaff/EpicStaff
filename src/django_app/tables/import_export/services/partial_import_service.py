from copy import deepcopy
from dataclasses import dataclass

from django.db import transaction
from import_export.archive import ImportArchive
from import_export.constants import DEPENDENCY_ORDER, NODE_ENTITY_TYPES, NODE_MAPPING_KEY
from import_export.enums import EntityType
from import_export.hooks import (
    ImportGuardContext,
    ImportSetupContext,
    run_import_guards,
    run_import_opening_steps,
    run_import_setups,
)
from import_export.id_mapper import IDMapper
from import_export.import_context import ImportContext
from import_export.preparation import (
    convert_to_current_version,
    leave_out_entries_not_imported,
    prepare_import_data,
)
from import_export.registry import EntityRegistry
from import_export.services.import_service import _entity_permissions_of
from loguru import logger
from rbac.authorship import record_last_edits
from rbac.models import LastEditTrackedModel
from rbac.models.enums import Permission
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError

from tables.import_export.secret_names import names_given_to_created
from tables.import_export.strategies.graph import GraphStrategy
from tables.models import Graph
from tables.models.base_models import BaseGlobalNode
from tables.models.graph_models import Edge
from tables.serializers.model_serializers.graph_serializers import GraphSerializer
from tables.services.approvals.approver_change_access import approver_change_access
from tables.services.checked_save_locks import lock_org_checked_saves
from tables.services.trigger_nodes import TriggerNodeInspector, trigger_node_access

# Node entity types that belong to a graph — handled via recreate_graph_children.
# Start/end nodes are intentionally excluded: they are structural and every
# graph already has them, so they are not part of partial export/import.
_NODE_ENTITY_TYPES = NODE_ENTITY_TYPES - {EntityType.START_NODE, EntityType.END_NODE}


def pasted_node_entries(export_data: dict) -> list[dict]:
    """Return copies of the node entries a partial import pastes, each tagged with its `node_type`.

    Every node list of `export_data` but the start and end nodes'; the tag lets
    `GraphStrategy._create_nodes` dispatch each entry. The input is not modified.
    """
    nodes = []
    for entity_type in _NODE_ENTITY_TYPES:
        for node_data in export_data.get(entity_type, []):
            node_copy = deepcopy(node_data)
            node_copy["node_type"] = entity_type
            nodes.append(node_copy)
    return nodes


def pasted_dependency_types(export_data: dict) -> list[EntityType]:
    """The entity types a partial import takes from the file beside its nodes, in dependency order."""
    return [
        entity_type
        for entity_type in DEPENDENCY_ORDER
        if entity_type not in _NODE_ENTITY_TYPES
        and entity_type != EntityType.GRAPH
        and entity_type in export_data
    ]


def pasted_data(export_data: dict) -> dict:
    """Return the entries of `export_data` a partial import takes: its nodes and their dependencies.

    By entity type, as in the file; a flow, a start or end node and the edges are not in it.
    """
    pasted_types = (*_NODE_ENTITY_TYPES, *pasted_dependency_types(export_data))
    return {
        entity_type: export_data[entity_type]
        for entity_type in pasted_types
        if entity_type in export_data
    }


@dataclass(frozen=True)
class PartialImportResult:
    """Outcome of a partial import.

    `id_mapper` maps the file's dependency ids to the rows used in the active org; its
    `skipped` lists the file's unsupported entries (legacy nodes among them) and
    switched-off ones, which are not in `content`, and the models whose provider this
    server lacks with the configs on them.
    `content` holds the file's nodes and the edges between them in the shape of
    `GET /graphs/{id}/` (every `GraphSerializer` node list plus `edge_list`). None of
    it exists in the database: the client adds it to the canvas, and the flow save
    persists it.
    """

    id_mapper: IDMapper
    content: dict
    registry: EntityRegistry

    def summary(self) -> dict:
        """Return the dependencies created and reused per entity type, and the `Secret` entry.

        See `IDMapper.get_import_summary`; the names left without a secret are `missing_secrets()`.
        """
        return self.id_mapper.get_import_summary(self.registry)

    def missing_secrets(self) -> list[dict]:
        """Return the names the nodes and dependencies give that were left without a secret."""
        return self.id_mapper.secret_binder.missing_secrets()


class PartialImportService:
    """
    Import the output of GraphPartialExportService (partial-export) against an
    existing graph identified by graph_id.

    The export file contains standalone nodes (with their transitive
    dependencies) and optionally edges. Dependencies are created (or reused) in
    the active org and committed. Nodes and edges are NOT written to the graph:
    they are returned as unsaved content, with ids remapped via IDMapper, for the
    client to place on the canvas and persist through the flow save.
    """

    def __init__(self, registry: EntityRegistry):
        self.registry = registry

    def import_data(
        self,
        export_data: dict,
        graph: Graph,
        org_id: int | None = None,
        user=None,
        effective_permissions=None,
        serializer_context: dict | None = None,
        archive: ImportArchive | None = None,
    ) -> PartialImportResult:
        """Create the file's dependencies and return its nodes and edges unsaved.

        The target graph is left untouched: no nodes, edges, node numbers, version or
        last edit. Dependencies created here stay even if the client discards the
        returned content, and so do the placeholder secrets created for names the
        organization lacked: each node's `python_code.secrets` and bot key in `content`
        already show them. The returned IDMapper's `secret_binder` lists those secrets, the
        existing secrets the file names and the names left without one.

        Args:
            graph: Graph the nodes are prepared for. Nodes are validated against it
                and numbered from its counter, but not added to it.
            effective_permissions: `None` means a trusted internal caller: the
                permission checks (CREATE on new dependencies, and the import guards'
                Run for trigger nodes and for approvers, USE on secrets for a file naming
                them) are skipped, and no placeholder secret is created.
            serializer_context: Context for the read serializers rendering
                `content`, normally the view's serializer context.
            archive: The uploaded `.zip`, open, when the file is one; strategies read
                the files it carries (custom library wheels) from it.

        Raises:
            ValidationError: The file's version is not a whole number, is newer than
                this release reads, or has no conversion path; or the file is
                malformed.
            CodeWithSecretsRequiresSecretsUsePermissionError: The nodes or dependencies
                name a secret, in whatever way, and the caller lacks USE on secrets.
        """
        # Brought to the current version first, like a full import. A file without a
        # version is converted from version 1: node files carried none until now, so
        # one can come from any earlier release, and every conversion leaves entries
        # already in a newer shape as they are.
        export_data = convert_to_current_version(export_data)
        # Nodes are collected from the prepared bundle: preparation may repoint
        # their surface lists, and the default model choices may set their own config.
        export_data, skipped = leave_out_entries_not_imported(
            prepare_import_data(export_data, organization_id=org_id),
            self.registry,
            organization_id=org_id,
        )
        nodes_data = pasted_node_entries(export_data)
        if not nodes_data:
            raise ValidationError({"detail": "No nodes found in the import file."})

        # The file is mapped only onto items the importer may view; the pasted nodes are
        # checked again when the flow is saved, the persisted dependencies here.
        id_mapper = IDMapper._for_importer(_entity_permissions_of(effective_permissions, org_id))
        id_mapper.skipped = skipped
        # Refused here, before the transaction opens, so nothing is written. A pasted
        # trigger node is live once saved into `graph`, and pasted approvers decide how it
        # runs, so each needs Run on that flow; only the collected node entries are
        # imported, so only they count. The pasted nodes are saved later by the flow save,
        # but a paste that the flow save would refuse is refused now, so the editor never
        # shows nodes that cannot be saved.
        run_import_guards(
            ImportGuardContext(
                export_data=export_data,
                effective_permissions=effective_permissions,
                user=user,
                organization_id=org_id,
                site="partial",
                stage="after_prepare",
            )
        )
        if effective_permissions is not None:
            if TriggerNodeInspector.has_any_in_node_entries(nodes_data):
                trigger_node_access._assert_may_recreate_into(id_mapper._entity_permissions, graph)
            approver_change_access.assert_may_paste(
                id_mapper._entity_permissions, graph, nodes_data
            )
        run_import_setups(
            id_mapper,
            ImportSetupContext(
                effective_permissions=effective_permissions, user=user, organization_id=org_id
            ),
        )

        # What strategies create outside the transaction (in other services, in object
        # storage); a rollback has to undo it by hand.
        import_context = ImportContext()

        try:
            with id_mapper._writing():
                lock_org_checked_saves(org_id)
                run_import_opening_steps(id_mapper, pasted_data(export_data))
                # Step 1: import non-node dependencies (LLM configs, tools, etc.)
                # into the active org, enforcing per-resource CREATE permission.
                created_dependencies = self._import_dependencies(
                    export_data,
                    id_mapper,
                    org_id=org_id,
                    user=user,
                    effective_permissions=effective_permissions,
                    import_context=import_context,
                    archive=archive,
                )
                record_last_edits(created_dependencies, user)
                # Placeholder secrets for the names the nodes' code declares and the nodes link
                # are created here, with the dependencies: the nodes get their secrets in the
                # block below, which is rolled back, and a placeholder made there would be
                # rolled back with it.
                id_mapper.secret_binder.resolve(
                    name
                    for node_data in nodes_data
                    for name in names_given_to_created(node_data["node_type"], node_data)
                )

                # Step 2: create the nodes and edges in the target graph, render them, then
                # roll them back. Creating them runs every node strategy's validation,
                # reference remapping and normalization, and lets the response reuse the
                # exact GET-graph serializers; rolling back persists none of it (nodes,
                # edges, node-number counter, node last edits). The user persists the
                # content by saving the flow, and "exit without saving" discards it.
                # Do not replace this with in-memory conversion: it would duplicate each
                # node strategy and drift from it.
                graph_strategy: GraphStrategy = self.registry.get_strategy(EntityType.GRAPH)
                with transaction.atomic():
                    node_mapper = graph_strategy.recreate_graph_children(
                        graph,
                        {
                            "nodes": nodes_data,
                            "edge_list": export_data.get("edge_list", []),
                        },
                        id_mapper,
                        is_partial=True,
                        user=user,
                        # The same nodes can be pasted into one graph more than once, so
                        # every pasted node gets a fresh uuid.
                        keep_node_uuids=False,
                    )
                    content = self._serialize_content(
                        graph,
                        set(node_mapper.get_new_ids(NODE_MAPPING_KEY)),
                        serializer_context or {},
                    )
                    transaction.set_rollback(True)
        except Exception:
            import_context.discard_created()
            raise

        return PartialImportResult(id_mapper=id_mapper, content=content, registry=self.registry)

    @staticmethod
    def _serialize_content(graph: Graph, new_node_ids: set[int], context: dict) -> dict:
        """Render the new nodes, and the edges between them, as `GET /graphs/{id}/` does."""
        graph_fields = GraphSerializer(context=context).fields
        content = {}
        for list_key, field in graph_fields.items():
            if not isinstance(field, serializers.ListSerializer):
                continue
            related_rows = getattr(graph, field.source)
            # The flow's other lists (its Flow files) are not content: their ids are not
            # node ids. Told by the related rows' model, not by the list's serializer,
            # which need not be a model serializer (a schedule trigger node's is not).
            if not issubclass(related_rows.model, (BaseGlobalNode, Edge)):
                continue
            if list_key == "edge_list":
                rows = related_rows.filter(
                    start_node_id__in=new_node_ids, end_node_id__in=new_node_ids
                )
            else:
                rows = related_rows.filter(id__in=new_node_ids)
            content[list_key] = field.to_representation(rows)
        return content

    def _import_dependencies(
        self,
        export_data: dict,
        id_mapper: IDMapper,
        org_id: int | None = None,
        user=None,
        effective_permissions=None,
        import_context: ImportContext | None = None,
        archive: ImportArchive | None = None,
    ) -> list[LastEditTrackedModel]:
        """Import all non-node, non-graph entity types in dependency order.

        Each new row needs CREATE on its ResourceType, gets the active org, and existing
        rows of that org are reused; denials are raised once, inside the caller's atomic
        block, so nothing persists. Virtual environments and custom libraries, which are
        written to the sandbox, are refused at once by their strategies. Returns the created
        rows that record their last edit.
        """
        dep_types = pasted_dependency_types(export_data)

        denied_resources = set()
        created_resources: list[LastEditTrackedModel] = []
        for entity_type in dep_types:
            if not self.registry.has_strategy(entity_type):
                logger.warning(
                    "Skipping unsupported entity type {} during partial import "
                    "(no longer supported)",
                    entity_type,
                )
                continue

            strategy = self.registry.get_strategy(entity_type)
            for entity_data in export_data.get(entity_type, []):
                old_id = entity_data["id"]
                existing = strategy.find_reused(
                    entity_data, id_mapper, is_main=False, org_id=org_id
                )
                was_created = existing is None

                if was_created and effective_permissions is not None:
                    for created_type in (
                        entity_type,
                        *strategy.nested_entity_types(entity_data),
                    ):
                        # A type with no strategy is created without a permission check.
                        resource = (
                            self.registry.get_strategy(created_type).created_resource_type(
                                entity_data
                            )
                            if self.registry.has_strategy(created_type)
                            else None
                        )
                        if resource is not None and not effective_permissions.can(
                            resource, Permission.CREATE
                        ):
                            denied_resources.add(resource)

                instance = strategy.import_entity(
                    entity_data,
                    id_mapper,
                    is_main=False,
                    reusable=existing,
                    org_id=org_id,
                    user=user,
                    effective_permissions=effective_permissions,
                    import_context=import_context,
                    archive=archive,
                )
                if instance is not None:
                    id_mapper.map(entity_type, old_id, instance.id, was_created)
                if was_created and isinstance(instance, LastEditTrackedModel):
                    created_resources.append(instance)

        if denied_resources:
            names = ", ".join(sorted(r.value for r in denied_resources))
            raise PermissionDenied(f"Missing CREATE permission on: {names}. No changes were made.")
        return created_resources
