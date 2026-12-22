from collections import defaultdict
from dataclasses import dataclass
from itertools import chain

from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver, _shown_reference
from rbac.models.enums import Permission, ResourceType
from tables.models import Secret
from tables.services.secrets.usage_sources import (
    CATEGORY_FLOWS,
    CATEGORY_ORDER,
    HITS_ASSEMBLERS,
    MARKER_USAGE_SOURCES,
    READABLE_NEVER,
    SHAPE_NAMED,
    SHAPE_PROJECTIONS,
    UsageHit,
    secret_ids_by_marker_name,
    usage_sources,
)

_FLOW = kind_for("flow")


@dataclass(frozen=True)
class UsageCounts:
    """How many resources referencing one secret the caller is and is not shown.

    A flow or a tool is always shown, at least by its name, so it counts as readable.
    """

    readable: int
    hidden: int


class SecretUsageService:
    """Answers "what breaks if I delete this secret?" for one organization.

    A flow or a tool that uses the secret is always named. Of a flow the caller cannot
    view, the name is all that is shown: no id and no nodes. Any other resource is
    shown only to a caller that may read its resource type, and counted as hidden
    otherwise.
    """

    def counts(
        self, *, org_id: int, effective, secret_ids: set[int] | None = None
    ) -> dict[int, UsageCounts]:
        """secret_id -> readable/hidden counts of distinct resources referencing it."""
        if secret_ids is None:
            secret_ids = self._secret_ids(org_id=org_id)
        if not secret_ids:
            return {}

        readable_types = self.readable_types(effective=effective)
        readable_keys: dict[int, set] = defaultdict(set)
        hidden_keys: dict[int, set] = defaultdict(set)
        for secret_id, usage_key, is_readable in self._count_rows(
            org_id=org_id,
            secret_ids=secret_ids,
            readable_types=readable_types,
            entity_permissions=EntityPermissionResolver(effective, org_id),
        ):
            bucket = readable_keys if is_readable else hidden_keys
            bucket[secret_id].add(usage_key)

        return {
            secret_id: UsageCounts(
                readable=len(readable_keys[secret_id]),
                hidden=len(hidden_keys[secret_id] - readable_keys[secret_id]),
            )
            for secret_id in secret_ids
        }

    def totals(self, *, org_id: int, secret_ids: set[int]) -> dict[int, int]:
        """secret_id -> how many distinct resources use it, whatever the caller may read.

        A count, never names, so no permissions are involved: every usage is
        counted once, as `counts()` would count readable plus hidden.
        """
        usage_keys: dict[int, set] = defaultdict(set)
        for secret_id, usage_key, _ in self._count_rows(
            org_id=org_id,
            secret_ids=secret_ids,
            readable_types=frozenset(),
            entity_permissions=None,
        ):
            usage_keys[secret_id].add(usage_key)
        return {secret_id: len(usage_keys[secret_id]) for secret_id in secret_ids}

    def count_for(self, *, secret: Secret, effective) -> UsageCounts:
        """One secret's counts."""
        return self.counts(org_id=secret.org_id, effective=effective, secret_ids={secret.pk})[
            secret.pk
        ]

    @staticmethod
    def _count_rows(
        *,
        org_id: int,
        secret_ids: set[int],
        readable_types: frozenset[str],
        entity_permissions: EntityPermissionResolver | None,
    ):
        """(secret_id, usage_key, is_readable) from every source, for the given secrets.

        A constant number of queries, whatever the number of secrets: one UNION over
        the FK and declaration sources, one for the names markers bind to, and one per
        marker source. A resource referencing a secret in several ways yields one
        usage_key several times; callers count distinct keys. Without `entity_permissions`
        and with no readable types every row is unreadable, which is what a
        permission-free total needs.
        """
        first, *rest = [
            source.count_pairs(
                org_id=org_id,
                secret_ids=secret_ids,
                readability=(
                    READABLE_NEVER
                    if entity_permissions is None
                    else source.readability(
                        readable_types=readable_types,
                        org_id=org_id,
                        entity_permissions=entity_permissions,
                    )
                ),
            )
            for source in usage_sources()
        ]
        secret_ids_by_name = secret_ids_by_marker_name(org_id=org_id, secret_ids=secret_ids)
        marker_pairs = [
            source.count_pairs(
                org_id=org_id,
                secret_ids_by_name=secret_ids_by_name,
                readability=source.readability(readable_types=readable_types),
            )
            for source in MARKER_USAGE_SOURCES
        ]
        return chain(first.union(*rest), *marker_pairs)

    @staticmethod
    def readable_types(*, effective) -> frozenset[str]:
        """Every resource type the caller holds READ on."""
        return frozenset(
            resource_type.value
            for resource_type in ResourceType
            if effective.can(resource_type.value, Permission.READ)
        )

    def summary(self, *, secret: Secret, effective) -> dict:
        """The usage payload for one secret, limited to what the caller is shown of each resource."""
        readable_types = self.readable_types(effective=effective)
        entity_permissions = EntityPermissionResolver(effective, secret.org_id)
        hits = self._collect(
            org_id=secret.org_id,
            secret_ids={secret.pk},
            readable_types=readable_types,
            entity_permissions=entity_permissions,
        )
        viewable_flow_ids = entity_permissions._viewable_ids(
            _FLOW,
            [hit.resource_id for hit in hits if hit.category == CATEGORY_FLOWS],
        )

        categories = []
        for key in CATEGORY_ORDER:
            category = self._category(key=key, hits=hits, viewable_flow_ids=viewable_flow_ids)
            if category is not None:
                categories.append(category)

        counts = self.count_for(secret=secret, effective=effective)
        return {
            "readable_total": sum(len(category["items"]) for category in categories),
            "hidden_total": counts.hidden,
            "categories": categories,
        }

    def _category(
        self, *, key: str, hits: list[UsageHit], viewable_flow_ids: set[int]
    ) -> dict | None:
        """One category, or None when it has no items."""
        relevant = [hit for hit in hits if hit.category == key]
        if not relevant:
            return None

        items = (
            self._flow_items(hits=relevant, viewable_flow_ids=viewable_flow_ids)
            if key == CATEGORY_FLOWS
            else self._named_items(hits=relevant)
        )
        return {"key": key, "items": items}

    @staticmethod
    def _flow_items(*, hits: list[UsageHit], viewable_flow_ids: set[int]) -> list[dict]:
        """One item per flow, carrying one entry per secret-using code block of each node.

        A flow the caller cannot view is one item with its name alone: no id, no nodes.

        A node declaring the secret in two blocks (a decision table's pre and post)
        yields two entries sharing one `id`. No dedupe happens here: `_collect()`
        combines the flow sources with a distinct UNION whose rows carry the node id
        and code field, and the summary asks about one secret, so each
        (node, code_field) pair already arrives exactly once.
        """
        flows: dict[int, dict] = {}
        for hit in hits:
            is_viewable = hit.resource_id in viewable_flow_ids
            flow = flows.setdefault(
                hit.resource_id,
                {
                    **_shown_reference(hit.resource_id, hit.resource_name, viewable=is_viewable),
                    "nodes": [],
                },
            )
            if not is_viewable:
                continue
            flow["nodes"].append(
                {
                    "id": hit.node_id,
                    "node_number": hit.node_number,
                    "name": hit.node_name,
                    "node_type": hit.node_type,
                    "code_field": hit.code_field,
                }
            )

        for flow in flows.values():
            flow["nodes"].sort(
                key=lambda node: (
                    node["name"] or "",
                    # node_number is nullable: unnumbered nodes sort after numbered ones.
                    node["node_number"] is None,
                    node["node_number"] or 0,
                    node["node_type"],
                    node["code_field"] or "",
                    # Breaks ties between namesakes sharing a number (or both lacking
                    # one), which UNION row order would otherwise decide.
                    node["id"],
                )
            )
        return sorted(flows.values(), key=lambda flow: (flow["name"] or "", flow["id"] or 0))

    @staticmethod
    def _named_items(*, hits: list[UsageHit]) -> list[dict]:
        """One item per distinct resource type and id; namesakes stay separate items."""
        names = {(hit.resource_type, hit.resource_id): hit.resource_name for hit in hits}
        return [
            {"id": resource_id, "name": name, "type": resource_type}
            for (resource_type, resource_id), name in sorted(
                names.items(), key=lambda item: (item[1], item[0][0], item[0][1])
            )
        ]

    @staticmethod
    def _secret_ids(*, org_id: int) -> set[int]:
        """Every secret id in the org."""
        return set(Secret.objects.filter(org_id=org_id).values_list("id", flat=True))

    @staticmethod
    def _collect(
        *,
        org_id: int,
        secret_ids: set[int],
        readable_types: frozenset[str],
        entity_permissions: EntityPermissionResolver,
    ) -> list[UsageHit]:
        """Every readable hit, in one query per column shape plus the marker sources' queries.

        A config referencing the secret both by FK and by marker yields two equal named
        hits; `_named_items` lists them once.
        """
        if not secret_ids:
            return []

        by_shape: dict[str, list] = defaultdict(list)
        for source in usage_sources():
            readability = source.readability(
                readable_types=readable_types,
                org_id=org_id,
                entity_permissions=entity_permissions,
            )
            if readability == READABLE_NEVER:
                continue
            by_shape[source.detail_shape].append((source, readability))

        hits: list[UsageHit] = []
        for shape, entries in by_shape.items():
            projection = SHAPE_PROJECTIONS[shape]
            querysets = [
                getattr(source, projection)(
                    org_id=org_id, secret_ids=secret_ids, readability=readability
                )
                for source, readability in entries
            ]
            first, *rest = querysets
            rows = first.union(*rest) if rest else first
            hits.extend(HITS_ASSEMBLERS[shape](rows=rows))

        marker_sources = [
            source
            for source in MARKER_USAGE_SOURCES
            if source.readability(readable_types=readable_types) != READABLE_NEVER
        ]
        if marker_sources:
            secret_ids_by_name = secret_ids_by_marker_name(org_id=org_id, secret_ids=secret_ids)
            for source in marker_sources:
                rows = source.named_rows(org_id=org_id, secret_ids_by_name=secret_ids_by_name)
                hits.extend(HITS_ASSEMBLERS[SHAPE_NAMED](rows=rows))
        return hits


secret_usage_service = SecretUsageService()
