from collections.abc import Callable
from functools import lru_cache, partial
from uuid import UUID

from django.apps import apps
from django.db import IntegrityError, transaction
from django.db.models import Model, Prefetch, prefetch_related_objects
from rbac.authorship import LAST_EDIT_TRACKER_CONTEXT_KEY, LastEditTracker
from tables.exceptions import BulkSaveValidationError, GraphSaveVersionConflictError
from tables.models import Graph, Secret
from tables.models.base_models import BaseGlobalNode, _flow_file_pick_fields
from tables.models.graph_models import Edge
from tables.serializers.graph_bulk_save_serializers import EdgeBulkSerializer
from tables.services.approvals.waiting_sessions import WaitingSessionsGuard
from tables.services.checked_save_locks import FLOW_LOCKED_CONTEXT_KEY, lock_flow
from tables.services.graph_bulk_save_service.data_types import (
    BuildSaveableResult,
    EdgeItemEnds,
    EdgeListValidationResult,
    NodeListValidationResult,
    NodeRef,
    ParsedNodeRef,
)
from tables.services.graph_bulk_save_service.edge_uniqueness_validator import (
    EDGE_PAIR_CONFLICT_MESSAGE,
    EdgeUniquenessValidator,
)
from tables.services.graph_bulk_save_service.node_uuid_validator import (
    TAKEN_UUID_MESSAGE,
    NodeUuidValidator,
)
from tables.services.graph_bulk_save_service.registry import (
    EDGE_DELETE_CONFIGS,
    NODE_TYPE_REGISTRY,
    NodeTypeConfig,
)
from tables.services.graph_bulk_save_service.save_errors import (
    NON_FIELD_ERRORS_KEY,
    BulkSaveErrors,
)
from tables.services.graph_bulk_save_service.saveables import (
    _EdgeSaveable,
    _NodeSaveable,
)
from tables.services.machine_file_access.ceiling import _ceiling_for_request
from tables.services.machine_file_access.errors import FLOW_FILES_KEY
from tables.services.machine_file_access.flow_file_pick_save import (
    FLOW_FILE_PICK_SAVE_CONTEXT_KEY,
    FlowFilePickSave,
)
from tables.services.machine_file_access.flow_file_save import FlowFileChanges, FlowFileSave
from tables.services.machine_file_access.node_lock import (
    NODE_FILE_ACCESS_LOCK_CONTEXT_KEY,
    NodeFileAccessLock,
)
from tables.services.machine_file_access.stored_rows import (
    _STORED_NODE_ROWS_CONTEXT_KEY,
    _StoredNodeRows,
)
from tables.services.node_number_service import NodeNumberService
from tables.services.secrets import SecretUseDeniedError
from tables.services.secrets.python_code_sites import GRAPH_PYTHON_CODE_SITES
from tables.services.secrets.request_actor import actor_from_request
from tables.services.secrets.secret_use_service import secret_use_service
from tables.validators.human_approval_node_validator import other_graph_error
from tables.validators.run_refusal_validator import node_run_refusals


def _stored_secret_prefetches(model) -> list[Prefetch]:
    """Prefetch, once for all of `model`'s rows, the secrets each of its PythonCodes links to.

    The secret Use check reads a node's stored PythonCode whenever the payload carries
    it, and its stored links when the payload changes `secret_ids` or the code, and
    always for a plugin's service account, which may write only rows whose links it may
    reference; without this it costs queries per node. Through
    `all_objects`, because the check counts a link to a binned secret as linked.
    These instances are used only to validate and save: the response is serialized
    from a fresh read of the graph, so nothing reads this cache expecting live
    secrets only.
    """
    return [
        Prefetch(f"{site.code_field}__secrets", queryset=Secret.all_objects.all())
        for site in GRAPH_PYTHON_CODE_SITES
        if site.model is model
    ]


class GraphBulkSaveService:
    """
    Two-pass bulk save:
        Pass 1  validate everything and collect saveables (no DB writes).
        Pass 2  execute deletions then saves atomically; nodes before edges
              so the temp_id -> real_id map is ready when edges are written.

    The flow's Flow files (`FLOW_FILES_KEY`) are validated in Pass 1 and written in
    Pass 2 after the deletions and before the nodes, under the delegation ceiling: a
    refusal there (403) rolls the whole save back. A node's picks are validated in
    Pass 1 against the rows the save leaves, so a node can pick a row the same save adds.
    A stored node locked for the saver (`NodeFileAccessLock`) may change only its
    position and connections; any other change of it is refused (403) once everything
    is written, and rolls the save back. Deleting it passes.

    Raises BulkSaveValidationError with every problem keyed by its list and item
    position (see `BulkSaveErrors`) if any entity fails validation. No DB writes
    happen in that case. An item error that can
    only be detected during Pass 2 (a node's nested child reference) is raised in
    the same shape, and the whole transaction is rolled back. A node uuid or edge pair
    constraint violation at write time is raised the same way, so it is never a 500.

    A node gets a last edit only when its own state changed (a move is not a node
    edit); the graph gets one when anything in it changed, moves and Flow files included.
    """

    # The active request, set per-invocation in save(). Threaded into every
    # node/edge serializer's context so org-scoped fields can resolve the active
    # org. Defaults to None so a helper called without save() denies (fail-safe).
    _request = None
    # Shared by every node/edge serializer of one save(); None without a request,
    # because a save without an acting user records no last edit.
    _last_edit_tracker: LastEditTracker | None = None

    @staticmethod
    @lru_cache(maxsize=1)
    def _get_global_node_models() -> tuple[type, ...]:
        """Return all concrete BaseGlobalNode subclasses. Cached for process lifetime."""
        return tuple(
            m for m in apps.get_models() if issubclass(m, BaseGlobalNode) and not m._meta.abstract
        )

    @transaction.atomic
    def save(
        self,
        graph: Graph,
        validated_input: dict,
        request=None,
        *,
        stop_waiting_sessions: bool = False,
    ) -> Graph:
        """Validate and write the whole payload, or nothing.

        Args:
            stop_waiting_sessions: The caller agreed that the save stops the flow's
                sessions waiting for approval; without it a valid save is refused while
                any waits (`WaitingSessionsExistError`).
        """
        # Thread the request so node/edge serializers can org-scope their FK
        # fields (e.g. SubGraphNode.subgraph). Without it those
        # fields deny all pks rather than falling back to an unfiltered queryset.
        self._request = request
        # Locked before anything is read, so every node is read and checked as the last
        # save of the flow, a single node's save included, left it.
        lock_flow(graph.pk, graph.org_id)
        expected_save_version = validated_input["save_version"]
        deleted_data = validated_input.get("deleted", {})
        all_errors = BulkSaveErrors()
        node_saveables: list[_NodeSaveable] = []
        edge_saveables: list = []
        flow_files_data = validated_input.get(FLOW_FILES_KEY)
        ceiling = _ceiling_for_request(request)
        flow_file_save = FlowFileSave(graph, ceiling)
        # The file access checks of every node read their stored rows together.
        self._stored_node_rows = _StoredNodeRows()
        # The stored nodes the save writes, by model, as Pass 1 loaded them.
        self._stored_nodes_to_save: dict[type[Model], list[Model]] = {}
        # Every stored node the save changes is judged by one lock, which compares the
        # locked ones once everything is written.
        self._node_file_access_lock = NodeFileAccessLock(
            ceiling, self._stored_node_rows.flow_files(graph.pk)
        )
        self._serializer_context = {
            "request": self._request,
            _STORED_NODE_ROWS_CONTEXT_KEY: self._stored_node_rows,
            FLOW_FILE_PICK_SAVE_CONTEXT_KEY: FlowFilePickSave(
                graph.pk,
                ceiling,
                pickable_file_ids=partial(flow_file_save.pickable_file_ids, flow_files_data),
            ),
            NODE_FILE_ACCESS_LOCK_CONTEXT_KEY: self._node_file_access_lock,
            FLOW_LOCKED_CONTEXT_KEY: True,
        }
        self._last_edit_tracker = LastEditTracker(request.user) if request is not None else None
        if self._last_edit_tracker is not None:
            self._serializer_context[LAST_EDIT_TRACKER_CONTEXT_KEY] = self._last_edit_tracker

        payload_temp_ids: set[str] = self._collect_payload_temp_ids(validated_input)
        write_flow_files = None

        # Pass 1: validate saving version
        if graph.save_version != expected_save_version:
            raise GraphSaveVersionConflictError(current_version=graph.save_version)

        # Every node is checked before the save is refused for lacking Use on a secret:
        # the refusal then names the secrets of all nodes, and any other error of the
        # save, a secret out of the caller's sight included, answers first. The block
        # ends before anything is written.
        with secret_use_service.one_write(actor_from_request(request)):
            # Pass 1: validate deletions
            deletion_errors = self._validate_deletions(graph, deleted_data)
            if deletion_errors:
                all_errors.add_section("deleted", deletion_errors)

            # Pass 1: validate nodes (driven by registry — no hardcoded lists)
            # {list_key: {item index: {route field: real routing target ids}}}, so a bad
            # routing ref is reported on the item, and the field, that holds it.
            routing_refs_by_item: dict[str, dict[int, dict[str | None, set[int]]]] = {}
            created_uuids: dict[str, list[tuple[int, UUID]]] = {}
            for config in NODE_TYPE_REGISTRY:
                incoming = validated_input.get(config.list_key, [])
                if not incoming:
                    continue
                # The content hash of each stored node, read by the last-edit tracker before
                # its write, names its graph and the rows it picks: loaded here for every
                # node at once.
                db_map = {
                    obj.id: obj
                    for obj in config.model_class.objects.filter(graph=graph)
                    .select_related("graph")
                    .prefetch_related(
                        *_stored_secret_prefetches(config.model_class),
                        *_flow_file_pick_fields(config.model_class),
                    )
                }
                result = self._validate_node_list(graph, incoming, config, db_map, payload_temp_ids)
                if result.created_uuids:
                    created_uuids[config.list_key] = result.created_uuids
                for index, problems in result.errors:
                    all_errors.add_item(config.list_key, index, problems)
                if not result.errors:
                    node_saveables.extend(result.node_saveables)
                    edge_saveables.extend(result.deferred_saveables)
                    if result.real_routing_node_ids_by_index:
                        routing_refs_by_item[config.list_key] = (
                            result.real_routing_node_ids_by_index
                        )

            # Pass 1: validate client-sent node uuids across all node lists and tables
            for list_key, index, problems in NodeUuidValidator().find_errors(
                graph, created_uuids, deleted_data
            ):
                all_errors.add_item(list_key, index, problems)

            # Pass 1: validate edges
            existing_node_ref_errors = []
            edge_refs_to_validate: set[int] = set()

            edge_result = self._validate_edge_list(
                graph,
                validated_input.get("edge_list", []),
                EdgeBulkSerializer,
                Edge,
                payload_temp_ids,
            )
            for index, problems in edge_result.errors:
                all_errors.add_item("edge_list", index, problems)
            for index, message in EdgeUniquenessValidator().find_errors(
                edge_result, validated_input, set(deleted_data.get("edge_ids") or [])
            ):
                all_errors.add_item("edge_list", index, message)
            if not edge_result.errors:
                edge_saveables.extend(edge_result.saveables)
                edge_refs_to_validate |= edge_result.real_node_ids

            # Batch-validate that every real (non-temp) edge endpoint and decision table
            # routing ref belongs to this graph. The message is the
            # same for a nonexistent and a foreign id, so existence never leaks.
            # A node deleted by this request still exists now but not after Pass 2,
            # so a reference to it counts as outside the graph too.
            all_real_refs = edge_refs_to_validate.union(
                *(
                    refs
                    for refs_by_index in routing_refs_by_item.values()
                    for refs_by_field in refs_by_index.values()
                    for refs in refs_by_field.values()
                )
            )
            if all_real_refs:
                invalid_ids = self._find_node_ids_outside_graph(all_real_refs, graph.id) | (
                    all_real_refs & self._collect_deleted_node_ids(deleted_data)
                )
                invalid_edge_refs = invalid_ids & edge_refs_to_validate
                if invalid_edge_refs:
                    existing_node_ref_errors.append(
                        f"Edge references node IDs not found in this graph: {sorted(invalid_edge_refs)}"
                    )
                for list_key, refs_by_index in routing_refs_by_item.items():
                    for index, refs_by_field in refs_by_index.items():
                        for field_name, refs in refs_by_field.items():
                            invalid_routing_refs = invalid_ids & refs
                            if invalid_routing_refs:
                                all_errors.add_item(
                                    list_key,
                                    index,
                                    self._routing_ref_error(field_name, invalid_routing_refs),
                                )
            if existing_node_ref_errors:
                all_errors.add_section("edge_list", existing_node_ref_errors)

            # Pass 1: validate the flow's Flow files
            if flow_files_data is not None:
                for index, problems in flow_file_save.validate(flow_files_data):
                    all_errors.add_item(FLOW_FILES_KEY, index, problems)
                write_flow_files = partial(flow_file_save.write, flow_files_data)

            all_errors.raise_if_any()

        # After validation: an invalid save is answered as invalid even while sessions wait.
        WaitingSessionsGuard().enforce([graph.pk], stop_waiting_sessions=stop_waiting_sessions)

        # Pass 2: atomic write
        try:
            self._execute_writes(
                graph,
                deleted_data,
                node_saveables,
                edge_saveables,
                expected_save_version,
                write_flow_files,
            )
        except IntegrityError as error:
            # Safety net. A node uuid conflict is not reachable by a current writer: the
            # save_version check already serialises them. StartNode and EndNode violate
            # their older one-per-graph index first, which stays a plain IntegrityError.
            # An edge pair conflict is reachable: stored edges that swap ends fail
            # when written one by one, which the pre-write check cannot see.
            # The atomic block rolls back every write of this request. Which node or
            # edge is at fault is not known here, so the error names none.
            if NodeUuidValidator.is_uuid_conflict(error):
                raise BulkSaveValidationError([TAKEN_UUID_MESSAGE]) from error
            if EdgeUniquenessValidator.is_edge_pair_conflict(error):
                raise BulkSaveValidationError(
                    {"edge_list": {NON_FIELD_ERRORS_KEY: [EDGE_PAIR_CONFLICT_MESSAGE]}}
                ) from error
            raise
        return graph

    def _validate_node_list(
        self,
        graph: Graph,
        incoming_list: list[dict],
        config: NodeTypeConfig,
        db_map: dict,
        payload_temp_ids: set[str],
    ) -> NodeListValidationResult:
        """Validate all items in one node list."""
        result = NodeListValidationResult()

        for index, item_data in enumerate(incoming_list):
            item_data = dict(item_data)
            # Checked on the item as the client sent it: the build below rewrites it in place.
            run_refusals = node_run_refusals(item_data)

            # The URL graph is the authority: a per-item graph would let an item
            # be written into (or moved to) another graph that skips the checks below.
            item_data["graph"] = graph.id

            item_id = item_data.get("id")
            temp_id = str(item_data.pop("temp_id", None) or "")  # wire-only, strip now

            if item_id is None:
                item_data.pop("id", None)
                build = self._build_saveable(config, item_data, payload_temp_ids)
            else:
                db_instance = db_map.get(item_id)
                if db_instance is None:
                    result.errors.append((index, f"id={item_id} not found in graph {graph.id}"))
                    continue

                item_data.pop("id", None)
                build = self._build_saveable(
                    config, item_data, payload_temp_ids, instance=db_instance
                )

            # Refusals are reported only on an item that otherwise builds; behind another
            # error they come back on the next save, once that error is fixed.
            if build.error:
                result.errors.append((index, build.error))
            else:
                if run_refusals:
                    result.errors.append((index, run_refusals))
                result.node_saveables.append(
                    _NodeSaveable(
                        build.inner_saveable,
                        temp_id or None,
                        config.list_key,
                        index,
                        config.model_class,
                    )
                )
                if build.created_uuid is not None:
                    result.created_uuids.append((index, build.created_uuid))
                if build.deferred_saveable is not None:
                    result.deferred_saveables.append(build.deferred_saveable)
                    routing_refs = build.deferred_saveable.real_routing_refs()
                    if any(routing_refs.values()):
                        result.real_routing_node_ids_by_index[index] = routing_refs

        return result

    def _build_saveable(
        self,
        config: NodeTypeConfig,
        data: dict,
        payload_temp_ids: set[str],
        instance=None,
    ) -> BuildSaveableResult:
        """Build one saveable via the config factory."""
        data, extra = config.saveable_factory.preprocess_data(data, payload_temp_ids)

        # Surface validation errors collected by preprocess_data (routing refs,
        # nested configs, ...) before attempting serializer construction.
        preprocess_errors = extra.get("preprocess_errors", [])
        if preprocess_errors:
            return BuildSaveableResult(error=preprocess_errors)

        s = (
            config.serializer_class(instance, data=data, context=self._serializer_context)
            if instance is not None
            else config.serializer_class(data=data, context=self._serializer_context)
        )
        if not s.is_valid():
            return BuildSaveableResult(error=s.errors)

        if config.secret_use_check is not None:
            try:
                config.secret_use_check(
                    actor_from_request(self._request), instance, s.validated_data
                )
            except SecretUseDeniedError as denial:
                return BuildSaveableResult(error=denial.field_errors())

        self._stored_node_rows.expect(config.model_class, instance, s.validated_data)
        if instance is not None:
            self._node_file_access_lock.expect(instance)
            self._stored_nodes_to_save.setdefault(config.model_class, []).append(instance)
        inner = config.saveable_factory.build(s, extra, instance)
        deferred = config.saveable_factory.build_deferred(inner, extra)
        return BuildSaveableResult(
            inner_saveable=inner,
            deferred_saveable=deferred,
            created_uuid=s.validated_data.get("uuid") if instance is None else None,
        )

    @staticmethod
    def _routing_ref_error(field_name: str | None, invalid_ids: set[int]):
        """The problem of routing refs outside the graph.

        A route stored in its own field (a Human approval node's) is reported on that
        field; a decision table's refs are reported on the item as a whole.
        """
        if field_name is None:
            return (
                "Decision table routing references node IDs not found in this graph: "
                f"{sorted(invalid_ids)}"
            )
        return {field_name: [other_graph_error(node_id) for node_id in sorted(invalid_ids)]}

    def _validate_edge_list(
        self,
        graph: Graph,
        incoming_list: list[dict],
        serializer_class,
        model_class,
        payload_temp_ids: set[str],
    ) -> EdgeListValidationResult:
        """Validate all Edge items."""
        result = EdgeListValidationResult()

        db_map = {obj.id: obj for obj in model_class.objects.filter(graph=graph)}
        result.stored_pairs_by_id = {
            edge_id: (edge.start_node_id, edge.end_node_id) for edge_id, edge in db_map.items()
        }

        for index, item_data in enumerate(incoming_list):
            item_data = dict(item_data)
            item_data["graph"] = graph.id

            item_id = item_data.get("id")

            start_parsed = self._parse_node_ref(
                item_data, "start_node_id", "start_temp_id", payload_temp_ids
            )
            end_parsed = self._parse_node_ref(
                item_data, "end_node_id", "end_temp_id", payload_temp_ids
            )

            ref_errors = [p.error for p in (start_parsed, end_parsed) if p.error]
            if ref_errors:
                result.errors.append((index, ref_errors))
                continue

            if start_parsed.ref and not start_parsed.ref.is_temp:
                result.real_node_ids.add(start_parsed.ref.value)
            if end_parsed.ref and not end_parsed.ref.is_temp:
                result.real_node_ids.add(end_parsed.ref.value)

            if item_id is None:
                item_data.pop("id", None)
                s = serializer_class(data=item_data, context=self._serializer_context)
                if not s.is_valid():
                    result.errors.append((index, s.errors))
                    continue
                result.saveables.append(
                    _EdgeSaveable(s, start_parsed.ref, end_parsed.ref, instance=None)
                )
                result.valid_item_ends.append(
                    EdgeItemEnds(index, start_parsed.ref, end_parsed.ref, edge_id=None)
                )
            else:
                db_instance = db_map.get(item_id)
                if db_instance is None:
                    result.errors.append((index, f"id={item_id} not found in graph {graph.id}"))
                    continue

                item_data.pop("id", None)
                s = serializer_class(db_instance, data=item_data, context=self._serializer_context)
                if not s.is_valid():
                    result.errors.append((index, s.errors))
                    continue
                result.saveables.append(
                    _EdgeSaveable(s, start_parsed.ref, end_parsed.ref, instance=db_instance)
                )
                result.valid_item_ends.append(
                    EdgeItemEnds(index, start_parsed.ref, end_parsed.ref, edge_id=item_id)
                )

        return result

    @staticmethod
    def _parse_node_ref(
        item_data: dict,
        id_field: str,
        temp_field: str,
        payload_temp_ids: set[str],
    ) -> ParsedNodeRef:
        """Extract and validate one node ref from edge data."""
        node_id = item_data.get(id_field)
        temp_id = item_data.get(temp_field)

        has_id = node_id is not None
        has_temp = temp_id is not None

        if has_id and has_temp:
            return ParsedNodeRef(
                error=f"Provide exactly one of {id_field} or {temp_field}, not both."
            )
        if not has_id and not has_temp:
            return ParsedNodeRef(error=f"One of {id_field} or {temp_field} is required.")

        if has_temp:
            temp_str = str(temp_id)
            if temp_str not in payload_temp_ids:
                return ParsedNodeRef(
                    error=(
                        f"{temp_field}={temp_str!r} does not match any temp_id "
                        f"in the node lists of this request."
                    )
                )
            return ParsedNodeRef(ref=NodeRef(is_temp=True, value=temp_str))

        return ParsedNodeRef(ref=NodeRef(is_temp=False, value=node_id))

    def _validate_deletions(self, graph: Graph, deleted_data: dict) -> list[str]:
        """Verify all IDs in deleted dict belong to this graph. Returns error strings."""
        errors = []
        # edges first, then nodes — matches deletion order
        for config in [*EDGE_DELETE_CONFIGS, *NODE_TYPE_REGISTRY]:
            ids = deleted_data.get(config.delete_key) or []
            if not ids:
                continue
            found_ids = set(
                config.model_class.objects.filter(id__in=ids, graph=graph).values_list(
                    "id", flat=True
                )
            )
            invalid_ids = set(ids) - found_ids
            if invalid_ids:
                errors.append(
                    f"{config.delete_key}: IDs {sorted(invalid_ids)} not found in graph {graph.id}"
                )
        return errors

    @staticmethod
    def _collect_payload_temp_ids(validated_input: dict) -> set[str]:
        """Return all temp_id strings present in every node list. Derived from registry."""
        temp_ids: set[str] = set()
        for config in NODE_TYPE_REGISTRY:
            for item in validated_input.get(config.list_key, []):
                tid = item.get("temp_id")
                if tid is not None:
                    temp_ids.add(str(tid))
        return temp_ids

    @staticmethod
    def _collect_deleted_node_ids(deleted_data: dict) -> set[int]:
        """Return the node ids this request deletes, across every node type."""
        return {
            node_id
            for config in NODE_TYPE_REGISTRY
            for node_id in deleted_data.get(config.delete_key) or []
        }

    @staticmethod
    def _find_node_ids_outside_graph(node_ids: set[int], graph_id: int) -> set[int]:
        """Return the subset of node_ids that are not a live BaseGlobalNode of graph_id.

        A nonexistent id, a node in the recycle bin and an id belonging to another
        graph (or organization) all count as outside, so callers cannot tell them
        apart. One query: a UNION over every node model's live `objects` manager.
        """
        if not node_ids:
            return set()

        node_models = GraphBulkSaveService._get_global_node_models()
        if not node_models:
            return node_ids

        # order_by() drops any Meta.ordering, which a UNION's parts can't carry.
        live_ids = [
            model.objects.filter(graph_id=graph_id, pk__in=node_ids)
            .order_by()
            .values_list("pk", flat=True)
            for model in node_models
        ]
        found_ids = set(live_ids[0].union(*live_ids[1:], all=True))

        return node_ids - found_ids

    def _execute_writes(
        self,
        graph: Graph,
        deleted_data: dict,
        node_saveables: list[_NodeSaveable],
        edge_saveables: list,
        expected_save_version: int,
        write_flow_files: Callable[[], FlowFileChanges] | None,
    ):
        """Atomically delete, then save the Flow files, then nodes, then edges.

        Args:
            write_flow_files: Checks the Flow files the save carries under the delegation
                ceiling and stores them; None when it carries none.
        """

        # check if graph was changed meanwhile editing
        Graph.increment_version_if_current(pk=graph.pk, expected=expected_save_version)
        self._assign_node_numbers(graph, node_saveables)

        temp_id_map: dict[str, int] = {}

        deleted_count = self._execute_deletions(graph, deleted_data)

        # Before the nodes, so a node can pick a row this save adds.
        flow_file_changes = write_flow_files() if write_flow_files is not None else None
        if flow_file_changes is not None and flow_file_changes.removed:
            self._reload_flow_file_picks()

        # Nodes first — populates temp_id_map for new nodes.
        for ns in node_saveables:
            ns.save(temp_id_map)

        # Edges second — temp refs resolved from the complete map.
        for es in edge_saveables:
            es.resolve_and_save(temp_id_map)

        # After the children and routing written outside the node serializers.
        self._node_file_access_lock.assert_locked_nodes_unchanged()
        self._record_last_edits(graph, edited=bool(deleted_count) or bool(flow_file_changes))

    def _reload_flow_file_picks(self) -> None:
        """Re-read the picks of the stored nodes the save writes, in one query per pick field.

        Call it once the Flow files write has deleted rows: their picks went with them,
        but the picks prefetched in Pass 1 still hold them, so a node would render a pick
        it no longer has as its state before its own write (the last-edit comparison).
        """
        for model, nodes in self._stored_nodes_to_save.items():
            pick_fields = _flow_file_pick_fields(model)
            if not pick_fields:
                continue
            for node in nodes:
                for field_name in pick_fields:
                    node._prefetched_objects_cache.pop(field_name, None)
            prefetch_related_objects(nodes, *pick_fields)

    @staticmethod
    def _assign_node_numbers(graph: Graph, node_saveables: list[_NodeSaveable]) -> None:
        """Give created numbered nodes one contiguous block above the counter.

        The client's optimistic badge (node_number_hint) is only an ordering key: the
        nodes are sorted by it (unhinted last, ties in registry then payload order) and
        take the block's numbers in that order. A hint never sets a number, so numbers
        stay contiguous from the counter and badges keep their relative order even when
        the registry saves node types in a fixed order or the editor deleted unsaved nodes.
        """
        created = [
            saveable for saveable in node_saveables if saveable.is_create and saveable.is_numbered
        ]
        created.sort(
            key=lambda saveable: (saveable.node_number_hint is None, saveable.node_number_hint or 0)
        )
        for saveable, number in zip(
            created, NodeNumberService().reserve(graph.id, len(created)), strict=True
        ):
            saveable.assigned_node_number = number

    def _execute_deletions(self, graph: Graph, deleted_data: dict) -> int:
        """Delete all requested entities in edges-before-nodes order; return the rows deleted."""
        deleted_count = 0
        for config in [*EDGE_DELETE_CONFIGS, *NODE_TYPE_REGISTRY]:
            ids = deleted_data.get(config.delete_key) or []
            if ids:
                rows = config.model_class.objects.filter(id__in=ids, graph=graph)
                if self._last_edit_tracker is not None:
                    # Watched before the delete: a deleted row's name can no longer be read.
                    for row in rows:
                        self._last_edit_tracker.watch_delete(row)
                deleted, _ = rows.delete()
                deleted_count += deleted
        return deleted_count

    def _record_last_edits(self, graph: Graph, *, edited: bool) -> None:
        """Record the last edits of the save.

        Args:
            edited: The save changed the graph by a write no serializer watched: a
                deletion, or its Flow files.
        """
        # Runs after every node, edge and deferred routing write, so nested child
        # rows and routing refs are part of each node's comparison.
        if self._last_edit_tracker is None:
            return
        if edited:
            self._last_edit_tracker.mark_edited(graph)
        self._last_edit_tracker.finish()
