"""The export jobs `tables` owns: flows, sessions, flow nodes, decision tables, audit presets.

See `import_export.transfer_jobs.export_definitions` for what a definition is and how one
is added.
"""

import io

from django.db.models import Q, QuerySet
from import_export.archive import ExportArchiveWriter
from import_export.enums import EntityType
from import_export.export_exclusions import ExcludedEntityRecorder
from import_export.export_format_strategies import (
    ArchiveExportFormatStrategy,
    CsvExportFormatStrategy,
    write_json_envelope,
)
from import_export.models import TransferJob
from import_export.permissions import ExportAccessPolicy
from import_export.registry import entity_registry
from import_export.transfer_jobs.export_definitions import (
    EnvelopeExportDefinition,
    ExportArtifact,
    ExportJobDefinition,
    TransferJobError,
    TransferLane,
    in_org,
    register_export_definition,
)
from rbac.models.enums import Permission, ResourceType

from tables.import_export.export_tabular_projections.export_classification_decision_table_csv import (
    export_condition_groups_csv,
)
from tables.import_export.export_tabular_projections.session import SessionTabularProjection
from tables.import_export.services.partial_export_service import (
    LIST_KEY_TO_ENTITY_TYPE,
    GraphPartialExportService,
    NodeRef,
)
from tables.import_export.session_export_reader import ExportedSessions, iter_session_entries
from tables.models import AuditFilterPreset, ClassificationDecisionTableNode, Graph, Session
from tables.models.audit_filter_preset_models import AUDIT_PRESET_DOMAIN_RESOURCE_TYPES
from tables.models.user import User
from tables.utils.helpers import generate_file_name

SESSIONS_JSON_MEMBER = "sessions.json"
SESSIONS_CSV_MEMBER = "sessions.csv"


class AuditFilterPresetExportDefinition(EnvelopeExportDefinition):
    """Presets of one audit domain, the job's `domain`.

    Presets are a convenience over audit browsing: every action on them, export and
    download included, needs the domain's read right and nothing more. A preset of
    another domain is not found, like one of another organization.
    """

    def __init__(self):
        super().__init__(
            entity_type=EntityType.AUDIT_FILTER_PRESET,
            model=AuditFilterPreset,
            file_prefix="audit_filter_preset",
            plural_label="audit filter presets",
            scope=_audit_preset_scope,
            permission=Permission.READ,
        )

    def build_request(self, validated_data: dict) -> dict:
        return {**super().build_request(validated_data), "domain": validated_data["domain"]}

    def resource_type_for(self, request: dict) -> ResourceType:
        return AUDIT_PRESET_DOMAIN_RESOURCE_TYPES[request["domain"]]

    def selected_items(self, *, user: User, org_id: int, request: dict) -> QuerySet:
        return (
            super()
            .selected_items(user=user, org_id=org_id, request=request)
            .filter(domain=request["domain"])
        )


class SessionExportDefinition(ExportJobDefinition):
    """Sessions with their messages, as `sessions.json` or `sessions.csv`; never imported."""

    main_entity = TransferJob.MainEntity.SESSION
    file_prefix = "session"
    resource_type = ResourceType.FLOWS
    # A session follows its flow.
    _entity_permission_kind = "flow"
    _entity_permission_path = "graph"
    # One job may carry thousands of sessions with every message.
    lane = TransferLane.HEAVY
    plural_label = "sessions"

    def scoped_queryset(self, *, user: User, org_id: int) -> QuerySet:
        return Session.objects.visible_in_org(org_id)

    def build_request(self, validated_data: dict) -> dict:
        return {
            "ids": list(validated_data["ids"]),
            "export_format": validated_data["export_format"],
        }

    def display_name(self, selected: QuerySet, request: dict) -> str:
        # Never loads a session row: a session carries its flow's whole schema.
        ids = request["ids"]
        return f"Session {ids[0]}" if len(ids) == 1 else f"{len(ids)} {self.plural_label}"

    def item_name(self, instance) -> str:
        return f"Session {instance.pk}"

    def base_name(self, selected: QuerySet, request: dict) -> str:
        ids = request["ids"]
        return str(ids[0]) if len(ids) == 1 else f"bulk_{len(ids)}"

    def write_archive(
        self, job: TransferJob, selected: QuerySet, *, policy: ExportAccessPolicy, org_id: int
    ) -> ExportArtifact:
        # Written one session at a time: a job of thousands of sessions with all their
        # messages must not be held in the memory the web workers share. A session's
        # only dependencies are its own sub-sessions, each of which follows its own
        # flow: one of a flow the creator may not export is left out, named by its flow.
        exclusions = ExcludedEntityRecorder(policy, org_id)
        sessions = ExportedSessions.collect(
            selected,
            job.request["ids"],
            _admits_flow=lambda flow_id: exclusions.admits(EntityType.GRAPH, flow_id),
        )
        with ExportArchiveWriter() as writer:
            if job.request["export_format"] == "csv":
                projection = SessionTabularProjection()
                rows = projection.expand_in_session_order(
                    iter_session_entries(sessions.ids_by_session_id), sessions.tree_of
                )
                with (
                    writer.open_member(SESSIONS_CSV_MEMBER) as member,
                    io.TextIOWrapper(member, encoding="utf-8", newline="") as stream,
                ):
                    CsvExportFormatStrategy(projection).write_rows(rows, stream)
            else:
                with (
                    writer.open_member(SESSIONS_JSON_MEMBER) as member,
                    io.TextIOWrapper(member, encoding="utf-8", newline="") as stream,
                ):
                    write_json_envelope(
                        EntityType.SESSION,
                        iter_session_entries(sessions.depth_first_ids),
                        stream,
                    )
        return ExportArtifact(
            path=writer.path,
            base_name=self.base_name(selected, job.request),
            excluded=exclusions.excluded,
        )


class ClassificationDecisionTableExportDefinition(ExportJobDefinition):
    """One classification decision table node, as partial-export JSON or a readable CSV.

    The JSON is `export.json` holding what a partial export of the node holds, next
    to the wheels of the custom libraries its venvs install, so the archive imports
    into a flow through `partial-import`.
    """

    main_entity = TransferJob.MainEntity.CLASSIFICATION_DECISION_TABLE_NODE
    file_prefix = "CDT"
    resource_type = ResourceType.FLOWS
    # A node follows its flow.
    _entity_permission_kind = "flow"
    _entity_permission_path = "graph"
    plural_label = "decision tables"

    def scoped_queryset(self, *, user: User, org_id: int) -> QuerySet:
        return ClassificationDecisionTableNode.objects.filter(graph__org_id=org_id)

    def build_request(self, validated_data: dict) -> dict:
        return {
            "ids": list(validated_data["ids"]),
            "export_format": validated_data["export_format"],
        }

    def item_name(self, instance) -> str:
        return instance.node_name

    def write_archive(
        self, job: TransferJob, selected: QuerySet, *, policy: ExportAccessPolicy, org_id: int
    ) -> ExportArtifact:
        if job.request["export_format"] == "csv":
            node = selected.select_related(
                "graph", "default_llm_config__model", "fallback_llm_config__model"
            ).get()
            csv_name = generate_file_name(node.node_name, prefix=self.file_prefix)
            with ExportArchiveWriter() as writer:
                writer.add_bytes(
                    csv_name.removesuffix(".json") + ".csv",
                    export_condition_groups_csv(node).getvalue().encode(),
                )
            return ExportArtifact(path=writer.path, base_name=node.node_name)

        node = selected.get()
        result = GraphPartialExportService(entity_registry).export(
            [NodeRef(entity_type=EntityType.CLASSIFICATION_DECISION_TABLE_NODE, node_id=node.pk)],
            org_id=org_id,
            policy=policy,
        )
        if result.has_errors:
            raise TransferJobError("not_found", _partial_export_errors(result.errors))
        return ExportArtifact(
            path=ArchiveExportFormatStrategy().render_to_file(result),
            base_name=node.node_name,
            excluded=result.excluded,
        )


class FlowNodesExportDefinition(ExportJobDefinition):
    """Nodes picked in the flow editor with their dependencies, as `export.json` next
    to the wheels of the custom libraries their venvs install.

    The archive imports into a flow through `partial-import`. The job's `ids` hold
    the one flow the nodes belong to, which the job needs Export on; the node and edge
    ids are checked to be that flow's when it runs.
    """

    main_entity = TransferJob.MainEntity.FLOW_NODES
    file_prefix = "graph_nodes"
    resource_type = ResourceType.FLOWS
    _entity_permission_kind = "flow"
    plural_label = "flows"

    def scoped_queryset(self, *, user: User, org_id: int) -> QuerySet:
        return Graph.objects.filter(org_id=org_id)

    def build_request(self, validated_data: dict) -> dict:
        return {
            "ids": list(validated_data["ids"]),
            "nodes": {
                list_key: list(validated_data[list_key])
                for list_key in LIST_KEY_TO_ENTITY_TYPE
                if validated_data.get(list_key)
            },
            "edge_list": list(validated_data.get("edge_list", [])),
        }

    def display_name(self, selected: QuerySet, request: dict) -> str:
        node_count = sum(len(node_ids) for node_ids in request["nodes"].values())
        noun = "node" if node_count == 1 else "nodes"
        return f"{node_count} {noun} from {selected.get().name}"

    def item_name(self, instance) -> str:
        return instance.name

    def base_name(self, selected: QuerySet, request: dict) -> str:
        return f"nodes_{selected.get().name}"

    def write_archive(
        self, job: TransferJob, selected: QuerySet, *, policy: ExportAccessPolicy, org_id: int
    ) -> ExportArtifact:
        node_refs = [
            NodeRef(entity_type=LIST_KEY_TO_ENTITY_TYPE[list_key], node_id=node_id)
            for list_key, node_ids in job.request["nodes"].items()
            for node_id in node_ids
        ]
        result = GraphPartialExportService(entity_registry).export(
            node_refs,
            org_id=org_id,
            edge_ids=job.request["edge_list"],
            policy=policy,
            # Nodes and edges follow their own flow: one of another flow is not found.
            _graph_id=selected.get().pk,
        )
        if result.has_errors:
            raise TransferJobError("not_found", _partial_export_errors(result.errors))
        return ExportArtifact(
            path=ArchiveExportFormatStrategy().render_to_file(result),
            base_name=self.base_name(selected, job.request),
            excluded=result.excluded,
        )


def _partial_export_errors(errors: list[dict]) -> str:
    # Each error names only an id the creator sent, never a row of another org.
    return " ".join(error["error"] for error in errors)


def _audit_preset_scope(user: User, org_id: int) -> Q:
    # A colleague's private preset is not the caller's to see, let alone export.
    return Q(org_id=org_id) & (Q(is_shared=True) | Q(created_by=user))


def register_tables_export_definitions() -> None:
    """Register the export job of every entity `tables` exports; called from its `ready()`."""
    for definition in (
        EnvelopeExportDefinition(
            entity_type=EntityType.GRAPH,
            model=Graph,
            file_prefix="flow",
            plural_label="flows",
            scope=in_org,
            lane=TransferLane.HEAVY,
            carries_knowledge_flag=True,
        ),
        AuditFilterPresetExportDefinition(),
        SessionExportDefinition(),
        ClassificationDecisionTableExportDefinition(),
        FlowNodesExportDefinition(),
    ):
        register_export_definition(definition.main_entity, definition)
