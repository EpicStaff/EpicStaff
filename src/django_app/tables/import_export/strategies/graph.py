import uuid
from collections import defaultdict, deque
from copy import deepcopy

from agents.models import (
    AgentInlineSurfaceKnowledge,
    AgentInlineSurfaceMcpTool,
    AgentInlineSurfacePythonTool,
    InlineSurfaceKnowledge,
    InlineSurfaceMcpTool,
    InlineSurfacePythonTool,
    Surface,
)
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from import_export.constants import NODE_MAPPING_KEY, SOURCE_DEFAULT_LLM_CONFIG_KEY
from import_export.enums import EntityType
from import_export.id_mapper import IDMapper
from import_export.permissions import _ENTITY_PERMISSION_KINDS
from import_export.registry import entity_registry
from import_export.strategies.base import EntityImportExportStrategy
from loguru import logger
from rbac.access.entity_permissions.registry import kind_for
from rbac.authorship import record_last_edits, resolve_author
from rbac.models.enums import Permission, ResourceType
from rest_framework.exceptions import NotFound
from utils.naming import ensure_unique_identifier

from tables.graph_collab.notifications import GraphEditNotifier
from tables.import_export.default_model_choices import flow_cdt_source_default_llm_config_id
from tables.import_export.node_uuids import KeptNodeUuids
from tables.import_export.serializers.graph import (
    EdgeImportSerializer,
    GraphImportSerializer,
)
from tables.import_export.strategies.nodes.node_maps import (
    NODE_RELATIONS,
    NODE_TYPE_TO_ENTITY_TYPE,
)
from tables.models import (
    Graph,
    GraphOrganization,
    HumanApprovalNode,
    Secret,
    TelegramTriggerNode,
)
from tables.models.graph_models import ClassificationDecisionTablePrompt
from tables.models.label_models import Label
from tables.node_types import NodeType
from tables.services.approvals.approver_change_access import approver_change_access
from tables.services.approvals.waiting_sessions import WaitingSessionsGuard
from tables.services.node_number_service import NodeNumberService, source_order_key
from tables.services.secrets.pinned_principal_rules import pinned_principal_of_user
from tables.services.secrets.secret_code_inspector import SecretCodeInspector
from tables.services.telegram_bot_key_linking import link_imported_bot_key
from tables.services.trigger_nodes import TriggerNodeInspector, trigger_node_access

# Every reverse relation on Graph that holds its content (nodes, notes, edges).
GRAPH_CHILD_RELATIONS = (*NODE_RELATIONS.values(), "edge_list")


class GraphStrategy(EntityImportExportStrategy):
    entity_type = EntityType.GRAPH
    resource_type = ResourceType.FLOWS
    serializer_class = GraphImportSerializer

    def get_instance(self, entity_id: int) -> Graph:
        return Graph.objects.filter(id=entity_id).first()

    def order_entries(self, entries: list[dict]) -> list[dict]:
        """Order the flows so a flow used as a subgraph is imported before the flows using it."""
        graph_map = {graph["id"]: graph for graph in entries}

        dependencies = defaultdict(set)

        for graph in entries:
            subgraph_ids = self._extract_subgraph_ids(graph)
            for subgraph_id in subgraph_ids:
                if subgraph_id in graph_map:
                    dependencies[graph["id"]].add(subgraph_id)

        return self._topological_sort(entries, dependencies)

    def _extract_subgraph_ids(self, graph_data: dict) -> list[int]:
        """Extract subgraph IDs from subgraph nodes"""
        subgraph_ids = []

        nodes = graph_data.get("nodes", [])
        for node in nodes:
            if node.get("node_type") == NodeType.SUBGRAPH_NODE and node.get("subgraph"):
                subgraph_ids.append(node["subgraph"])

        return subgraph_ids

    def _topological_sort(self, graphs: list[dict], dependencies: dict) -> list[dict]:
        """Sort graphs so dependencies come first.

        Kahn's algorithm over a reverse-dependency map, so the cost is linear in the
        number of flows and subgraph references: an import file may hold a very large
        number of flows, and this runs inside the import transaction.

        Flows with no dependency keep file order; a flow is placed as soon as everything
        it uses is placed, and flows unblocked by the same flow keep file order.
        """
        graph_map = {graph["id"]: graph for graph in graphs}

        dependents = defaultdict(list)
        in_degree = defaultdict(int)
        for graph_id, deps in dependencies.items():
            in_degree[graph_id] = len(deps)
            for dependency_id in deps:
                dependents[dependency_id].append(graph_id)

        queue = deque(graph for graph in graphs if in_degree[graph["id"]] == 0)
        sorted_graphs = []

        while queue:
            current = queue.popleft()
            sorted_graphs.append(current)

            # Popped, not read: a file that repeats a flow id must unblock its
            # dependents once, not once per copy.
            for dependent_id in dependents.pop(current["id"], ()):
                in_degree[dependent_id] -= 1
                if in_degree[dependent_id] == 0:
                    queue.append(graph_map[dependent_id])

        if len(sorted_graphs) != len(graphs):
            raise ValueError("Circular graph dependency detected!")

        return sorted_graphs

    def get_preview_data(self, instance: Graph) -> dict:
        return {"id": instance.id, "name": instance.name}

    def extract_dependencies_from_instance(self, instance: Graph) -> dict[str, list[int]]:
        deps = {}
        deps[EntityType.WEBHOOK_TRIGGER] = list(
            {
                *instance.webhook_trigger_node_list.values_list("webhook_trigger_id", flat=True),
                *instance.telegram_trigger_node_list.values_list("webhook_trigger_id", flat=True),
            }
        )
        deps[EntityType.GRAPH] = set(
            instance.subgraph_node_list.values_list("subgraph_id", flat=True)
        )
        deps[EntityType.LLM_CONFIG] = set()
        deps[EntityType.LABEL] = set(instance.labels.values_list("id", flat=True))
        for cdt_llm_config_ids in instance.classification_decision_table_node_list.values_list(
            "default_llm_config_id", "fallback_llm_config_id"
        ):
            deps[EntityType.LLM_CONFIG] |= set(cdt_llm_config_ids)
        deps[EntityType.LLM_CONFIG] |= set(
            ClassificationDecisionTablePrompt.objects.filter(cdt_node__graph=instance).values_list(
                "llm_config_id", flat=True
            )
        )
        deps[EntityType.LLM_CONFIG].discard(None)
        deps[EntityType.DECISION_CONFIG] = set(
            ClassificationDecisionTablePrompt.objects.filter(cdt_node__graph=instance).values_list(
                "decision_config_id", flat=True
            )
        )
        deps[EntityType.DECISION_CONFIG].discard(None)

        deps[EntityType.AGENT_DEFINITION] = set(
            instance.agent_node_list.values_list("agent_definition_id", flat=True)
        ) | set(instance.task_node_list.values_list("agent_definition_id", flat=True))
        deps[EntityType.AGENT_DEFINITION].discard(None)

        deps[EntityType.SURFACE] = set(
            Surface.objects.filter(agent_nodes__graph=instance).values_list("id", flat=True)
        ) | set(Surface.objects.filter(task_nodes__graph=instance).values_list("id", flat=True))

        deps[EntityType.PYTHON_CODE_TOOL] = (
            deps.get(EntityType.PYTHON_CODE_TOOL, set())
            | set(
                InlineSurfacePythonTool.objects.filter(
                    inline_surface__task_node__graph=instance
                ).values_list("python_tool_id", flat=True)
            )
            | set(
                AgentInlineSurfacePythonTool.objects.filter(
                    agent_inline_surface__agent_node__graph=instance
                ).values_list("python_tool_id", flat=True)
            )
        )

        deps[EntityType.MCP_TOOL] = (
            deps.get(EntityType.MCP_TOOL, set())
            | set(
                InlineSurfaceMcpTool.objects.filter(
                    inline_surface__task_node__graph=instance
                ).values_list("mcp_tool_id", flat=True)
            )
            | set(
                AgentInlineSurfaceMcpTool.objects.filter(
                    agent_inline_surface__agent_node__graph=instance
                ).values_list("mcp_tool_id", flat=True)
            )
        )

        # Every environment the flow's own code runs in, collected in one pass over
        # the graph. A full export walks this method and never the node strategies,
        # which collect the same environments for a partial export of single nodes.
        deps[EntityType.VENV] = (
            set(instance.python_node_list.values_list("python_code__venv_id", flat=True))
            | set(instance.webhook_trigger_node_list.values_list("python_code__venv_id", flat=True))
            | set(
                instance.classification_decision_table_node_list.values_list(
                    "pre_python_code__venv_id", flat=True
                )
            )
            | set(
                instance.classification_decision_table_node_list.values_list(
                    "post_python_code__venv_id", flat=True
                )
            )
        )
        deps[EntityType.VENV].discard(None)

        # Collections the flow's knowledge nodes and inline surfaces search. Like the
        # environments above, the node strategies collect the same for a partial export.
        deps[EntityType.SOURCE_COLLECTION] = (
            set(instance.knowledge_node_list.values_list("source_collection_id", flat=True))
            | set(
                InlineSurfaceKnowledge.objects.filter(
                    inline_surface__task_node__graph=instance
                ).values_list("collection_id", flat=True)
            )
            | set(
                AgentInlineSurfaceKnowledge.objects.filter(
                    agent_inline_surface__agent_node__graph=instance
                ).values_list("collection_id", flat=True)
            )
        )
        deps[EntityType.SOURCE_COLLECTION].discard(None)

        return deps

    def _entity_references(self, instance: Graph) -> dict[str, set[int]]:
        """Return the items with own rules the flow's nodes reference, by kind code.

        What a copy of the flow references anew: its subflows, agents, tools, knowledge
        sources, and the secrets its code declares and its Telegram triggers hold. No
        file: what a copy gives of files is lowered to what the copier holds instead
        (`FlowFilesCopy`), so a file the copier lacks an action on refuses nothing.
        """
        dependencies = self.extract_dependencies_from_instance(instance)
        references = {
            kind_code: set(dependencies.get(entity_type, ()))
            for entity_type, kind_code in _ENTITY_PERMISSION_KINDS.items()
        }
        references["secret"] = set(SecretCodeInspector.declared_in_graph(instance)) | set(
            instance.telegram_trigger_node_list.exclude(
                telegram_bot_api_key_secret=None
            ).values_list("telegram_bot_api_key_secret_id", flat=True)
        )
        return references

    def extract_org_scoped_dependencies(self, instance: Graph, org_id: int) -> dict:
        deps = self.extract_dependencies_from_instance(instance)
        carried_id = flow_cdt_source_default_llm_config_id(instance)
        if carried_id is not None:
            deps[EntityType.LLM_CONFIG].add(carried_id)
        return deps

    def export_entity(self, instance: Graph) -> dict:
        data = self.serializer_class(instance).data
        data["nodes"] = self._export_nodes(instance)
        data["labels"] = list(instance.labels.values_list("id", flat=True))
        return data

    def export_entity_org_scoped(self, instance: Graph, org_id: int) -> dict:
        """Export the flow with the default config its CDT nodes run on, for another organization.

        The plain `export_entity` stays without it: graph version snapshots use it, and a
        snapshot restores into the flow's own organization. See
        `tables.import_export.default_model_choices`.
        """
        data = self.export_entity(instance)
        flagged_cdt_nodes = [
            node
            for node in data["nodes"]
            if node["node_type"] == NodeType.CLASSIFICATION_DECISION_TABLE_NODE
            and node.get("use_default_llm_config")
        ]
        if not flagged_cdt_nodes:
            return data
        carried_id = flow_cdt_source_default_llm_config_id(instance)
        if carried_id is not None:
            for node in flagged_cdt_nodes:
                node[SOURCE_DEFAULT_LLM_CONFIG_KEY] = carried_id
        return data

    def create_entity(self, data: dict, id_mapper: IDMapper, **kwargs) -> Graph:
        preserve_uuids = kwargs.get("preserve_uuids", False)
        replace_existing = kwargs.get("replace_existing", False)
        import_labels = kwargs.get("import_labels", True)
        org_id = kwargs.get("org_id")
        import_data = data.copy()
        import_data["metadata"] = self.update_metadata(import_data["metadata"], id_mapper)

        imported_uuid = import_data.pop("uuid", None)
        replaced_graph = None
        if preserve_uuids and imported_uuid:
            # Graph.uuid is unique across all orgs and soft-deleted rows, so at most one
            # holder. It is locked so a concurrent delete cannot land between the
            # active check below and the replace; another org's flow is never written,
            # so it is never locked either.
            uuid_holder = (
                Graph.all_objects.select_for_update()
                .filter(uuid=imported_uuid, org_id=org_id)
                .first()
            )
            holder_is_active = uuid_holder is not None and uuid_holder.active
            if (uuid_holder is None and Graph.all_objects.filter(uuid=imported_uuid).exists()) or (
                holder_is_active and not id_mapper._may_reuse(uuid_holder)
            ):
                # A flow the importer cannot view lands as one of another organization:
                # never replaced, never told apart from one that is not there.
                logger.warning(
                    "Graph uuid {} is held by a flow of another organization or one the "
                    "importer cannot view; importing it with a new uuid instead",
                    imported_uuid,
                )
            elif holder_is_active and not replace_existing:
                # Sessions and delete_by_uuid resolve flows by uuid, so taking a live
                # flow's uuid would redirect them to the copy without an UPDATE check.
                logger.warning(
                    "Graph uuid {} is held by an active flow and replace is off; "
                    "importing it with a new uuid instead",
                    imported_uuid,
                )
            elif holder_is_active:
                self._assert_may_replace(id_mapper, uuid_holder, data)
                # Before anything is written. The replace gives every node a new runtime
                # name a waiting session's checkpoint cannot match, and an import has no
                # way to agree to stop those sessions.
                WaitingSessionsGuard().enforce([uuid_holder.pk], stop_waiting_sessions=False)
                replaced_graph = uuid_holder
            else:
                if uuid_holder:
                    # A soft-deleted flow of this org hands its uuid over to the import.
                    Graph.all_objects.filter(pk=uuid_holder.pk).update(uuid=uuid.uuid4())
                import_data["uuid"] = imported_uuid

        if replaced_graph is None and id_mapper._entity_permissions is not None:
            # A new flow has no actions of its own yet: the permissions for new items decide. A
            # replaced flow was asked Run on itself by `_assert_may_replace`.
            if TriggerNodeInspector.has_any_in_flow_entry(data):
                trigger_node_access.assert_user_may_recreate(kwargs.get("user"), org_id)
            approver_change_access.assert_user_may_import_new_flow(kwargs.get("user"), org_id, data)

        if "name" in import_data:
            other_flows = Graph.objects.filter(org_id=org_id)
            if replaced_graph is not None:
                other_flows = other_flows.exclude(pk=replaced_graph.pk)
            import_data["name"] = ensure_unique_identifier(
                base_name=data["name"],
                existing_names=other_flows.values_list("name", flat=True),
                max_length=Graph._meta.get_field("name").max_length,
            )

        nodes_data = import_data.pop("nodes", [])
        edges_data = import_data.pop("edge_list", [])
        self._discard_conditional_edges(import_data)
        labels_data = import_data.pop("labels", [])

        import_data["org"] = org_id
        serializer = self.serializer_class(instance=replaced_graph, data=import_data)
        serializer.is_valid(raise_exception=True)
        replaced_telegram_keys = []
        if replaced_graph is not None:
            replaced_telegram_keys = self._prepare_in_place_replace(replaced_graph)
            # The flow is updated in place, so it keeps its author, or the lack of one.
            graph = serializer.save()
        else:
            graph = serializer.save(created_by=resolve_author(kwargs.get("user")))

        # Register this graph's own GRAPH mapping immediately, keyed by its
        # real old exported id.
        old_id = data.get("id")
        if old_id is not None:
            id_mapper.map(
                EntityType.GRAPH,
                old_id,
                graph.id,
                was_created=True,
                replaced=replaced_graph is not None,
            )

        GraphOrganization.objects.get_or_create(graph=graph)

        self.recreate_graph_children(
            graph,
            {
                "nodes": nodes_data,
                "edge_list": edges_data,
            },
            id_mapper,
            old_graph_id=old_id,
            user=kwargs.get("user"),
            # Node uuids follow the flow: kept when the file replaces its flow in
            # place, new for a flow created by this import.
            keep_node_uuids=replaced_graph is not None,
        )
        if replaced_telegram_keys:
            self._restore_telegram_bot_keys(graph, replaced_telegram_keys, kwargs.get("user"))

        if import_labels:
            self._set_labels(graph, id_mapper, labels_data)

        if replaced_graph is not None:
            self._notify_editors_after_commit(graph, kwargs.get("user"))

        return graph

    def _notify_editors_after_commit(self, graph: Graph, user) -> None:
        """Tell editors open on a replaced flow that it changed, once the import commits.

        Same message version restore sends after its transaction; a rolled-back
        import sends nothing.
        """
        # The message names who saved; an internal call without a user has no one to name.
        if user is None:
            return
        graph_id, new_save_version = graph.pk, graph.save_version
        transaction.on_commit(
            lambda: GraphEditNotifier.notify_graph_saved(
                graph_id=graph_id,
                new_save_version=new_save_version,
                user=user,
                saved_at=timezone.now().isoformat(),
            ),
            # The import is already committed; a failed broadcast must not turn it into a 500.
            robust=True,
        )

    @staticmethod
    def _assert_may_replace(id_mapper: IDMapper, graph: Graph, flow_entry: dict) -> None:
        """Require Edit on a flow the import writes over, which the importer can view.

        Also Run on it when `flow_entry` holds trigger nodes or lists approvers: they land
        in this very flow. A trusted internal import checks nothing.

        Raises:
            EntityPermissionDeniedError: The importer lacks Edit on `graph`, named; the
                import's transaction rolls back, so nothing of the file is stored.
            FlowWithTriggerNodesRequiresUsePermissionError: The entry holds trigger
                nodes and the importer lacks Run on `graph`; rolled back the same way.
            ApproversNeedRunPermissionError: The entry lists approvers and the importer
                lacks Run on `graph`; rolled back the same way.
            ApproversNeedMemberViewPermissionError: The entry lists approvers and the
                importer lacks memberships:READ; rolled back the same way.
        """
        resolver = id_mapper._entity_permissions
        if resolver is None:
            return
        resolver.assert_can(kind_for("flow"), [graph.pk], Permission.UPDATE, not_found=NotFound())
        if TriggerNodeInspector.has_any_in_flow_entry(flow_entry):
            trigger_node_access._assert_may_recreate_into(resolver, graph)
        approver_change_access.assert_may_replace_flow(resolver, graph, flow_entry)

    def _prepare_in_place_replace(self, graph: Graph) -> list[tuple[int | None, int | None]]:
        """Back up a flow an import replaces, then empty it for the imported content.

        The Graph row itself is kept, so its sessions, versions, variables,
        storage links, flow assistant and the SubGraphNodes embedding it survive.

        Returns:
            (webhook trigger id, bot key id or None) of each Telegram trigger node the
            wipe removed, for the recreated nodes the import finds no working key for.
        """
        # Deferred: graph_versioning imports this module.
        from tables.graph_versioning.services import GraphVersioningService

        # The import carries no expected save_version, so bump unconditionally: an
        # editor still holding the old content then gets a conflict on its next save.
        Graph.objects.filter(pk=graph.pk).update(save_version=F("save_version") + 1)
        # The serializer saves this same instance next; its full save() would otherwise
        # write the old save_version back.
        graph.refresh_from_db()
        GraphVersioningService().save_version(
            graph=graph,
            name="Before import",
            description="Auto-backup created before an import replaced this flow",
        )
        replaced_telegram_keys = list(
            graph.telegram_trigger_node_list.values_list(
                "webhook_trigger_id", "telegram_bot_api_key_secret_id"
            )
        )
        self.wipe_graph_children(graph)
        # The imported nodes are numbered in source order right above the numbers the
        # wipe left behind (soft-deleted nodes), so 1..K when nothing survives.
        NodeNumberService().rewind_to_surviving_nodes(graph.id)
        return replaced_telegram_keys

    def _restore_telegram_bot_keys(
        self, graph: Graph, replaced_keys: list[tuple[int | None, int | None]], user
    ) -> None:
        """Give each recreated Telegram trigger node without a working key its predecessor's.

        A node whose key the import found in the organization keeps that one. A placeholder
        created for the file's name does not silence a bot that worked before: the old key
        takes its place, unless that one is a placeholder too or in the recycle bin.

        Old and new nodes pair up by webhook trigger: a bot is registered on its
        trigger's path, and the wipe keeps the trigger, so the recreated node lands
        on the same one. A key is carried only when exactly one old node (holding
        the key) and exactly one new node sit on the trigger. Otherwise (no trigger,
        or a shared one) the key is dropped with a warning; it is still in the
        "Before import" backup version, whose secret declarations re-link it when
        that version is restored.

        The key is linked with a plain save, past the secret Use checks, so a
        pinned-org principal (a plugin) gets it only when it may reference that secret:
        never the organization's own bot key.
        """
        principal = pinned_principal_of_user(user)
        old_keys_by_trigger: dict[int | None, list[int | None]] = defaultdict(list)
        for trigger_id, secret_id in replaced_keys:
            old_keys_by_trigger[trigger_id].append(secret_id)
        new_nodes_by_trigger: dict[int | None, list[TelegramTriggerNode]] = defaultdict(list)
        for node in graph.telegram_trigger_node_list.all():
            new_nodes_by_trigger[node.webhook_trigger_id].append(node)

        for trigger_id, secret_ids in old_keys_by_trigger.items():
            if not any(secret_ids):
                continue
            new_nodes = new_nodes_by_trigger.get(trigger_id, [])
            old_key_works = Secret.objects.filter(pk=secret_ids[0], is_placeholder=False).exists()
            nodes_without_key = [
                node
                for node in new_nodes
                if node.telegram_bot_api_key_secret_id is None
                or (old_key_works and node.telegram_bot_api_key_secret.is_placeholder)
            ]
            if new_nodes and not nodes_without_key:
                continue
            if trigger_id is None or len(secret_ids) > 1 or len(new_nodes) > 1:
                logger.warning(
                    "Graph {}: cannot tell which Telegram trigger node on webhook trigger {} "
                    "a bot key belongs to, so it was not carried over the import; set it "
                    "again or restore the 'Before import' version",
                    graph.id,
                    trigger_id,
                )
                continue
            if principal is not None and not principal.may_reference_secrets(
                frozenset({secret_ids[0]})
            ):
                logger.warning(
                    "Graph {}: the bot key of the Telegram trigger node on webhook trigger "
                    "{} was not carried over the import, as the importing credential may "
                    "not use it; set it again or restore the 'Before import' version",
                    graph.id,
                    trigger_id,
                )
                continue
            for node in nodes_without_key:
                link_imported_bot_key(node, secret_ids[0])

    def wipe_graph_children(self, graph: Graph) -> None:
        """Delete every node, note and edge of a graph, keeping the Graph row.

        Orphaned PythonCode rows are reclaimed by the post_delete signal cleanup
        in tables.signals.python_code_signals. Intentionally hard-deletes and is
        NOT routed through the soft-delete cascade (DeleteService): this replaces
        a graph's content (version restore, import replace), it does not delete
        the graph itself, so soft-delete semantics don't apply here. Do not "fix"
        this to go through .delete().
        """
        for relation_name in GRAPH_CHILD_RELATIONS:
            getattr(graph, relation_name).all().delete()

    def recreate_graph_children(
        self,
        graph: Graph,
        data: dict,
        id_mapper: IDMapper,
        is_partial: bool = False,
        old_graph_id: int | None = None,
        user=None,
        *,
        keep_node_uuids: bool,
        preserve_node_numbers: bool = False,
    ) -> IDMapper:
        """Create a graph's nodes and edges from exported data.

        `user` is the acting user, handed to every node strategy: it authors each new
        node and is recorded as its last editor, and references that need a permission
        check (e.g. a key-value table) gate on it. `None` means there is no acting user,
        so nodes get no author and no last edit.

        Args:
            keep_node_uuids: Give each node the uuid it carries in `data` (restore,
                in-place replace). When false, every node gets a new uuid, so the
                same data can be added to a graph twice. See `KeptNodeUuids` for
                the uuids that are not kept. A node's child rows whose primary key
                the client gives (a decision table's sections) keep theirs alike
                (`keep_client_given_ids` of the node strategies).
            preserve_node_numbers: Keep each node's stored number (version restore).
                When false, the nodes are numbered from the graph's counter in
                source order. See `_create_nodes` for the numbers that cannot be kept.
        """
        nodes_data = data.get("nodes", [])
        edges_data = data.get("edge_list", [])

        node_mapper = IDMapper()

        # Pass 1: create all nodes and build the old→new node ID mapping
        created_nodes = self._create_nodes(
            nodes_data,
            graph,
            node_mapper,
            id_mapper,
            old_graph_id,
            user,
            keep_node_uuids=keep_node_uuids,
            preserve_node_numbers=preserve_node_numbers,
        )

        # Pass 2: create edges with remapped node IDs,
        # then fix stale node-ID references in decision tables and metadata
        self._create_edges(edges_data, graph, node_mapper)
        self._remap_decision_table_references(graph, node_mapper)
        self._remap_classification_decision_table_references(graph, node_mapper)
        self._remap_human_approval_routes(graph, node_mapper)
        record_last_edits(created_nodes, user)

        # need only for versioning system
        return node_mapper

    def _export_nodes(self, instance: Graph) -> list:
        nodes = []

        for node_type, relation_name in NODE_RELATIONS.items():
            entity_type = NODE_TYPE_TO_ENTITY_TYPE[node_type]
            strategy = entity_registry.get_strategy(entity_type)

            node_queryset = getattr(instance, relation_name).all()

            for node in node_queryset:
                node_data = strategy.export_entity(node)
                node_data["node_type"] = node_type
                nodes.append(node_data)

        return nodes

    def _create_nodes(
        self,
        nodes_data: list,
        graph: Graph,
        node_mapper: IDMapper,
        id_mapper: IDMapper,
        old_graph_id: int | None = None,
        user=None,
        *,
        keep_node_uuids: bool,
        preserve_node_numbers: bool = False,
    ) -> list:
        supported_nodes = self._supported_nodes(
            sorted(
                nodes_data,
                key=lambda node_data: source_order_key(
                    node_data.get("node_number"), node_data.get("id")
                ),
            )
        )
        stored_numbers = [node_data.pop("node_number", None) for _, node_data in supported_nodes]
        if preserve_node_numbers:
            kept_numbers = NodeNumberService().keepable_numbers(graph.id, stored_numbers)
        else:
            kept_numbers = [None] * len(supported_nodes)
        # A node without a kept number is numbered from the graph's counter as it is
        # saved, and a kept number raises the counter. Creating the kept ones first and
        # then the rest in source order puts every counter number above all kept ones,
        # and renumbers #1, #4, #5 to the next three numbers in that order.
        nodes_to_create = sorted(
            zip(supported_nodes, kept_numbers, strict=True), key=lambda pair: pair[1] is None
        )
        kept_uuids = KeptNodeUuids(graph) if keep_node_uuids else None
        created_nodes = []

        for (entity_type, node_data), node_number in nodes_to_create:
            old_id = node_data.get("id")
            # Taken out even when it is not kept, so a node serializer that one day
            # accepts `uuid` cannot write it behind keep_node_uuids=False.
            node_uuid = node_data.pop("uuid", None)

            strategy = entity_registry.get_strategy(entity_type)
            # File access is never imported (the node serializers leave the picks out, the
            # inline surfaces leave their rows out): an imported node reaches no files. A
            # version restore writes its file access itself (`machine_file_access.versions`).

            # Node strategies resolve their parent graph via
            # id_mapper.get_or_none(GRAPH, node_data["graph"]). For a full-graph
            # import, create_entity already registered this graph's real GRAPH
            # mapping (old exported id -> graph.id) before calling us, so this
            # is a pure read below. For a partial import (old_graph_id is None,
            # e.g. pasting nodes into a pre-existing graph with no exported id
            # of its own), fall back to the graph's own current id and register
            # an identity mapping for it, exactly as before.
            node_data["graph"] = old_graph_id if old_graph_id is not None else graph.id
            if not id_mapper.has_mapping(EntityType.GRAPH, node_data["graph"]):
                id_mapper.map(EntityType.GRAPH, node_data["graph"], graph.id, was_created=False)

            # The graph's org: a node relinks to collections and other rows of that org.
            node = strategy.create_entity(
                node_data,
                id_mapper,
                user=user,
                node_number=node_number,
                org_id=graph.org_id,
                keep_client_given_ids=keep_node_uuids,
            )
            if node:
                created_nodes.append(node)

            if old_id and node:
                node_mapper.map(NODE_MAPPING_KEY, old_id, node.id)
            if kept_uuids is not None and node:
                kept_uuids.keep(node, node_uuid)

        if kept_uuids is not None:
            kept_uuids.save()

        return created_nodes

    @staticmethod
    def _supported_nodes(nodes_data: list) -> list[tuple[EntityType, dict]]:
        supported_nodes = []
        for node_data in nodes_data:
            node_type = node_data.pop("node_type")
            # Backwards compat: old exports used "NoteNode"
            if node_type == "NoteNode":
                node_type = "GraphNote"

            # Old archives contain node types that no longer exist, and a type can
            # still be mapped while its strategy is gone — hence both checks.
            # The edge passes drop anything that pointed at them.
            entity_type = NODE_TYPE_TO_ENTITY_TYPE.get(node_type)
            if entity_type is None or not entity_registry.has_strategy(entity_type):
                logger.warning(
                    "Skipping node id={} of unsupported node_type={} during import "
                    "(no longer supported)",
                    node_data.get("id"),
                    node_type,
                )
                continue
            supported_nodes.append((entity_type, node_data))
        return supported_nodes

    def _create_edges(self, edges_data: list, graph: Graph, id_mapper: IDMapper):
        for edge_data in edges_data:
            # An endpoint is unmapped when its node was skipped above (unsupported
            # type). Such an edge cannot be recreated — both columns are NOT NULL —
            # so drop it rather than raise "No mapping found for node:N".
            start_id = id_mapper.get_or_none(NODE_MAPPING_KEY, edge_data["start_node_id"])
            end_id = id_mapper.get_or_none(NODE_MAPPING_KEY, edge_data["end_node_id"])
            if start_id is None or end_id is None:
                logger.warning(
                    "Skipping edge {} -> {} during import: endpoint node was not imported",
                    edge_data["start_node_id"],
                    edge_data["end_node_id"],
                )
                continue

            edge_data["start_node_id"] = start_id
            edge_data["end_node_id"] = end_id

            serializer = EdgeImportSerializer(data=edge_data)
            serializer.is_valid(raise_exception=True)
            serializer.save(graph=graph)

    @staticmethod
    def _discard_conditional_edges(import_data: dict) -> None:
        """Drop conditional edges from an export made before they were removed."""
        conditional_edges = import_data.pop("conditional_edge_list", None)
        if conditional_edges:
            logger.info(
                "Dropping {} conditional edge(s) from imported flow {!r}: "
                "conditional edges are no longer supported",
                len(conditional_edges),
                import_data.get("name"),
            )

    def _remap_node_reference(self, old_node_id, node_mapper: IDMapper):
        """
        Resolve a stored node-id reference to its freshly-imported counterpart.

        Returns the remapped id when the referenced node was part of this import,
        otherwise ``None`` so the connection is dropped. Clearing is required for
        partial imports: a node imported on its own carries topology references
        (``default_next_node_id`` / ``next_error_node_id`` / group ``next_node_id``)
        that point to nodes outside the import scope. Keeping the raw id would
        silently wire the new node to an unrelated node in the target graph that
        happens to share that id.
        """
        if not old_node_id:
            return None
        return node_mapper.get_or_none(NODE_MAPPING_KEY, old_node_id)

    def _remap_decision_table_references(self, graph: Graph, node_mapper: IDMapper):
        # Only nodes created in this import — never touch pre-existing graph nodes,
        # whose references are valid as-is and must not be rewired.
        new_node_ids = set(node_mapper.get_new_ids(NODE_MAPPING_KEY))
        nodes = graph.decision_table_node_list.filter(id__in=new_node_ids)

        for dt_node in nodes:
            dt_node.default_next_node_id = self._remap_node_reference(
                dt_node.default_next_node_id, node_mapper
            )
            dt_node.next_error_node_id = self._remap_node_reference(
                dt_node.next_error_node_id, node_mapper
            )
            dt_node.save(update_fields=["default_next_node_id", "next_error_node_id"])

            for group in dt_node.condition_groups.all():
                new_id = self._remap_node_reference(group.next_node_id, node_mapper)
                if new_id != group.next_node_id:
                    group.next_node_id = new_id
                    group.save(update_fields=["next_node_id"])

    def _remap_classification_decision_table_references(self, graph: Graph, node_mapper: IDMapper):
        new_node_ids = set(node_mapper.get_new_ids(NODE_MAPPING_KEY))
        nodes = graph.classification_decision_table_node_list.filter(id__in=new_node_ids)

        for cdt_node in nodes:
            cdt_node.default_next_node_id = self._remap_node_reference(
                cdt_node.default_next_node_id, node_mapper
            )
            cdt_node.next_error_node_id = self._remap_node_reference(
                cdt_node.next_error_node_id, node_mapper
            )
            cdt_node.save(update_fields=["default_next_node_id", "next_error_node_id"])

            for group in cdt_node.condition_groups.all():
                new_id = self._remap_node_reference(group.next_node_id, node_mapper)
                if new_id != group.next_node_id:
                    group.next_node_id = new_id
                    group.save(update_fields=["next_node_id"])

    def _remap_human_approval_routes(self, graph: Graph, node_mapper: IDMapper):
        new_node_ids = set(node_mapper.get_new_ids(NODE_MAPPING_KEY))
        for node in graph.human_approval_node_list.filter(id__in=new_node_ids):
            for field_name in HumanApprovalNode.ROUTE_FIELDS:
                setattr(
                    node,
                    field_name,
                    self._remap_node_reference(getattr(node, field_name), node_mapper),
                )
            node.save(update_fields=list(HumanApprovalNode.ROUTE_FIELDS))

    def _set_labels(self, graph: Graph, id_mapper: IDMapper, label_ids: list) -> None:
        new_label_ids = [id_mapper.get(EntityType.LABEL, old_id) for old_id in label_ids]
        graph.labels.set(Label.objects.filter(id__in=new_label_ids, scope=Label.Scope.FLOW))

    def update_metadata(self, metadata: dict, id_mapper: IDMapper) -> dict:
        # TODO: Remove metadata when save functionality reworked
        metadata_copy = deepcopy(metadata)

        nodes = metadata_copy.get("nodes", [])
        for node in nodes:
            if node.get("type") == "telegram-trigger":
                node["data"]["telegram_bot_api_key"] = None

        return metadata_copy
