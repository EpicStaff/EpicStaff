from dataclasses import dataclass
from typing import TypedDict

from django.db import transaction
from import_export.constants import IMPORT_VERSION
from rbac.authorship import record_last_edit

from tables.graph_versioning.manager import GraphVersioningManager
from tables.import_export.serializers.human_approval_node import APPROVER_MEMBER_EMAILS_FIELD
from tables.models import (
    Graph,
    GraphVersion,
    Label,
)
from tables.node_types import NodeType
from tables.services.approvals.waiting_sessions import WaitingSessionsGuard
from tables.services.storage_grants.actor import GrantActor
from tables.services.storage_grants.flow_checks import (
    actions_granted_in_flows,
    assert_actor_holds,
)

# Graph-level ``metadata`` in snapshots saved before the secret FKs landed can carry node data
# with plaintext credentials (e.g. a Telegram trigger's bot key). The importer nulls them on the
# way in (``GraphStrategy.update_metadata``), but stored snapshots were never scrubbed.
# Keyed on field name, like migration 0211, so any depth and node type is covered.
_PLAINTEXT_SECRET_FIELD_NAMES = frozenset(
    {"telegram_bot_api_key", "api_key", "auth", "rt_api_key", "transcript_api_key"}
)


def _scrub_plaintext_secrets(value):
    if isinstance(value, dict):
        return {
            key: None if key in _PLAINTEXT_SECRET_FIELD_NAMES else _scrub_plaintext_secrets(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_scrub_plaintext_secrets(item) for item in value]
    return value


def _hide_approver_emails(snapshot_nodes: list[dict]) -> list[dict]:
    return [
        {
            **node,
            APPROVER_MEMBER_EMAILS_FIELD: [None]
            * len(node.get(APPROVER_MEMBER_EMAILS_FIELD) or []),
        }
        if node.get("node_type") == NodeType.HUMAN_APPROVAL_NODE
        else node
        for node in snapshot_nodes
    ]


def _backup_version_name(restored_name: str) -> str:
    # The restored version's name may already use the full column length.
    max_length = GraphVersion._meta.get_field("name").max_length
    prefix, suffix = "Before restore to '", "'"
    available = max_length - len(prefix) - len(suffix)
    if len(restored_name) > available:
        restored_name = restored_name[: available - 1] + "…"
    return f"{prefix}{restored_name}{suffix}"


@dataclass(frozen=True)
class PreparedVersion:
    """A version snapshot converted and filtered against the dependencies that still exist.

    Attributes:
        converted_snapshot: The stored snapshot upgraded to ``IMPORT_VERSION``, before
            any filtering. Still carries ``name``, ``secret_declarations``,
            ``node_authorship`` and ``node_last_edit``.
        filtered_snapshot: ``converted_snapshot`` with missing-dependency FKs nulled and
            unsupported nodes, plus the edges touching them, removed.
        available_dependencies: Dependency ids that still exist, keyed by
            ``EntityType.value``.
        filter_warnings: Warnings produced while filtering, and one per link kept to a model
            config in the recycle bin.
    """

    converted_snapshot: dict
    filtered_snapshot: dict
    available_dependencies: dict[str, list[int]]
    filter_warnings: tuple[dict, ...]


class VersionPreview(TypedDict):
    snapshot: dict
    warnings: list[dict]
    node_authorship: dict[str, dict]
    resolved_secrets: dict[str, int]


class GraphVersioningService:
    def __init__(self):
        self._manager = GraphVersioningManager()

    @transaction.atomic
    def save_version(self, graph: Graph, name: str, description: str = "") -> GraphVersion:
        """Create a named version snapshot of the given graph.

        Records every node's author and last edit as they are, and changes none: saving
        a version is not an edit of the graph.
        """
        snapshot = self._manager.create_snapshot(graph)
        snapshot["version"] = IMPORT_VERSION
        snapshot["secret_declarations"] = self._manager.collect_secret_declarations(graph=graph)
        snapshot["node_authorship"] = self._manager.collect_node_authorship(graph=graph)
        snapshot["node_last_edit"] = self._manager.collect_node_last_edits(graph=graph)
        dependencies = self._manager.collect_dependencies(graph)

        return GraphVersion.objects.create(
            graph=graph,
            org_id=graph.org_id,
            name=name,
            description=description,
            snapshot=snapshot,
            dependencies=dependencies,
        )

    @transaction.atomic
    def create_graph_from_version(self, version: GraphVersion, user=None) -> dict:
        """
        Create a brand-new Graph from a version snapshot.
        The new graph is fully independent — own id/uuid, zero GraphVersion rows.
        ``user`` authors and last edits the new graph and every node in it; the
        version's recorded node authorship is not replayed.
        """
        source_graph = version.graph
        prepared = self._prepare(version)
        warnings = list(prepared.filter_warnings)
        warnings.extend(
            self._manager.storage_grant_capped_warnings(
                prepared.filtered_snapshot["nodes"],
                GrantActor.for_user(user, source_graph.org_id),
            )
        )

        graph_name = prepared.converted_snapshot.get("name", "Flow")
        new_graph, node_mapper = self._manager.create_graph_from_snapshot(
            prepared.filtered_snapshot,
            prepared.available_dependencies,
            graph_name=graph_name,
            version_name=version.name,
            org_id=source_graph.org_id,
            user=user,
        )

        # Copy labels from source graph
        new_graph.labels.set(source_graph.labels.filter(scope=Label.Scope.FLOW))

        warnings.extend(
            self._manager.restore_secret_declarations(
                graph=new_graph,
                declarations=prepared.converted_snapshot.get("secret_declarations"),
                node_mapper=node_mapper,
                user=user,
            )
        )

        self._manager.change_old_warnings_ids(warnings, node_mapper)

        return {
            "created": True,
            "graph_id": new_graph.id,
            "warnings": warnings,
        }

    def preview_version(
        self, version: GraphVersion, user=None, *, show_approver_emails: bool = False
    ) -> VersionPreview:
        """Return the snapshot that restoring or creating a graph from ``version`` would apply.

        Runs the same conversion and dependency filtering as ``restore_version`` and
        ``create_graph_from_version``, then stops: nothing is persisted and no ids are
        consumed. Only reads the database, to check which dependencies, secrets and
        Key-Value tables still exist.

        Secret declarations are resolved by name in the version graph's organization, as a
        restore re-links them, without a permission check and without writing: a declared
        name that no longer resolves gets the ``secret_declaration_dropped`` warning a
        restore would report, and one that resolves to a secret in the recycle bin gets the
        restore's ``secret_in_recycle_bin`` warning. Declarations of nodes the filtering removed are not reported
        (the node's own filter warning covers them), while a restore also lists each name
        lost with such a node, so the two warning lists do not match one-to-one.

        Credential-named fields in the graph-level ``metadata`` are nulled, since old
        snapshots can hold them in plaintext. The recorded ``node_authorship`` and
        ``node_last_edit`` move out of the snapshot into ``node_authorship``, their users
        loaded in one query.

        Key-Value nodes carry the live id of the table a restore by ``user`` would bind, not
        the stored id (see ``GraphVersioningManager.bind_key_value_tables``).

        Unless ``show_approver_emails`` is set, each email in a Human approval node's
        ``approver_member_emails`` becomes ``None``: the approvers are org members, whom only
        a caller with READ on memberships may see, but the count still shows. The stored
        snapshot keeps the emails for the restore.

        Returns:
            ``snapshot``: the filtered snapshot, with the version's original node ids.
            ``warnings``: the dependency-filtering, recycle-bin config and
            secret-declaration warnings, keyed by those same ids.
            ``node_authorship``: each recorded node's author and last editor with their
            times, keyed by the version's original node ids (see
            ``GraphVersioningManager.resolve_node_authorship``); empty for a version
            saved before node authorship was recorded.
            ``resolved_secrets``: each name declared by a previewed node that a restore
            would re-link, mapped to its secret id (see
            ``GraphVersioningManager.resolve_secret_declarations``).
        """
        prepared = self._prepare(version)
        resolved_secrets, secret_warnings = self._manager.resolve_secret_declarations(
            declarations=prepared.converted_snapshot.get("secret_declarations"),
            snapshot_nodes=prepared.filtered_snapshot["nodes"],
            org_id=version.graph.org_id,
        )
        snapshot = {
            **prepared.filtered_snapshot,
            "nodes": self._manager.bind_key_value_tables(
                prepared.filtered_snapshot["nodes"], version.graph.org_id, user
            ),
        }
        if not show_approver_emails:
            snapshot["nodes"] = _hide_approver_emails(snapshot["nodes"])
        if "metadata" in snapshot:
            snapshot = {**snapshot, "metadata": _scrub_plaintext_secrets(snapshot["metadata"])}
        recorded_authorship = snapshot.pop("node_authorship", None)
        recorded_last_edits = snapshot.pop("node_last_edit", None)
        return {
            "snapshot": snapshot,
            "warnings": [*prepared.filter_warnings, *secret_warnings],
            "node_authorship": self._manager.resolve_node_authorship(
                recorded_authorship=recorded_authorship,
                recorded_last_edits=recorded_last_edits,
            ),
            "resolved_secrets": resolved_secrets,
        }

    @transaction.atomic
    def restore_version(
        self,
        version: GraphVersion,
        *,
        expected_save_version: int,
        backup: bool = False,
        user=None,
        stop_waiting_sessions: bool = False,
    ) -> dict:
        """
        Restore a graph to the state captured in ``version``.

        A restore gives every node a new runtime name, so the flow's sessions waiting for
        approval could never resume: without ``stop_waiting_sessions`` the restore is
        refused while any waits (``WaitingSessionsExistError``); with it they are stopped.

        The entire operation runs inside a single ``@transaction.atomic`` block.
        Any exception raised during restoration rolls back all database changes —
        including the auto-backup row — and propagates to the caller; the dict is
        never returned in that case.

        Parameters
        ----------
        version:
            The ``GraphVersion`` snapshot to restore from.
        backup:
            When ``True``, a named ``GraphVersion`` snapshot of the *current*
            graph state is created before the restore takes place, so the
            caller can undo the operation if needed.
        user:
            The acting user: it last edits the graph and gates re-binding of key-value
            tables. It never becomes an author, of the graph or of a node, nor a node's
            last editor. A version's recorded ``node_authorship`` and ``node_last_edit``
            are replayed verbatim, without re-checking membership (removing a member,
            revoking a superadmin or deleting a user scrubs them from the snapshots of
            every organization they no longer belong to); a node with no recorded
            author or last edit is restored without one. When ``None``, no last edit is
            recorded.

        Returns
        -------
        dict with keys:

        - ``restored`` (bool): always ``True`` when returned.
        - ``graph_id`` (int): primary key of the graph that was restored.
        - ``warnings`` (list): dependency warnings produced during restoration
          (e.g. nodes whose dependencies were not found and were therefore
          skipped/fk nulled from the snapshot).
        - ``auto_backup_version_id`` (int | None): primary key of the
          auto-backup ``GraphVersion`` row created when ``backup=True``.
          This key is ``None`` when ``backup=False``. Because the method is
          atomic, if it is present and non-None the transaction has committed
          successfully and the ID is a valid database row.
        """
        graph = version.graph
        Graph.increment_version_if_current(pk=graph.pk, expected=expected_save_version)

        prepared = self._prepare(version)
        # Restoring replaces every node, and the grants of the version are capped to what the
        # user may hand out (`apply_snapshot_to_graph`), so a version from before grants, whose
        # missing boxes read as ticked, restores for a user who lacks one of them, with that
        # box off. What the restore still needs is stricter than the steering rule: every box
        # ticked anywhere in the current flow. A restore replaces every node's code, so the
        # restorer must hold every grant the flow's code currently runs with.
        required = actions_granted_in_flows([graph.id])
        # A call with no acting user is internal (the restore endpoint always has one) and
        # has no one whose permissions could be short.
        if user is not None:
            assert_actor_holds(GrantActor.for_user(user, graph.org_id), required)
        WaitingSessionsGuard().enforce([graph.pk], stop_waiting_sessions=stop_waiting_sessions)
        warnings = list(prepared.filter_warnings)
        # Before applying: recreating the nodes consumes the snapshot's node dicts.
        warnings.extend(
            self._manager.storage_grant_capped_warnings(
                prepared.filtered_snapshot["nodes"], GrantActor.for_user(user, graph.org_id)
            )
        )

        auto_backup_id = None
        if backup:
            backup_version = self.save_version(
                graph=graph,
                name=_backup_version_name(version.name),
                description=f"Auto-backup created before restoring version #{version.id}",
            )
            auto_backup_id = backup_version.id

        node_mapper = self._manager.apply_snapshot_to_graph(
            graph, prepared.filtered_snapshot, prepared.available_dependencies, user=user
        )
        self._manager.restore_node_authorship(
            graph=graph,
            recorded_authorship=prepared.converted_snapshot.get("node_authorship"),
            node_mapper=node_mapper,
        )
        self._manager.restore_node_last_edits(
            graph=graph,
            recorded_last_edits=prepared.converted_snapshot.get("node_last_edit"),
            node_mapper=node_mapper,
        )
        record_last_edit(graph, user)

        warnings.extend(
            self._manager.restore_secret_declarations(
                graph=graph,
                declarations=prepared.converted_snapshot.get("secret_declarations"),
                node_mapper=node_mapper,
                user=user,
            )
        )

        self._manager.change_old_warnings_ids(warnings, node_mapper)

        return {
            "restored": True,
            "graph_id": graph.id,
            "warnings": warnings,
            "auto_backup_version_id": auto_backup_id,
        }

    def _prepare(self, version: GraphVersion) -> PreparedVersion:
        dependencies_validation = self._manager.validate_dependencies(
            version.dependencies or {}, version.graph.org_id
        )
        # Must run before conversion: it mutates version.snapshot in place, so a
        # v4-or-earlier snapshot's synthetic venv ids would otherwise look "recorded".
        self._manager.resolve_venv_availability(
            version.snapshot, dependencies_validation["available"], version.graph.org_id
        )
        converted_snapshot = self._manager.convert_snapshot_to_current_version(version.snapshot)
        filtered_snapshot, filter_warnings = self._manager.filter_snapshot(
            converted_snapshot,
            dependencies_validation["missing"],
            dependencies_validation["available"],
        )
        filter_warnings.extend(
            self._manager.binned_config_warnings(
                filtered_snapshot["nodes"], dependencies_validation["available"]
            )
        )
        return PreparedVersion(
            converted_snapshot=converted_snapshot,
            filtered_snapshot=filtered_snapshot,
            available_dependencies=dependencies_validation["available"],
            filter_warnings=tuple(filter_warnings),
        )
