from copy import deepcopy
from dataclasses import dataclass

from django.db import transaction
from loguru import logger
from proxies.sandbox.services import CustomLibraryService, VenvService
from rbac.authorship import record_last_edits
from rbac.models import LastEditTrackedModel
from rbac.models.enums import Permission
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError

from tables.import_export.archive import ImportArchive
from tables.import_export.constants import DEPENDENCY_ORDER, NODE_ENTITY_TYPES, NODE_MAPPING_KEY
from tables.import_export.default_model_choices import resolve_default_model_choices
from tables.import_export.enums import EntityType
from tables.import_export.id_mapper import IDMapper
from tables.import_export.permissions import created_resource_type
from tables.import_export.preparation import (
    convert_to_current_version,
    leave_out_skipped_entities,
    prepare_import_data,
)
from tables.import_export.registry import EntityRegistry
from tables.import_export.secret_names import any_declares_secrets, declared_secret_names
from tables.import_export.strategies.graph import GraphStrategy
from tables.models import Graph
from tables.serializers.model_serializers.graph_serializers import GraphSerializer
from tables.services.approvals.approver_change_access import approver_change_access
from tables.services.secrets.declaration_binder import SecretDeclarationBinder
from tables.services.secrets.secret_code_inspector import secret_code_access
from tables.services.trigger_nodes import TriggerNodeInspector, trigger_node_access

# Node entity types that belong to a graph — handled via recreate_graph_children.
# Start/end nodes are intentionally excluded: they are structural and every
# graph already has them, so they are not part of partial export/import.
_NODE_ENTITY_TYPES = NODE_ENTITY_TYPES - {EntityType.START_NODE, EntityType.END_NODE}


@dataclass(frozen=True)
class PartialImportResult:
    """Outcome of a partial import.

    `id_mapper` maps the file's dependency ids to the rows used in the active org; its
    `skipped` lists the file's unsupported entries (legacy nodes among them) and
    switched-off ones, which are not in `content`.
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

        See `IDMapper.get_import_summary`; the names left unbound are `missing_secrets()`.
        """
        return self.id_mapper.get_import_summary(self.registry)

    def missing_secrets(self) -> list[dict]:
        """Return the names the nodes' and dependencies' code was left unbound from."""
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
        organization lacked: each node's `python_code.secrets` in `content` already
        shows them. The returned IDMapper's `secret_binder` lists those secrets, the
        existing secrets the nodes were bound to and the names left unbound.

        Args:
            graph: Graph the nodes are prepared for. Nodes are validated against it
                and numbered from its counter, but not added to it.
            effective_permissions: `None` means a trusted internal caller: the
                permission checks (CREATE on new dependencies, USE for trigger nodes and
                for approvers, and USE on secrets for code naming secrets) are skipped,
                and no placeholder secret is created.
            serializer_context: Context for the read serializers rendering
                `content`, normally the view's serializer context.
            archive: The uploaded `.zip`, open, when the file is one; strategies read
                the files it carries (custom library wheels) from it.

        Raises:
            ValidationError: The file's version is not a whole number, is newer than
                this release reads, or has no conversion path; or the file is
                malformed.
            CodeWithSecretsRequiresSecretsUsePermissionError: The imported code names a
                secret and the caller lacks USE on secrets.
        """
        # Brought to the current version first, like a full import. A file without a
        # version is converted from version 1: node files carried none until now, so
        # one can come from any earlier release, and every conversion leaves entries
        # already in a newer shape as they are.
        export_data = convert_to_current_version(export_data)
        # Nodes are collected from the prepared bundle: preparation may repoint
        # their surface lists, and the default model choices may set their own config.
        export_data = resolve_default_model_choices(prepare_import_data(export_data), org_id)
        export_data, skipped = leave_out_skipped_entities(export_data, self.registry)
        nodes_data = self._collect_nodes(export_data)
        if not nodes_data:
            raise ValidationError({"detail": "No nodes found in the import file."})

        id_mapper = IDMapper()
        id_mapper.skipped = skipped
        # A trigger node among the imported nodes is live once saved, so the import
        # needs flows:USE; refused here, before the transaction opens, so nothing is
        # written. Only the collected node entries are imported, so only they count.
        if effective_permissions is not None and TriggerNodeInspector.has_any_in_node_entries(
            nodes_data
        ):
            trigger_node_access.assert_may_recreate(effective_permissions)
        # The pasted nodes are saved later by the flow save, but a paste that brings
        # approvers is refused here, so the editor never shows nodes it cannot save.
        if effective_permissions is not None:
            approver_change_access.assert_may_paste(effective_permissions, nodes_data)
        # Code naming secrets needs secrets:USE, refused before the transaction too. Only
        # the collected nodes and the dependencies are imported, so only they count.
        dependency_entries = [
            entry
            for entity_type in self._dependency_types(export_data)
            for entry in export_data[entity_type]
        ]
        if effective_permissions is not None and any_declares_secrets(
            [*nodes_data, *dependency_entries]
        ):
            secret_code_access.assert_may_import(effective_permissions)
        id_mapper.secret_binder = SecretDeclarationBinder.for_import(
            org_id=org_id, user=user, effective_permissions=effective_permissions
        )

        # Venvs are created in the sandbox service, which the transaction does not
        # cover; a rollback has to undo them by hand.
        created_venv_ids: list[int] = []
        # Custom libraries too; removed after the venvs that install them.
        created_custom_library_ids: list[str] = []

        try:
            with transaction.atomic():
                # Step 1: import non-node dependencies (LLM configs, tools, etc.)
                # into the active org, enforcing per-resource CREATE permission.
                created_dependencies = self._import_dependencies(
                    export_data,
                    id_mapper,
                    org_id=org_id,
                    user=user,
                    effective_permissions=effective_permissions,
                    created_venv_ids=created_venv_ids,
                    created_custom_library_ids=created_custom_library_ids,
                    archive=archive,
                )
                record_last_edits(created_dependencies, user)
                # Placeholder secrets for the nodes' names are created here, with the
                # dependencies: the nodes are bound in the block below, which is rolled
                # back, and a placeholder made there would be rolled back with them.
                id_mapper.secret_binder.resolve(
                    name for node_data in nodes_data for name in declared_secret_names(node_data)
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
            VenvService().remove_upstream(created_venv_ids)
            CustomLibraryService().remove_upstream(created_custom_library_ids)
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
            related_rows = getattr(graph, field.source).all()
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
        created_venv_ids: list[int] | None = None,
        created_custom_library_ids: list[str] | None = None,
        archive: ImportArchive | None = None,
    ) -> list[LastEditTrackedModel]:
        """Import all non-node, non-graph entity types in dependency order.

        Each new row needs CREATE on its ResourceType, gets the active org, and existing
        rows of that org are reused; denials are raised once, inside the caller's atomic
        block, so nothing persists. Returns the created rows that record their last edit.
        """
        dep_types = self._dependency_types(export_data)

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
                        resource = created_resource_type(created_type, entity_data)
                        if resource is not None and not effective_permissions.can(
                            resource, Permission.CREATE
                        ):
                            denied_resources.add(resource)

                instance = strategy.import_entity(
                    entity_data,
                    id_mapper,
                    is_main=False,
                    org_id=org_id,
                    user=user,
                    effective_permissions=effective_permissions,
                    created_venv_ids=created_venv_ids,
                    created_custom_library_ids=created_custom_library_ids,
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

    @staticmethod
    def _dependency_types(export_data: dict) -> list[EntityType]:
        """The file's non-node, non-graph entity types, in dependency order."""
        return [
            entity_type
            for entity_type in DEPENDENCY_ORDER
            if entity_type not in _NODE_ENTITY_TYPES
            and entity_type != EntityType.GRAPH
            and entity_type in export_data
        ]

    def _collect_nodes(self, export_data: dict) -> list:
        """
        Gather node dicts from all node entity types and tag each with
        node_type so GraphStrategy._create_nodes can dispatch correctly.
        """
        nodes = []
        for entity_type in _NODE_ENTITY_TYPES:
            for node_data in export_data.get(entity_type, []):
                node_copy = deepcopy(node_data)
                node_copy["node_type"] = entity_type
                nodes.append(node_copy)
        return nodes
