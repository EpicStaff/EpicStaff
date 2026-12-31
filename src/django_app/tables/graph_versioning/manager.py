from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.db.models import Q
from import_export.constants import NODE_MAPPING_KEY
from import_export.enums import EntityType
from import_export.id_mapper import IDMapper
from import_export.version_conversions.base import VersionConverter
from proxies.sandbox.models import SandboxVenvBinding
from rbac.authorship import (
    RecordedLastEdit,
    record_last_edit,
    resolve_author,
    restore_last_edits,
)
from rbac.authorship.user_summary import USER_SUMMARY_FIELDS
from rbac.models import AuthorModel, LastEditTrackedModel, ResourceLastEdit
from rbac.scoping.fields import org_visible_q
from utils.logger import logger

from tables.graph_versioning.constants import (
    _BINNED_CONFIG_LABELS,
    _DEPENDENCY_ENTITY_TYPES,
    _DEPENDENCY_MODELS,
    _EXCLUDED_GRAPH_SCALARS,
    _GRANT_MODEL_BY_NODE_TYPE,
    _VENV_CODE_FIELDS_BY_NODE_TYPE,
)
from tables.graph_versioning.handlers import HANDLER_REGISTRY, _MissingSets
from tables.import_export.strategies.graph import GraphStrategy
from tables.import_export.strategies.nodes.node_maps import (
    NODE_RELATIONS,
    NODE_TYPE_TO_ENTITY_TYPE,
)
from tables.models import (
    Graph,
    KeyValueNode,
    PythonCode,
    Secret,
)
from tables.models.base_models import without_internal_rows
from tables.models.graph_models import StartNode, TelegramTriggerNode
from tables.models.python_models import linked_secrets_prefetch
from tables.node_types import NodeType
from tables.services.copy_services.helpers import next_copy_name
from tables.services.key_value_table_service import KeyValueTableService
from tables.services.persistent_variables_service import (
    PersistentVariablesService,
)
from tables.services.secrets.declaration_binder import NoSecretBinding
from tables.services.secrets.pinned_principal_rules import pinned_principal_of_user
from tables.services.secrets.python_code_sites import GRAPH_PYTHON_CODE_SITES
from tables.services.storage_grants.actor import GrantActor
from tables.services.storage_grants.capping import cap_grant_data_reporting
from tables.services.storage_grants.errors import describe_permissions

_TELEGRAM_BOT_KEY_FIELD = "telegram_bot_api_key_secret"

# Shared by restore and preview, so both report a secret that no longer resolves in the
# same words.
_SECRET_GONE_REASON = "it no longer exists in this organization."
_TELEGRAM_SECRET_GONE_REASON = (
    "it no longer exists in this organization, so the bot token is left empty."
)


@dataclass(frozen=True)
class _PreviewDeclaration:
    """One declared field of a snapshot node: the names it declares and how to word a loss."""

    node: dict
    field: str
    names: list[str]
    reason_suffix: str


class GraphVersioningManager:
    """
    Reuses GraphStrategy's serialization to produce a graph-only snapshot
    for versioning purposes. No dependency tree traversal.
    """

    def __init__(self):
        self._graph_strategy = GraphStrategy()

    def create_snapshot(self, graph: Graph) -> dict:
        """
        Serialize the graph's internal state (metadata, nodes, edges)
        into a JSON-serializable dict.
        """
        return self._graph_strategy.export_entity(graph)

    def collect_secret_declarations(self, *, graph: Graph) -> dict:
        """Which secret names each of this graph's Python-code sites declares."""
        nodes: dict[str, dict[str, list[str]]] = {}

        for site in GRAPH_PYTHON_CODE_SITES:
            rows = (
                site.model.objects.filter(graph=graph)
                .select_related(site.code_field)
                .prefetch_related(linked_secrets_prefetch(site.code_field))
            )
            for row in rows:
                python_code = getattr(row, site.code_field)
                if python_code is None:
                    continue
                # Binned secrets too: the code still links to them until they're purged.
                names = sorted(secret.name for secret in python_code.linked_secrets())
                if not names:
                    continue
                nodes.setdefault(str(row.pk), {})[site.code_field] = names

        return {
            "nodes": nodes,
            "telegram": self._collect_telegram_secrets(graph=graph),
        }

    def restore_secret_declarations(
        self, *, graph: Graph, declarations: dict | None, node_mapper: IDMapper, user
    ) -> list[dict]:
        """Re-link the declarations a snapshot recorded, warning about the rest.

        Restoring a version, or creating a flow from one, hands the restoring user
        code that reads the secrets it declares, in a flow they can then edit and run.
        So the caller needs secrets:USE to restore a version whose code declares any
        secret, even one purged or binned since: it can come back later, and the code
        reads it again. The restore and create-graph endpoints, and a recycle-bin restore
        that makes a new flow, refuse one without it before anything is written
        (`recreate_access.assert_user_may_create_flow_from`, through `SecretCodeAccess`), so a person reaching here may re-link every declaration; a declaration whose
        secret is gone links nothing and is warned about. A Telegram trigger's bot token is
        not gated: it is only ever sent to Telegram's fixed host, and editing the node
        keeps it without the permission.

        A plugin's service account needs secrets:USE like anyone, and is limited further:
        `create_graph_from_version` would make it the owner of a new node bound by name
        to a secret it never created, which it may then read by running the flow. So a
        secret a pinned principal (`user`) may not reference is dropped and warned
        about, never re-linked.
        """
        if not declarations:
            return []
        principal = pinned_principal_of_user(user)

        # Snapshots saved while conditional edges existed also carry a
        # "conditional_edges" key. Those edges are dropped by filter_snapshot, so
        # their declarations have nothing to attach to and are not read here.
        warnings: list[dict] = []
        warnings.extend(
            self._restore_node_declarations(
                graph=graph,
                recorded=declarations.get("nodes") or {},
                node_mapper=node_mapper,
                principal=principal,
            )
        )
        warnings.extend(
            self._restore_telegram_declarations(
                graph=graph,
                recorded=declarations.get("telegram") or {},
                node_mapper=node_mapper,
                principal=principal,
            )
        )
        return warnings

    @staticmethod
    def _resolve_names(*, names: list[str], org_id: int) -> tuple[list[Secret], list[str]]:
        """Split recorded names into the Secrets that still exist and those gone.

        Scoped to one org, so a name that exists only in another organisation
        counts as missing rather than re-linking across the boundary. A secret in
        the recycle bin still exists: links to it are kept until it's purged, so it
        is linked again (and warned about, see `_binned`).
        """
        # Live rows last, so they win: a rotated secret is a binned copy plus a live one.
        # Never a system secret, even one that shares a recorded name.
        candidates = without_internal_rows(Secret.all_objects.filter(org_id=org_id, name__in=names))
        rows = {secret.name: secret for secret in candidates.order_by("active")}
        resolved = [rows[name] for name in names if name in rows]
        missing = [name for name in names if name not in rows]
        return resolved, missing

    def _restore_node_declarations(
        self, *, graph: Graph, recorded: dict, node_mapper: IDMapper, principal=None
    ) -> list[dict]:
        # Warnings carry the snapshot node id: change_old_warnings_ids maps it to the
        # restored id afterwards, or drops it when the node was not restored.
        warnings: list[dict] = []
        for old_node_id, by_code_field in recorded.items():
            snapshot_node_id = int(old_node_id)
            new_node_id = node_mapper.get_or_none(NODE_MAPPING_KEY, snapshot_node_id)
            for code_field, names in by_code_field.items():
                if new_node_id is None:
                    warnings.extend(
                        self._dropped(
                            names=names,
                            node_name=f"node #{old_node_id}",
                            node_id=snapshot_node_id,
                            field=code_field,
                            reason_suffix=(
                                "its node was not restored, so the declaration "
                                "had nowhere to attach."
                            ),
                        )
                    )
                    continue
                row = self._find_site_row(graph=graph, node_id=new_node_id, code_field=code_field)
                if row is None:
                    warnings.extend(
                        self._dropped(
                            names=names,
                            node_name=f"node #{new_node_id}",
                            node_id=snapshot_node_id,
                            field=code_field,
                            reason_suffix=(
                                f"no restored node carries a '{code_field}' to "
                                "attach the declaration to."
                            ),
                        )
                    )
                    continue
                warnings.extend(
                    self._link(
                        python_code=getattr(row, code_field),
                        names=names,
                        org_id=graph.org_id,
                        node_name=getattr(row, "node_name", None) or f"node #{new_node_id}",
                        node_id=snapshot_node_id,
                        field=code_field,
                        principal=principal,
                    )
                )
        return warnings

    @staticmethod
    def _find_site_row(*, graph: Graph, node_id: int, code_field: str):
        """The restored row for one (node id, code field) pair."""
        for site in GRAPH_PYTHON_CODE_SITES:
            if site.code_field != code_field:
                continue
            row = (
                site.model.objects.filter(pk=node_id, graph=graph)
                .select_related(code_field)
                .first()
            )
            if row is not None:
                return row
        return None

    def _restore_telegram_declarations(
        self, *, graph: Graph, recorded: dict, node_mapper: IDMapper, principal=None
    ) -> list[dict]:
        warnings: list[dict] = []
        for old_node_id, name in recorded.items():
            snapshot_node_id = int(old_node_id)
            new_node_id = node_mapper.get_or_none(NODE_MAPPING_KEY, snapshot_node_id)
            node = (
                None
                if new_node_id is None
                else TelegramTriggerNode.objects.filter(pk=new_node_id, graph=graph).first()
            )
            if node is None:
                warnings.extend(
                    self._dropped(
                        names=[name],
                        node_name=f"node #{old_node_id}",
                        node_id=snapshot_node_id,
                        field=_TELEGRAM_BOT_KEY_FIELD,
                        reason_suffix="its node was not restored.",
                    )
                )
                continue

            resolved, missing = self._resolve_names(names=[name], org_id=graph.org_id)
            if missing:
                warnings.extend(
                    self._dropped(
                        names=missing,
                        node_name=node.node_name,
                        node_id=snapshot_node_id,
                        field=_TELEGRAM_BOT_KEY_FIELD,
                        reason_suffix=_TELEGRAM_SECRET_GONE_REASON,
                    )
                )
                continue
            allowed, denied = self._referenceable(principal, resolved, graph=graph)
            if denied:
                warnings.extend(
                    self._not_referenceable(
                        secrets=denied,
                        node_name=node.node_name,
                        node_id=snapshot_node_id,
                        field=_TELEGRAM_BOT_KEY_FIELD,
                    )
                )
                continue
            node.telegram_bot_api_key_secret = allowed[0]
            node.save(update_fields=[_TELEGRAM_BOT_KEY_FIELD])
            warnings.extend(
                self._binned(
                    secrets=allowed,
                    node_name=node.node_name,
                    node_id=snapshot_node_id,
                    field=_TELEGRAM_BOT_KEY_FIELD,
                )
            )
        return warnings

    def _link(
        self,
        *,
        python_code: PythonCode,
        names: list[str],
        org_id: int,
        node_name: str,
        node_id: int,
        field: str,
        principal=None,
    ) -> list[dict]:
        """Attach every name that still resolves and the caller may reference; warn about the rest."""
        resolved, missing = self._resolve_names(names=names, org_id=org_id)
        allowed, denied = self._referenceable(principal, resolved, org_id=org_id)
        # Through all_objects: a binned link the version doesn't have must go too.
        python_code.secrets(manager="all_objects").set(allowed)
        anchor = {"node_name": node_name, "node_id": node_id, "field": field}
        return (
            self._binned(secrets=allowed, **anchor)
            + self._not_referenceable(secrets=denied, **anchor)
            + self._dropped(names=missing, reason_suffix=_SECRET_GONE_REASON, **anchor)
        )

    @staticmethod
    def _referenceable(principal, secrets, *, graph=None, org_id=None):
        """Split `secrets` into those a pinned principal may reference and those it may not.

        A person (`principal` None) may reference them all. For a pinned principal, only
        secrets its grant created; each dropped secret is logged, so a plugin trying to
        read a foreign secret through a version leaves a trail.
        """
        if principal is None:
            return list(secrets), []
        allowed, denied = [], []
        for secret in secrets:
            if principal.may_reference_secrets(frozenset({secret.pk})):
                allowed.append(secret)
            else:
                denied.append(secret)
                logger.warning(
                    "GraphVersioningManager: the bot token or secret of a restored node in "
                    "{} was not re-linked, as the restoring credential may not use it",
                    f"graph {graph.id}" if graph is not None else f"org {org_id}",
                )
        return allowed, denied

    @staticmethod
    def _not_referenceable(
        *, secrets: list[Secret], node_name: str, node_id: int, field: str
    ) -> list[dict]:
        """One warning per secret a restoring plugin may not reference, so it is not re-linked.

        Anchored like ``_dropped``'s warnings, with the same type, so ``missing_name``
        names the secret whose declaration was not restored.
        """
        return [
            {
                "type": "secret_declaration_dropped",
                "node_name": node_name,
                "node_id": node_id,
                "field": field,
                "missing_name": secret.name,
                "reason": (
                    f'Secret "{secret.name}" was declared when this version was saved, but '
                    "the credential restoring it may not use that secret. The declaration "
                    "was not restored."
                ),
            }
            for secret in secrets
        ]

    @staticmethod
    def _binned(*, secrets: list[Secret], node_name: str, node_id: int, field: str) -> list[dict]:
        """One warning per link to a secret in the recycle bin: linked, but unreadable.

        Shared by restore and preview. Anchored like ``_dropped``'s warnings: ``node_id``
        is the snapshot node id and ``field`` the code field (or the Telegram bot key
        field) that declared the secret.
        """
        return [
            {
                "type": "secret_in_recycle_bin",
                "node_name": node_name,
                "node_id": node_id,
                "field": field,
                "reason": (
                    f'Secret "{secret.name}" is in the recycle bin. It was linked again; '
                    "restore it from the Recycle Bin for the code to read it."
                ),
            }
            for secret in secrets
            if not secret.active
        ]

    @staticmethod
    def _dropped(
        *, names: list[str], node_name: str, node_id: int, field: str, reason_suffix: str
    ) -> list[dict]:
        """One warning per lost declaration, shaped like the dependency warnings.

        Anchored like the other node warnings: ``node_id`` is the snapshot node id,
        ``field`` the code field (or the Telegram bot key field) that declared the name,
        and ``missing_name`` the secret name that was lost.
        """
        return [
            {
                "type": "secret_declaration_dropped",
                "node_name": node_name,
                "node_id": node_id,
                "field": field,
                "missing_name": name,
                "reason": (
                    f'Secret "{name}" was declared when this version was saved, '
                    f"but {reason_suffix} The declaration is dropped."
                ),
            }
            for name in names
        ]

    def resolve_secret_declarations(
        self, *, declarations: dict | None, snapshot_nodes: list[dict], org_id: int
    ) -> tuple[dict[str, int], list[dict]]:
        """Resolve a snapshot's declared secret names the way a restore would, writing nothing.

        Uses the restore's org-scoped name lookup (``_resolve_names``), one query for every
        name declared by a node in ``snapshot_nodes``, with no permission check, like a
        restore. Declarations of nodes not in ``snapshot_nodes`` (filtered out of the
        preview) are skipped: there is no node to anchor them to. Never returns secret
        values, and only names the declarations already hold.

        Returns:
            The declared names that resolve in ``org_id``, mapped to their secret ids, and
            the warnings a restore would give: one ``secret_declaration_dropped`` (see
            ``_dropped``) per declared name that does not resolve, and one
            ``secret_in_recycle_bin`` (see ``_binned``) per declared name that resolves to
            a secret in the recycle bin. A binned name is still in the map: a restore
            links it again.
        """
        if not declarations:
            return {}, []

        preview_declarations = self._preview_declarations(
            declarations=declarations, snapshot_nodes=snapshot_nodes
        )
        declared_names = sorted(
            {name for declaration in preview_declarations for name in declaration.names}
        )
        if not declared_names:
            return {}, []

        resolved, _ = self._resolve_names(names=declared_names, org_id=org_id)
        resolved_by_name = {secret.name: secret for secret in resolved}

        warnings: list[dict] = []
        for declaration in preview_declarations:
            node_id = declaration.node["id"]
            node_name = declaration.node.get("node_name") or f"node #{node_id}"
            warnings.extend(
                self._binned(
                    secrets=[
                        resolved_by_name[name]
                        for name in declaration.names
                        if name in resolved_by_name
                    ],
                    node_name=node_name,
                    node_id=node_id,
                    field=declaration.field,
                )
            )
            warnings.extend(
                self._dropped(
                    names=[name for name in declaration.names if name not in resolved_by_name],
                    node_name=node_name,
                    node_id=node_id,
                    field=declaration.field,
                    reason_suffix=declaration.reason_suffix,
                )
            )
        resolved_ids = {name: secret.id for name, secret in resolved_by_name.items()}
        return resolved_ids, warnings

    @staticmethod
    def _preview_declarations(
        *, declarations: dict, snapshot_nodes: list[dict]
    ) -> list[_PreviewDeclaration]:
        nodes_by_id = {node["id"]: node for node in snapshot_nodes}
        preview_declarations: list[_PreviewDeclaration] = []
        for node_id, by_code_field in (declarations.get("nodes") or {}).items():
            node = nodes_by_id.get(int(node_id))
            if node is None:
                continue
            preview_declarations.extend(
                _PreviewDeclaration(
                    node=node, field=code_field, names=names, reason_suffix=_SECRET_GONE_REASON
                )
                for code_field, names in by_code_field.items()
            )
        for node_id, name in (declarations.get("telegram") or {}).items():
            node = nodes_by_id.get(int(node_id))
            if node is None:
                continue
            preview_declarations.append(
                _PreviewDeclaration(
                    node=node,
                    field=_TELEGRAM_BOT_KEY_FIELD,
                    names=[name],
                    reason_suffix=_TELEGRAM_SECRET_GONE_REASON,
                )
            )
        return preview_declarations

    @staticmethod
    def _collect_telegram_secrets(graph: Graph) -> dict[str, str]:
        """TelegramTriggerNode's bot-token secret, by name."""
        rows = TelegramTriggerNode.objects.filter(
            graph=graph, telegram_bot_api_key_secret__isnull=False
        ).select_related("telegram_bot_api_key_secret")
        return {str(row.pk): row.telegram_bot_api_key_secret.name for row in rows}

    def resolve_node_authorship(
        self, *, recorded_authorship: dict | None, recorded_last_edits: dict | None
    ) -> dict[str, dict]:
        """Return each recorded node's author and last edit, with users loaded in one query.

        Keyed by the snapshot's node ids: every node with a ``node_authorship`` or a
        ``node_last_edit`` entry. Users are instances carrying only the user-summary
        columns, ``None`` when none was recorded, it was cleared, or the user no longer
        exists; times are datetimes, ``None`` when not recorded. Empty for a snapshot
        saved before node authorship was recorded.
        """
        recorded_authorship = recorded_authorship or {}
        recorded_last_edits = recorded_last_edits or {}
        node_ids = recorded_authorship.keys() | recorded_last_edits.keys()
        recorded_by_node_id = {
            node_id: (recorded_authorship.get(node_id, {}), recorded_last_edits.get(node_id, {}))
            for node_id in node_ids
        }
        wanted_user_ids = {
            user_id
            for authorship, last_edit in recorded_by_node_id.values()
            for user_id in (authorship.get("created_by"), last_edit.get("edited_by"))
            if user_id is not None
        }
        users_by_id = (
            get_user_model().objects.only(*USER_SUMMARY_FIELDS).in_bulk(wanted_user_ids)
            if wanted_user_ids
            else {}
        )
        return {
            node_id: {
                "created_by": users_by_id.get(authorship.get("created_by")),
                "created_at": self._parse_recorded_time(authorship.get("created_at")),
                "last_edited_by": users_by_id.get(last_edit.get("edited_by")),
                "last_edited_at": self._parse_recorded_time(last_edit.get("edited_at")),
            }
            for node_id, (authorship, last_edit) in recorded_by_node_id.items()
        }

    @staticmethod
    def _parse_recorded_time(recorded_time: str | None) -> datetime | None:
        return datetime.fromisoformat(recorded_time) if recorded_time else None

    def collect_node_authorship(self, *, graph: Graph) -> dict[str, dict]:
        """Record each node's author id and ISO-8601 ``created_at``, keyed by node id."""
        authorship: dict[str, dict] = {}
        for node_model in self._author_tracked_node_models():
            rows = node_model.objects.filter(graph=graph).values_list(
                "id", "created_by_id", "created_at"
            )
            for node_id, author_id, created_at in rows:
                authorship[str(node_id)] = {
                    "created_by": author_id,
                    "created_at": created_at.isoformat(),
                }
        return authorship

    def restore_node_authorship(
        self, *, graph: Graph, recorded_authorship: dict | None, node_mapper: IDMapper
    ) -> None:
        """Replay each recreated node's recorded author and ``created_at`` verbatim.

        A restore replays recorded state and never makes the restoring user an author. A
        node recorded without an author, or with no ``node_authorship`` entry at all (e.g.
        a version saved before authorship was recorded), ends up without one; its
        ``created_at`` is then left as the recreation set it. Recorded authors are not
        checked against the organization's members: removing a member, revoking a
        superadmin or deleting a user clears them from the snapshots of every organization
        they no longer belong to (``VersionSnapshotAuthorshipScrubber``).
        """
        recreated_node_ids = node_mapper.get_new_ids(NODE_MAPPING_KEY)
        if not recreated_node_ids:
            return

        recorded_by_new_id = self._recorded_by_new_node_id(recorded_authorship, node_mapper)

        for node_model in self._author_tracked_node_models():
            # Through the model manager: the graph's related manager would load each
            # row's deferred graph_id with its own query.
            nodes = list(
                node_model.objects.filter(graph=graph, id__in=recreated_node_ids).only(
                    "id", "created_by", "created_at"
                )
            )
            if not nodes:
                continue
            for node in nodes:
                entry = recorded_by_new_id.get(node.id)
                if entry is None:
                    node.created_by_id = None
                    continue
                node.created_by_id = entry["created_by"]
                node.created_at = datetime.fromisoformat(entry["created_at"])
            # Restore replays recorded state, so bypassing AuthorModel.save()'s author-change
            # guard and created_at's auto_now_add is intended. Must run after every step that
            # saves recreated nodes: a later full save() of a stale instance would overwrite it.
            node_model.objects.bulk_update(nodes, ["created_by", "created_at"])

    def collect_node_last_edits(self, *, graph: Graph) -> dict[str, dict]:
        """Record each node's last editor id and ISO-8601 ``edited_at``, keyed by node id.

        Nodes that were never edited have no entry.
        """
        graph_nodes = Q()
        for node_model in self._last_edit_tracked_node_models():
            graph_nodes |= Q(
                content_type=ContentType.objects.get_for_model(node_model),
                object_id__in=node_model.objects.filter(graph=graph).values("id"),
            )
        rows = ResourceLastEdit.objects.filter(graph_nodes).values_list(
            "object_id", "edited_by_id", "edited_at"
        )
        return {
            str(node_id): {"edited_by": editor_id, "edited_at": edited_at.isoformat()}
            for node_id, editor_id, edited_at in rows
        }

    def restore_node_last_edits(
        self, *, graph: Graph, recorded_last_edits: dict | None, node_mapper: IDMapper
    ) -> None:
        """Replay each recreated node's recorded last edit verbatim.

        A recreated node without a recorded entry (never edited when the version was
        saved, or a version saved before last edits were recorded) ends up without a last
        edit, discarding the one its recreation recorded. Nodes that were not recreated
        are skipped. Recorded editors are not checked against the organization's members:
        removing a member, revoking a superadmin or deleting a user clears them from the
        snapshots of every organization they no longer belong to
        (``VersionSnapshotAuthorshipScrubber``).
        """
        recreated_node_ids = node_mapper.get_new_ids(NODE_MAPPING_KEY)
        if not recreated_node_ids:
            return

        recorded_by_new_id = self._recorded_by_new_node_id(recorded_last_edits, node_mapper)
        restored: list[RecordedLastEdit] = []
        never_edited_nodes = Q()
        for node_model in self._last_edit_tracked_node_models():
            nodes = node_model.objects.filter(graph=graph, id__in=recreated_node_ids).only("id")
            never_edited_ids = []
            for node in nodes:
                entry = recorded_by_new_id.get(node.id)
                if entry is None:
                    never_edited_ids.append(node.id)
                    continue
                restored.append(
                    RecordedLastEdit(
                        resource=node,
                        edited_by_id=entry["edited_by"],
                        edited_at=datetime.fromisoformat(entry["edited_at"]),
                    )
                )
            if never_edited_ids:
                never_edited_nodes |= Q(
                    content_type=ContentType.objects.get_for_model(node_model),
                    object_id__in=never_edited_ids,
                )
        if never_edited_nodes:
            ResourceLastEdit.objects.filter(never_edited_nodes).delete()
        restore_last_edits(restored)

    @staticmethod
    def _recorded_by_new_node_id(
        recorded_by_old_node_id: dict | None, node_mapper: IDMapper
    ) -> dict[int, dict]:
        """Re-key a snapshot's per-node entries by recreated node id, dropping unmapped nodes."""
        recorded_by_new_id: dict[int, dict] = {}
        for old_node_id, entry in (recorded_by_old_node_id or {}).items():
            new_node_id = node_mapper.get_or_none(NODE_MAPPING_KEY, int(old_node_id))
            if new_node_id is not None:
                recorded_by_new_id[new_node_id] = entry
        return recorded_by_new_id

    @staticmethod
    def _author_tracked_node_models() -> list[type[AuthorModel]]:
        node_models = (
            Graph._meta.get_field(relation_name).related_model
            for relation_name in NODE_RELATIONS.values()
        )
        return [node_model for node_model in node_models if issubclass(node_model, AuthorModel)]

    @staticmethod
    def _last_edit_tracked_node_models() -> list[type[LastEditTrackedModel]]:
        node_models = (
            Graph._meta.get_field(relation_name).related_model
            for relation_name in NODE_RELATIONS.values()
        )
        return [
            node_model for node_model in node_models if issubclass(node_model, LastEditTrackedModel)
        ]

    def collect_dependencies(self, graph: Graph) -> dict:
        """
        Build a lightweight manifest of external dependency IDs
        the graph currently references. No full serialization — just IDs.
        """
        raw_deps = self._graph_strategy.extract_dependencies_from_instance(graph)
        light_deps = {
            str(entity_type.value): list(ids) for entity_type, ids in raw_deps.items() if ids
        }
        return light_deps

    def validate_dependencies(self, dependencies: dict, org_id: int) -> dict:
        """
        Split dependency IDs into available/missing buckets via bulk DB lookups,
        keyed by EntityType.value strings. An LLM or decision model config in the recycle
        bin is available: its links are kept (and warned about, see
        ``binned_config_warnings``). Any other binned dependency is missing.

        Args:
            dependencies: Recorded dependency ids, keyed by ``EntityType.value``.
            org_id: Organization the restore happens in. A dependency this organization
                cannot see reads as missing, the same as a deleted one, so a restore never
                links another organization's row or reveals that it exists.
        """
        available_deps: dict[str, list[int]] = {}
        missing_deps: dict[str, list[int]] = {}

        for entity_type_value, ids in dependencies.items():
            model = _DEPENDENCY_MODELS.get(entity_type_value)

            ids = [i for i in ids if i is not None]

            if model is None or not ids:
                available_deps[entity_type_value] = []
                missing_deps[entity_type_value] = []
                continue

            manager = (
                model.all_objects if entity_type_value in _BINNED_CONFIG_LABELS else model.objects
            )
            candidates = manager.filter(org_visible_q(model, org_id), id__in=ids)
            existing_ids = set(candidates.values_list("id", flat=True))

            available_deps[entity_type_value] = [i for i in ids if i in existing_ids]
            missing_deps[entity_type_value] = [i for i in ids if i not in existing_ids]

        return {"available": available_deps, "missing": missing_deps}

    def collect_snapshot_venv_ids(self, snapshot_nodes: list[dict]) -> set[int]:
        """Venv ids referenced by the snapshot's own nodes, which can list ids the
        recorded ``dependencies`` never captured."""
        venv_ids: set[int] = set()
        for node in snapshot_nodes:
            code_fields = _VENV_CODE_FIELDS_BY_NODE_TYPE.get(node.get("node_type"))
            if not code_fields:
                continue
            for code_field in code_fields:
                python_code = node.get(code_field)
                if not python_code:
                    continue
                venv_id = python_code.get("venv")
                if venv_id is not None:
                    venv_ids.add(venv_id)
        return venv_ids

    def resolve_venv_availability(self, snapshot: dict, available: dict, org_id: int) -> None:
        """Add snapshot-referenced venv ids missing from ``available["Venv"]``,
        re-validated against ``org_id``."""
        referenced_ids = self.collect_snapshot_venv_ids(snapshot.get("nodes", []))
        known_ids = set(available.get(EntityType.VENV.value, []))
        unverified_ids = referenced_ids - known_ids
        if not unverified_ids:
            return

        verified_ids = set(
            SandboxVenvBinding.objects.filter(
                org_visible_q(SandboxVenvBinding, org_id), id__in=unverified_ids
            ).values_list("id", flat=True)
        )
        if verified_ids:
            available[EntityType.VENV.value] = list(known_ids | verified_ids)

    def _build_missing_sets(self, missing: dict) -> _MissingSets:
        """Gather all missing dependencies ids into dataclass structure"""
        return _MissingSets(
            subgraphs=set(missing.get(EntityType.GRAPH.value, [])),
            llm_configs=set(missing.get(EntityType.LLM_CONFIG.value, [])),
            webhooks=set(missing.get(EntityType.WEBHOOK_TRIGGER.value, [])),
            agent_definitions=set(missing.get(EntityType.AGENT_DEFINITION.value, [])),
            surfaces=set(missing.get(EntityType.SURFACE.value, [])),
            python_code_tools=set(missing.get(EntityType.PYTHON_CODE_TOOL.value, [])),
            mcp_tools=set(missing.get(EntityType.MCP_TOOL.value, [])),
        )

    def _filter_nodes(
        self, nodes: list[dict], missing_sets: _MissingSets
    ) -> tuple[list[dict], set[int], list[dict]]:
        """Checks all graph nodes that rely on dependencies and skip them"""

        kept_nodes: list[dict] = []
        skipped_node_ids: set[int] = set()
        warnings: list[dict] = []

        for node in nodes:
            node_type = node.get("node_type")

            # Old snapshots still carry nodes of types that no longer exist.
            # Skipping feeds their ids into skipped_node_ids, so the cleanup
            # below drops the references pointing at them.
            if node_type not in NODE_TYPE_TO_ENTITY_TYPE:
                skipped_node_ids.add(node.get("id"))
                # No "node_id": the node is never recreated, so change_old_warnings_ids
                # would have nothing to remap it to — same contract as node_skipped.
                warnings.append(
                    {
                        "type": "node_type_unsupported",
                        "node_name": node.get("node_name") or node_type,
                        "node_type": node_type,
                        "reason": (
                            f"Node type '{node_type}' is no longer supported and was skipped."
                        ),
                    }
                )
                continue

            handler = HANDLER_REGISTRY.get(node_type)
            if handler is not None:
                missing_id = handler.find_missing_id(node, missing_sets)
                if missing_id is not None:
                    should_skip, warning = handler.handle(node, missing_id)
                    warnings.append(warning)
                    if should_skip:
                        skipped_node_ids.add(node.get("id"))
                        continue
            kept_nodes.append(node)

        return kept_nodes, skipped_node_ids, warnings

    def _clean_decision_table_refs(
        self, snapshot_nodes: list[dict], skipped_node_ids: set[int]
    ) -> list[dict]:
        """
        Check DecisionTableNode and ClassificationDecisionTableNode connections.
        Set None if related entity doesn't exist.

        Both node types carry the same reference shape (default_next_node_id,
        next_error_node_id and condition_groups[].next_node_id). CDT references are
        also blanked later by _remap_classification_decision_table_references, but
        only clearing them here puts them in the restore warnings, so the user is
        told which branches were dropped.
        """
        table_node_types = (
            NodeType.DECISION_TABLE_NODE,
            NodeType.CLASSIFICATION_DECISION_TABLE_NODE,
        )
        warnings: list[dict] = []

        for node in snapshot_nodes:
            node_type = node.get("node_type")
            if node_type not in table_node_types:
                continue
            node_name = node.get("node_name") or node_type
            for field in ("default_next_node_id", "next_error_node_id"):
                target = node.get(field)
                if target in skipped_node_ids:
                    node[field] = None
                    warnings.append(
                        {
                            "type": "decision_table_ref_cleared",
                            "node_name": node_name,
                            "field": field,
                            "missing_node_id": target,
                            "node_id": node.get("id"),
                            "reason": f"Referenced Node #{target} no longer exists.",
                        }
                    )

            for group in node.get("condition_groups", []) or []:
                target = group.get("next_node_id")
                if target in skipped_node_ids:
                    group["next_node_id"] = None
                    warnings.append(
                        {
                            "type": "decision_table_ref_cleared",
                            "node_name": node_name,
                            "field": f"condition_groups[{group.get('group_name')}].next_node_id",
                            "missing_node_id": target,
                            "node_id": node.get("id"),
                            "reason": f"Referenced Node #{target} no longer exists.",
                        }
                    )

        return warnings

    def _clean_venv_refs(self, snapshot_nodes: list[dict], allowed_venv_ids: set) -> list[dict]:
        """Null any code slot's venv that isn't in ``allowed_venv_ids`` (deleted,
        foreign, or a v4-conversion synthetic id); cleared code falls back to the
        default environment."""
        warnings: list[dict] = []

        for node in snapshot_nodes:
            code_fields = _VENV_CODE_FIELDS_BY_NODE_TYPE.get(node.get("node_type"))
            if not code_fields:
                continue
            for code_field in code_fields:
                python_code = node.get(code_field)
                if not python_code:
                    continue
                venv_id = python_code.get("venv")
                if venv_id is None or venv_id in allowed_venv_ids:
                    continue
                python_code["venv"] = None
                warnings.append(
                    {
                        "type": "venv_ref_cleared",
                        "node_name": node.get("node_name") or node.get("node_type"),
                        "node_id": node.get("id"),
                        # The code slot and the venv it lost, so the preview can show which
                        # code of a node loses which venv.
                        "field": code_field,
                        "missing_id": venv_id,
                        "reason": "venv not found or not in org",
                    }
                )

        return warnings

    @staticmethod
    def storage_grant_capped_warnings(snapshot_nodes: list[dict], actor: GrantActor) -> list[dict]:
        """One warning per code slot whose storage boxes the actor's permissions will untick.

        Creating the nodes of a snapshot caps their grant flags to what ``actor`` holds
        (``cap_grant_data``); this reports what that drops, so the user learns which
        boxes to re-tick. Anchored like the other node warnings: ``node_id`` is the
        snapshot node id, for ``change_old_warnings_ids``. Run on the filtered snapshot,
        so only nodes that are recreated are reported.
        """
        warnings: list[dict] = []
        for node in snapshot_nodes:
            node_type = node.get("node_type")
            model = _GRANT_MODEL_BY_NODE_TYPE.get(node_type)
            if model is None:
                continue
            _, dropped_slots = cap_grant_data_reporting(node, actor, model=model)
            for dropped in dropped_slots:
                warnings.append(
                    {
                        "type": "storage_grant_capped",
                        "node_name": node.get("node_name") or node_type,
                        "node_type": node_type,
                        "node_id": node.get("id"),
                        "field": dropped.code_field,
                        "dropped_grants": [action.value for action in dropped.actions],
                        "missing_permissions": [
                            describe_permissions([permission])
                            for permission in actor.missing_permissions(dropped.actions)
                        ],
                    }
                )
        return warnings

    def _clean_decision_config_refs(
        self, snapshot_nodes: list[dict], allowed_config_ids: set
    ) -> list[dict]:
        """Null any CDT prompt's decision model config that isn't in ``allowed_config_ids``
        (deleted or of another organization). The entry keeps its kind and questions; like
        an entry whose config was deleted, a run fails on it until a config is chosen."""
        warnings: list[dict] = []

        for node in snapshot_nodes:
            if node.get("node_type") != NodeType.CLASSIFICATION_DECISION_TABLE_NODE:
                continue
            for prompt in node.get("prompt_configs") or []:
                config_id = prompt.get("decision_config")
                if config_id is None or config_id in allowed_config_ids:
                    continue
                prompt["decision_config"] = None
                warnings.append(
                    {
                        "type": "decision_config_ref_cleared",
                        "node_name": node.get("node_name") or node.get("node_type"),
                        "node_id": node.get("id"),
                        "prompt_key": prompt.get("prompt_key"),
                        "missing_id": config_id,
                        "reason": "Decision model config not found or not in org",
                    }
                )

        return warnings

    def binned_config_warnings(self, snapshot_nodes: list[dict], available: dict) -> list[dict]:
        """One warning per link of a CDT node to a model config in the recycle bin.

        Such a link is kept, but a run is refused until the config is restored or replaced.

        Args:
            available: ``validate_dependencies``' available ids. Only configs listed there
                are looked up, so another organization's config is never named.
        """
        binned_names = {
            entity_type_value: dict(
                _DEPENDENCY_MODELS[entity_type_value]
                .deleted_objects.filter(id__in=available.get(entity_type_value, []))
                .values_list("id", "custom_name")
            )
            for entity_type_value in _BINNED_CONFIG_LABELS
        }
        llm_config = EntityType.LLM_CONFIG.value
        decision_config = EntityType.DECISION_CONFIG.value
        warnings: list[dict] = []

        for node in snapshot_nodes:
            if node.get("node_type") != NodeType.CLASSIFICATION_DECISION_TABLE_NODE:
                continue
            links = [
                (node, "default_llm_config", llm_config, {}),
                (node, "fallback_llm_config", llm_config, {}),
            ]
            for prompt in node.get("prompt_configs") or []:
                prompt_anchor = {"prompt_key": prompt.get("prompt_key")}
                links.append((prompt, "llm_config", llm_config, prompt_anchor))
                links.append((prompt, "decision_config", decision_config, prompt_anchor))
            for holder, field, entity_type_value, prompt_anchor in links:
                config_name = binned_names[entity_type_value].get(holder.get(field))
                if config_name is None:
                    continue
                warnings.append(
                    {
                        "type": "config_in_recycle_bin",
                        "node_name": node.get("node_name") or node.get("node_type"),
                        "node_id": node.get("id"),
                        "field": field,
                        **prompt_anchor,
                        "reason": (
                            f'{_BINNED_CONFIG_LABELS[entity_type_value]} config "{config_name}" '
                            "is in the recycle bin. It was linked again; restore it from the "
                            "Recycle Bin or choose another one."
                        ),
                    }
                )

        return warnings

    def _clean_agent_task_node_refs(
        self, snapshot_nodes: list[dict], missing_sets: _MissingSets
    ) -> list[dict]:
        """
        Check AgentNode/TaskNode surface_list and inline_surface tool refs.
        Drop ids referencing deleted Surfaces/PythonCodeTools/MCPTools.
        """
        warnings: list[dict] = []

        for node in snapshot_nodes:
            if node.get("node_type") not in (NodeType.AGENT_NODE, NodeType.TASK_NODE):
                continue

            warnings.extend(self._clean_node_surface_list(node, missing_sets.surfaces))
            warnings.extend(self._clean_node_inline_surface_tools(node, missing_sets))

        return warnings

    def bind_key_value_tables(
        self, snapshot_nodes: list[dict], org_id: int, user=None
    ) -> list[dict]:
        """Return ``snapshot_nodes`` with each Key-Value node's table re-bound inside ``org_id``.

        Uses the lookup a restore uses (``KeyValueTableService.resolve_reference``) without
        persisting, so ``key_value_table`` holds the live id of the table a restore by ``user``
        would bind, or ``None`` when that table was deleted or renamed and no table of
        ``org_id`` has the stored name, or ``user`` lacks the node mode's permissions on it.
        A table of another organization is never returned. ``key_value_table_name`` keeps
        the name stored in the snapshot.
        """
        key_value_table_service = KeyValueTableService()
        bound_nodes = []
        for node in snapshot_nodes:
            # One or two queries per Key-Value node, like restore.
            if node.get("node_type") == NodeType.KEY_VALUE_NODE:
                table = key_value_table_service.resolve_reference(
                    org_id,
                    node.get("key_value_table"),
                    node.get("key_value_table_name"),
                    mode=node.get("mode", KeyValueNode.Mode.READ),
                    user=user,
                )
                node = {**node, "key_value_table": table.id if table else None}
            bound_nodes.append(node)
        return bound_nodes

    def _clean_node_surface_list(self, node: dict, missing_surfaces: set) -> list[dict]:
        node_name = node.get("node_name") or node.get("node_type")
        surface_ids = node.get("surface_list") or []
        kept_surface_ids = []
        warnings: list[dict] = []

        for surface_id in surface_ids:
            if surface_id not in missing_surfaces:
                kept_surface_ids.append(surface_id)
                continue
            warnings.append(
                {
                    "type": "surface_dropped",
                    "node_name": node_name,
                    "node_type": node.get("node_type"),
                    "node_id": node.get("id"),
                    "missing_id": surface_id,
                    "reason": f"Referenced Surface #{surface_id} no longer exists.",
                }
            )

        node["surface_list"] = kept_surface_ids
        return warnings

    def _clean_node_inline_surface_tools(
        self, node: dict, missing_sets: _MissingSets
    ) -> list[dict]:
        inline_surface = node.get("inline_surface")
        if not inline_surface:
            return []

        tools = inline_surface.get("tools") or {}
        warnings: list[dict] = []

        warnings.extend(
            self._clean_inline_tool_entries(
                node,
                tools,
                tool_key=EntityType.PYTHON_CODE_TOOL.value,
                id_field="python_tool_id",
                missing_ids=missing_sets.python_code_tools,
                tool_label="Python tool",
            )
        )
        warnings.extend(
            self._clean_inline_tool_entries(
                node,
                tools,
                tool_key=EntityType.MCP_TOOL.value,
                id_field="mcp_tool_id",
                missing_ids=missing_sets.mcp_tools,
                tool_label="MCP tool",
            )
        )

        return warnings

    def _clean_inline_tool_entries(
        self,
        node: dict,
        tools: dict,
        *,
        tool_key: str,
        id_field: str,
        missing_ids: set,
        tool_label: str,
    ) -> list[dict]:
        node_name = node.get("node_name") or node.get("node_type")
        entries = tools.get(tool_key) or []
        kept_entries = []
        warnings: list[dict] = []

        for entry in entries:
            tool_id = entry.get(id_field)
            if tool_id not in missing_ids:
                kept_entries.append(entry)
                continue
            warnings.append(
                {
                    "type": "inline_tool_dropped",
                    "node_name": node_name,
                    "node_type": node.get("node_type"),
                    "node_id": node.get("id"),
                    "missing_id": tool_id,
                    "reason": f"Referenced {tool_label} #{tool_id} no longer exists.",
                }
            )

        tools[tool_key] = kept_entries
        return warnings

    def _filter_edges(
        self, edges: list[dict], skipped_node_ids: set[int]
    ) -> tuple[list[dict], list[dict]]:
        """
        Filter all edges based on non existing nodes
        """

        kept_edges = []
        warnings = []

        for edge in edges:
            start = edge.get("start_node_id")
            end = edge.get("end_node_id")
            if start in skipped_node_ids or end in skipped_node_ids:
                warnings.append(
                    {
                        "type": "edge_dropped",
                        "reason": f"Edge {start}->{end} references a skipped node.",
                    }
                )
                continue
            kept_edges.append(edge)

        return kept_edges, warnings

    @staticmethod
    def _discard_conditional_edges(snapshot: dict) -> list[dict]:
        """Remove conditional-edge data from a snapshot saved before they were dropped.

        Conditional edges are no longer supported, so their edges and secret
        declarations are discarded in place. Returns one ``edge_dropped`` warning
        when the snapshot had any edges, so the user learns branching was lost.
        """
        conditional_edges = snapshot.pop("conditional_edge_list", None) or []
        (snapshot.get("secret_declarations") or {}).pop("conditional_edges", None)
        if not conditional_edges:
            return []
        return [
            {
                "type": "edge_dropped",
                "reason": (
                    f"{len(conditional_edges)} conditional edge(s) were dropped: conditional "
                    "edges are no longer supported. Use a Decision Table node for branching."
                ),
            }
        ]

    def filter_snapshot(
        self, snapshot: dict, missing: dict, available: dict
    ) -> tuple[dict, list[dict]]:
        """
        Strip missing-dependency nodes, null orphaned FKs,
        and drop dangling edges, returning the pipeline-ready snapshot
        and warnings.

        Args:
            missing: Recorded dependency ids that no longer resolve, keyed by
                ``EntityType.value``.
            available: Recorded dependency ids that still resolve for this
                organization, keyed the same way. Venv and decision model config references
                are checked against this rather than against ``missing``, because a
                snapshot can name one that its recorded dependencies never listed; such a
                reference is cleared unless ``resolve_venv_availability`` (venvs only)
                added it here.
        """
        filtered_snapshot = deepcopy(snapshot)
        warnings: list[dict] = []

        missing_sets = self._build_missing_sets(missing)

        kept_nodes, skipped_node_ids, node_warnings = self._filter_nodes(
            filtered_snapshot.get("nodes", []), missing_sets
        )
        filtered_snapshot["nodes"] = kept_nodes
        warnings.extend(node_warnings)

        warnings.extend(
            self._clean_decision_table_refs(filtered_snapshot["nodes"], skipped_node_ids)
        )

        warnings.extend(self._clean_agent_task_node_refs(filtered_snapshot["nodes"], missing_sets))

        warnings.extend(
            self._clean_venv_refs(
                filtered_snapshot["nodes"],
                set(available.get(EntityType.VENV.value, [])),
            )
        )

        warnings.extend(
            self._clean_decision_config_refs(
                filtered_snapshot["nodes"],
                set(available.get(EntityType.DECISION_CONFIG.value, [])),
            )
        )

        kept_edges, edge_warnings = self._filter_edges(
            filtered_snapshot.get("edge_list", []), skipped_node_ids
        )
        filtered_snapshot["edge_list"] = kept_edges
        warnings.extend(edge_warnings)

        warnings.extend(self._discard_conditional_edges(filtered_snapshot))

        return filtered_snapshot, warnings

    def apply_snapshot_to_graph(
        self, graph: Graph, filtered_snapshot: dict, available_deps: dict, user=None
    ) -> IDMapper:
        self._graph_strategy.wipe_graph_children(graph)
        self._update_graph_scalars(graph, filtered_snapshot)

        id_mapper = self._build_identity_id_mapper(available_deps)

        # The restored nodes keep the numbers the version stored, and the counter is not
        # lowered: numbers issued since the version was saved are never issued again.
        node_mapper = self._graph_strategy.recreate_graph_children(
            graph,
            filtered_snapshot,
            id_mapper,
            user=user,
            # The restored nodes are the version's nodes, so a diff can match them.
            keep_node_uuids=True,
            preserve_node_numbers=True,
        )

        return node_mapper

    def _update_graph_scalars(self, graph: Graph, snapshot: dict) -> None:
        """
        Updates graphs fields from version snapshot
        """
        update_fields = []
        graph_scalar_fields = [
            field.name
            for field in graph._meta.get_fields()
            if not field.is_relation and field.name not in _EXCLUDED_GRAPH_SCALARS
        ]
        for field in graph_scalar_fields:
            if field in snapshot:
                setattr(graph, field, snapshot[field])
                update_fields.append(field)
        if update_fields:
            graph.save(update_fields=update_fields)

    def _build_identity_id_mapper(self, available_deps: dict) -> IDMapper:
        id_mapper = IDMapper()
        # The code's secrets come back through restore_secret_declarations, not the snapshot.
        id_mapper.secret_binder = NoSecretBinding()
        for entity_type_value, ids in available_deps.items():
            entity_type = _DEPENDENCY_ENTITY_TYPES.get(entity_type_value)
            if entity_type is None:
                continue
            for entity_id in ids:
                id_mapper.map(entity_type, entity_id, entity_id, was_created=False)
        return id_mapper

    def convert_snapshot_to_current_version(self, snapshot: dict) -> dict:
        pseudo_bundle = {
            EntityType.GRAPH: [snapshot],
            "version": snapshot.get("version", 1),
            "main_entity": EntityType.GRAPH,
        }
        converted = VersionConverter.convert(pseudo_bundle)
        return converted[EntityType.GRAPH][0]

    def create_graph_from_snapshot(
        self,
        filtered_snapshot: dict,
        available_deps: dict,
        *,
        graph_name: str,
        version_name: str,
        org_id: int,
        user=None,
    ) -> tuple[Graph, IDMapper]:
        """
        Create a brand-new Graph from a filtered snapshot.
        The new graph is independent — no GraphVersion rows, own id/uuid.
        `user` authors the new graph and every node recreated in it, and is recorded
        as their last editor.
        """
        snapshot_copy = deepcopy(filtered_snapshot)

        # make sure no extremely long name allowed
        suggest_name = f"{graph_name} from {version_name}"
        new_graph_name = suggest_name[:80] + "..." if len(suggest_name) > 80 else suggest_name

        snapshot_copy["description"] = (
            f'Flow created from "{version_name}" version of "{graph_name}" flow'
        )
        snapshot_copy.pop("id", None)
        snapshot_copy.pop("uuid", None)

        id_mapper = self._build_identity_id_mapper(available_deps)

        snapshot_copy["metadata"] = self._graph_strategy.update_metadata(
            snapshot_copy.get("metadata") or {}, id_mapper
        )

        nodes_data = snapshot_copy.pop("nodes", [])
        edges_data = snapshot_copy.pop("edge_list", [])

        with transaction.atomic():
            snapshot_copy["name"] = next_copy_name(Graph, org_id=org_id, base_name=new_graph_name)

        serializer = self._graph_strategy.serializer_class(data=snapshot_copy)
        serializer.is_valid(raise_exception=True)
        graph = serializer.save(org_id=org_id, created_by=resolve_author(user))

        start_node = StartNode.objects.filter(graph=graph).first()
        PersistentVariablesService().seed_for_copy(
            graph, start_node.variables if start_node else {}
        )

        node_mapper = self._graph_strategy.recreate_graph_children(
            graph,
            {
                "nodes": nodes_data,
                "edge_list": edges_data,
            },
            id_mapper,
            user=user,
            # A new flow: its nodes are new, not the version's.
            keep_node_uuids=False,
        )
        record_last_edit(graph, user)

        return graph, node_mapper

    def change_old_warnings_ids(self, warning_msgs: list[dict], node_mapper: IDMapper) -> None:
        for w in warning_msgs:
            old_id = w.get("node_id")
            if not old_id:
                continue
            new_id = node_mapper.get_or_none(NODE_MAPPING_KEY, old_id)
            if new_id is None:
                # The node was not recreated, so no current id exists. Drop the key
                # rather than leave the snapshot id behind — it would point at an
                # unrelated node in the restored graph. Raising here would turn a
                # successful restore into a 500 over a cosmetic field.
                w.pop("node_id", None)
                continue
            w["node_id"] = new_id
