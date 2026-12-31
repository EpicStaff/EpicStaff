from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TypedDict

from django.db import transaction
from import_export.constants import IMPORT_VERSION
from import_export.id_mapper import IDMapper
from import_export.permissions import _ENTITY_PERMISSION_KINDS
from rbac.access.entity_permissions.reference_guard import EntityReferenceGuard
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.authorship import record_last_edit

from tables.graph_versioning.manager import GraphVersioningManager
from tables.import_export.serializers.human_approval_node import APPROVER_MEMBER_EMAILS_FIELD
from tables.models import (
    Graph,
    GraphVersion,
    Label,
    PythonCode,
)
from tables.models.python_models import linked_secrets_prefetch
from tables.node_types import NodeType
from tables.services.approvals.waiting_sessions import WaitingSessionsGuard
from tables.services.checked_save_locks import lock_flow, lock_org_checked_saves
from tables.services.machine_file_access.ceiling import (
    _ceiling_for_user,
    _ceiling_holding_everything,
    _render_file_access_warning,
)
from tables.services.machine_file_access.copying import FlowFilesCopy
from tables.services.machine_file_access.version_restore import VersionFileAccessRestore
from tables.services.machine_file_access.versions import (
    VersionFileAccess,
    _drop_rows_of_missing_files,
    _show_only_viewable_files_of,
)
from tables.services.secrets.python_code_sites import GRAPH_PYTHON_CODE_SITES
from tables.services.secrets.secret_code_inspector import SecretCodeInspector
from tables.services.secrets.secret_use_checks import _CODE_FIELDS, _changed_code_field
from tables.services.secrets.secret_use_service import SecretActor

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
        filter_warnings: Warnings produced while filtering.
    """

    converted_snapshot: dict
    filtered_snapshot: dict
    available_dependencies: dict[str, list[int]]
    filter_warnings: tuple[dict, ...]


# The dependencies of a version that are items a role holds actions on: kind code by
# `EntityType` value. A source collection is not in the version's checked manifest (no
# model there): it is relinked by id while the nodes are written, through `_id_mapper`.
_DEPENDENCY_KINDS = {
    entity_type.value: kind_code for entity_type, kind_code in _ENTITY_PERMISSION_KINDS.items()
}


class _VersionReferences:
    """What a user may bring back of the items a version references.

    Writing a version's nodes into a flow starts a reference to every dependency it
    keeps, except those the flow references already. A new one the user cannot view is
    restored as a missing one is: its node is dropped or its link cleared, with the
    same warning. One in view still needs the kind's reference action (a subflow: Run).

    The secrets the version's code declares, and the bot tokens of its Telegram
    triggers, are linked again by name, each asked on its own as an edit of the flow
    would ask it:

    - a secret a node's code declares now needs nothing, unless the restore changes
      that code: then it needs Use, as changing that code by an edit would. Held is
      asked of that code alone, as an edit asks it: a secret another node declares is
      a new reference here;
    - a bot token is held when any trigger of the flow holds it now;
    - a new reference needs Use when the user can view the secret, or the flow holds it
      elsewhere; one out of sight that the flow does not hold is linked to nothing, with
      a deleted one's warning.

    Args:
        already_referenced: The live flow's dependencies, by `EntityType` value; empty
            for a new flow.
        already_linked_secret_ids: The secrets the live flow's code declares and its
            Telegram triggers hold; empty for a new flow.
        held_bot_token_ids: The secrets the live flow's Telegram triggers hold.
        live_code: The live flow's code, by the node's uuid and the code field holding
            it, with its declared secrets prefetched; empty for a new flow.
    """

    def __init__(
        self,
        user,
        org_id: int,
        already_referenced: Mapping[str, Iterable[int]],
        already_linked_secret_ids: Iterable[int] = (),
        held_bot_token_ids: Iterable[int] = (),
        live_code: Mapping[tuple[str, str], PythonCode] = MappingProxyType({}),
    ):
        self._resolver = EntityPermissionResolver.for_user(user, org_id)
        self._org_id = org_id
        self._already = {
            type_value: set(already_referenced.get(type_value, ()))
            for type_value in _DEPENDENCY_KINDS
        }
        self._already_linked_secret_ids = frozenset(already_linked_secret_ids)
        self._held_bot_token_ids = frozenset(held_bot_token_ids)
        self._live_code = live_code
        # One read of the organization's secrets serves every secret check of the write.
        self._secret_actor = SecretActor.for_user(user, org_id)

    def move_hidden_to_missing(self, dependencies: dict) -> None:
        """Move each new dependency the user cannot view from `available` to `missing`; one query per kind."""
        available, missing = dependencies["available"], dependencies["missing"]
        for type_value, kind_code in _DEPENDENCY_KINDS.items():
            new_ids = set(available.get(type_value) or ()) - self._already[type_value]
            if not new_ids:
                continue
            viewable = self._resolver._viewable_ids(kind_for(kind_code), new_ids)
            hidden = new_ids - viewable
            available[type_value] = [i for i in available[type_value] if i not in hidden]
            missing[type_value] = [*(missing.get(type_value) or ()), *sorted(hidden)]

    def _id_mapper(self) -> IDMapper:
        """A mapper for writing the version's nodes: it relinks only what the user may reference.

        A collection a node names by id comes back when the user may view it or the
        flow holds it now; otherwise the link is dropped, as for a deleted collection.
        The node strategies then require each kept reference's action, except on what
        the flow holds now.
        """
        return IDMapper._for_importer(
            self._resolver,
            already_referenced={
                kind: self._already[type_value] for type_value, kind in _DEPENDENCY_KINDS.items()
            },
        )

    def _may_link_secret(self, secret) -> bool:
        """Whether a secret that still exists may be linked again: held now, or in the user's sight."""
        if secret.pk in self._already_linked_secret_ids:
            return True
        return not self._secret_actor.permissions.not_viewable([secret.pk])

    def _assert_may_reference_secrets(
        self, declarations: dict | None, restored_nodes: list[dict]
    ) -> None:
        """Require Use on each secret the restored nodes reference anew, or under new code.

        Only declarations of nodes that are restored count. One query for the secrets
        the names resolve to, one for the user's actions on those to check.

        Args:
            declarations: The version's `secret_declarations`.
            restored_nodes: The snapshot's nodes the restore writes.

        Raises:
            EntityPermissionDeniedError: Names the secrets refused (at most
                `NAMED_DENIED_LIMIT`); one out of the user's sight (held by the flow,
                under code the restore changes) without its id.
        """
        declarations = declarations or {}
        nodes_by_id = {node["id"]: node for node in restored_nodes}
        declared_by_code = [
            (nodes_by_id[int(node_id)], code_field, names)
            for node_id, names_by_code_field in (declarations.get("nodes") or {}).items()
            if int(node_id) in nodes_by_id
            for code_field, names in names_by_code_field.items()
        ]
        bot_token_names = [
            name
            for node_id, name in (declarations.get("telegram") or {}).items()
            if int(node_id) in nodes_by_id
        ]
        names = {name for _, _, names in declared_by_code for name in names}
        names |= set(bot_token_names)
        if not names:
            return
        resolved, _ = GraphVersioningManager._resolve_names(
            names=sorted(names), org_id=self._org_id
        )
        secrets_by_name = {secret.name: secret for secret in resolved}
        checked = {
            secrets_by_name[name].pk
            for node, code_field, names in declared_by_code
            for name in names
            if name in secrets_by_name
            and self._code_needs_use(secrets_by_name[name], node, code_field)
        } | {
            secrets_by_name[name].pk
            for name in bot_token_names
            if name in secrets_by_name
            and secrets_by_name[name].pk not in self._held_bot_token_ids
            and self._may_link_secret(secrets_by_name[name])
        }
        EntityReferenceGuard(self._resolver).assert_may_reference({"secret": checked})

    def _code_needs_use(self, secret, node: dict, code_field: str) -> bool:
        """Whether restoring `node`'s `code_field`, declaring `secret`, asks Use on it.

        Held means declared by the live code of that very node and field.
        """
        live = self._live_code.get((str(node.get("uuid")), code_field))
        if live is not None and secret in live.linked_secrets():
            return self._code_changes(live, node.get(code_field))
        return self._may_link_secret(secret)

    @staticmethod
    def _code_changes(live: PythonCode, restored) -> bool:
        """Whether `restored`, a snapshot's code, runs other code than `live`.

        Fails closed: a missing code, or one without every field an edit compares,
        counts as changed.
        """
        if not isinstance(restored, dict) or any(key not in restored for key, _ in _CODE_FIELDS):
            return True
        return _changed_code_field(live, restored) is not None

    def assert_may_reference(self, available: Mapping[str, Iterable[int]]) -> None:
        """Refuse the write when a new dependency in view lacks its kind's reference action.

        Raises:
            EntityPermissionDeniedError: Names the refused items (at most
                `NAMED_DENIED_LIMIT`).
        """
        EntityReferenceGuard(self._resolver).assert_may_reference(
            {kind: available.get(type_value, ()) for type_value, kind in _DEPENDENCY_KINDS.items()},
            already_referenced={
                kind: self._already[type_value] for type_value, kind in _DEPENDENCY_KINDS.items()
            },
        )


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

        A new flow is a copy (`FlowFilesCopy`): each of the version's Flow files keeps only
        the actions ``user`` holds, a row left with none is kept too (it closes its item),
        and the picks follow the rows; each dropped action is a ``file_access_dropped`` warning. Its
        nodes' surfaces come back as they are: the lowered rows cap what they give.
        """
        source_graph = version.graph
        lock_org_checked_saves(source_graph.org_id)
        references = self._references_of(user, source_graph, into=None)
        prepared = self._prepare(version, references, user)
        if references is not None:
            references.assert_may_reference(prepared.available_dependencies)
            references._assert_may_reference_secrets(
                prepared.converted_snapshot.get("secret_declarations"),
                prepared.filtered_snapshot["nodes"],
            )
        warnings = list(prepared.filter_warnings)
        # Read before writing the nodes: recreating them consumes the snapshot's node dicts.
        file_access = VersionFileAccess.of(prepared.filtered_snapshot, source_graph.org_id)
        flow_files_copy = FlowFilesCopy.for_user(user, source_graph.org_id)

        graph_name = prepared.converted_snapshot.get("name", "Flow")
        id_mapper = IDMapper() if references is None else references._id_mapper()
        with id_mapper._writing():
            new_graph, node_mapper = self._manager.create_graph_from_snapshot(
                prepared.filtered_snapshot,
                prepared.available_dependencies,
                graph_name=graph_name,
                version_name=version.name,
                org_id=source_graph.org_id,
                user=user,
                _id_mapper=id_mapper,
            )
        flow_files_copy.copy_rows(file_access.permissions_by_file_id(), new_graph)
        flow_files_copy.copy_picks(file_access.picks_of_new_nodes(node_mapper))
        file_access.write_inline_rows(node_mapper)

        # Copy labels from source graph
        new_graph.labels.set(source_graph.labels.filter(scope=Label.Scope.FLOW))

        warnings.extend(
            self._manager.restore_secret_declarations(
                graph=new_graph,
                declarations=prepared.converted_snapshot.get("secret_declarations"),
                node_mapper=node_mapper,
                user=user,
                _may_link=None if references is None else references._may_link_secret,
            )
        )

        self._manager.change_old_warnings_ids(warnings, node_mapper)
        warnings.extend(map(_render_file_access_warning, flow_files_copy.dropped))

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
            ``warnings``: the dependency-filtering and secret-declaration warnings, keyed
            by those same ids.
            ``node_authorship``: each recorded node's author and last editor with their
            times, keyed by the version's original node ids (see
            ``GraphVersioningManager.resolve_node_authorship``); empty for a version
            saved before node authorship was recorded.
            ``resolved_secrets``: each name declared by a previewed node that a restore
            would re-link, mapped to its secret id (see
            ``GraphVersioningManager.resolve_secret_declarations``).
        """
        prepared = self._prepare(
            version, self._references_of(user, version.graph, into=version.graph), user
        )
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
        _show_only_viewable_files_of(snapshot, user, version.graph.org_id)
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

        The version's file access comes back as a save of the flow by ``user``
        (`VersionFileAccessRestore`): a change of the Flow files, a new pick, a change of a
        task or agent node's surfaces or of a node locked for ``user`` that they may not
        make refuses the restore (403).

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
        # The lock of the flow's save: a restore is a save of the flow.
        lock_flow(graph.pk, graph.org_id)
        Graph.increment_version_if_current(pk=graph.pk, expected=expected_save_version)

        references = self._references_of(user, graph, into=graph)
        prepared = self._prepare(version, references, user)
        if references is not None:
            references.assert_may_reference(prepared.available_dependencies)
            references._assert_may_reference_secrets(
                prepared.converted_snapshot.get("secret_declarations"),
                prepared.filtered_snapshot["nodes"],
            )
        WaitingSessionsGuard().enforce([graph.pk], stop_waiting_sessions=stop_waiting_sessions)
        # Read before applying: recreating the nodes consumes the snapshot's node dicts.
        file_access = VersionFileAccess.of(prepared.filtered_snapshot, graph.org_id)
        warnings = list(prepared.filter_warnings)

        auto_backup_id = None
        if backup:
            backup_version = self.save_version(
                graph=graph,
                name=_backup_version_name(version.name),
                description=f"Auto-backup created before restoring version #{version.id}",
            )
            auto_backup_id = backup_version.id

        # A restore is a save of the flow by the restorer. A call with no acting user is
        # internal (the restore endpoint always has one): no one's actions can be short.
        file_access_restore = VersionFileAccessRestore(
            graph,
            file_access,
            _ceiling_holding_everything(graph.org_id)
            if user is None
            else _ceiling_for_user(user, graph.org_id),
        )
        file_access_restore.check_before_nodes_are_written()

        id_mapper = IDMapper() if references is None else references._id_mapper()
        with id_mapper._writing():
            node_mapper = self._manager.apply_snapshot_to_graph(
                graph,
                prepared.filtered_snapshot,
                prepared.available_dependencies,
                user=user,
                _id_mapper=id_mapper,
            )
        file_access_restore.write_onto_restored_nodes(node_mapper)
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
                _may_link=None if references is None else references._may_link_secret,
            )
        )
        # Once every write of the restored nodes is done, their secret links included.
        file_access_restore.assert_locked_nodes_unchanged(node_mapper)

        self._manager.change_old_warnings_ids(warnings, node_mapper)

        return {
            "restored": True,
            "graph_id": graph.id,
            "warnings": warnings,
            "auto_backup_version_id": auto_backup_id,
        }

    def _references_of(self, user, source_graph: Graph, *, into: Graph | None):
        """What `user` may bring back of a version of `source_graph` into the flow `into`.

        None for a call without an acting user, which is internal: nothing is checked.
        """
        if user is None:
            return None
        if into is None:
            return _VersionReferences(user, source_graph.org_id, {})
        held_bot_tokens = set(
            into.telegram_trigger_node_list.exclude(telegram_bot_api_key_secret=None).values_list(
                "telegram_bot_api_key_secret_id", flat=True
            )
        )
        live_code = {
            (str(row.uuid), site.code_field): getattr(row, site.code_field)
            for site in GRAPH_PYTHON_CODE_SITES
            for row in site.model.objects.filter(graph=into)
            .select_related(site.code_field)
            .prefetch_related(linked_secrets_prefetch(site.code_field))
            if getattr(row, site.code_field) is not None
        }
        return _VersionReferences(
            user,
            source_graph.org_id,
            self._manager.collect_dependencies(into),
            already_linked_secret_ids=SecretCodeInspector.declared_in_graph(into) | held_bot_tokens,
            held_bot_token_ids=held_bot_tokens,
            live_code=live_code,
        )

    def _prepare(
        self, version: GraphVersion, references: _VersionReferences | None, user
    ) -> PreparedVersion:
        """Convert and filter the version's snapshot; its warnings name only what `user` could view."""
        dependencies_validation = self._manager.validate_dependencies(
            version.dependencies or {}, version.graph.org_id
        )
        if references is not None:
            references.move_hidden_to_missing(dependencies_validation)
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
            map(
                _render_file_access_warning,
                _drop_rows_of_missing_files(filtered_snapshot, version.graph.org_id, user),
            )
        )
        return PreparedVersion(
            converted_snapshot=converted_snapshot,
            filtered_snapshot=filtered_snapshot,
            available_dependencies=dependencies_validation["available"],
            filter_warnings=tuple(filter_warnings),
        )
