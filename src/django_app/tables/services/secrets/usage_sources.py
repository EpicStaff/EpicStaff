from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass

from ai_models.models import DecisionConfig, EmbeddingConfig, LLMConfig
from django.db.models import (
    BooleanField,
    Exists,
    ExpressionWrapper,
    OuterRef,
    Q,
    TextField,
    Value,
)
from django.db.models.functions import Cast, Concat
from rbac.access.entity_permissions.kinds import EntityPermissionKind
from rbac.access.entity_permissions.registry import PER_ENTITY_RESOURCE_TYPES, kind_for_model
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.scoping.fields import org_visible_queryset
from tables.models import (
    Secret,
)
from tables.models.graph_models import (
    TelegramTriggerNode,
    WebhookTriggerNode,
)
from tables.models.webhook_models import WebhookTriggerAuth

# Shared with the declaration validator so the two features cannot drift on which
# node types exist or what their wire values are.
from tables.services.secrets.python_code_sites import (
    PYTHON_CODE_SITES,
    PythonCodeSite,
)
from tables.services.secrets.secret_resolver import extract_secret_marker_names
from tools.models import McpTool
from utils.secret_marker import SECRET_MARKER_PREFIX

CATEGORY_FLOWS = "flows"
CATEGORY_TOOLS = "tools"
CATEGORY_LLM_CONFIGS = "llm_configs"
CATEGORY_CHANNELS = "channels"

#: Fixed emission order for `categories` in the detail payload.
CATEGORY_ORDER = (
    CATEGORY_FLOWS,
    CATEGORY_TOOLS,
    CATEGORY_LLM_CONFIGS,
    CATEGORY_CHANNELS,
)

#: Telegram is an FK site rather than a Python-code site, so it lives here rather
#: than in python_code_sites.
NODE_TYPE_TELEGRAM_TRIGGER = "telegram-trigger"

RESOURCE_TYPE_LLM_CONFIG = "llm_config"
RESOURCE_TYPE_DECISION_CONFIG = "decision_config"
RESOURCE_TYPE_EMBEDDING_CONFIG = "embedding_config"
RESOURCE_TYPE_MCP_TOOL = "mcp_tool"
RESOURCE_TYPE_PYTHON_CODE_TOOL = "python_code_tool"
RESOURCE_TYPE_WEBHOOK_TRIGGER_AUTH = "webhook_trigger_auth"

#: Sentinels returned by `UsageSource.readability()` when no SQL is needed.
READABLE_ALWAYS = "always"
READABLE_NEVER = "never"

RBAC_FLOWS = "flows"
RBAC_TOOLS = "tools"
RBAC_LLM_CONFIGS = "llm_configs"


@dataclass(frozen=True)
class ConditionalPath:
    """A resource type that grants visibility only while a live in-org row references this source's trigger.

    When the referencing row belongs to an item that takes per-item rules (a trigger
    node of a flow), only the rows of items the caller may view count, and the resource
    type itself is not asked.
    """

    resource_type: str
    model: type
    trigger_field: str
    """FK on `model` pointing at the WebhookTrigger."""
    outer_field: str
    """Field on the source model holding the trigger id."""
    org_path: str
    """ORM path from `model` to the org id."""
    extra_filter: dict | None = None
    """Extra conditions, e.g. excluding soft-deleted rows."""

    def grants(self, *, readable_types: frozenset[str]) -> bool:
        """Return whether a referencing row can make the trigger visible to the caller at all."""
        return self._item_kind is not None or self.resource_type in readable_types

    def exists(self, *, org_id: int, entity_permissions: EntityPermissionResolver) -> Exists:
        """An EXISTS subquery true when a live in-org row the caller may see references this row's trigger."""
        manager = getattr(self.model, "all_objects", self.model.objects)
        rows = manager.filter(
            **{
                self.trigger_field: OuterRef(self.outer_field),
                self.org_path: org_id,
                **(self.extra_filter or {}),
            }
        )
        if self._item_kind is not None:
            viewable_items = entity_permissions.accessible(self._item_kind).values("pk")
            rows = rows.filter(**{f"{self._item_path}__in": viewable_items})
        return Exists(rows)

    @property
    def _item_path(self) -> str:
        """ORM path from `model` to the row that owns it, the one `org_path` reads the org of."""
        return self.org_path.removesuffix("__org_id")

    @property
    def _item_kind(self) -> EntityPermissionKind | None:
        """The kind of that owning row, when it takes per-item rules."""
        return kind_for_model(self.model._meta.get_field(self._item_path).related_model)


# The two column shapes the sources fall into. Sources sharing a shape share
# a column list, so the detail path unions each group as-is instead of padding every
# branch out to one common shape with typed NULLs.
SHAPE_NAMED = "named"
SHAPE_NODE = "node"


@dataclass(frozen=True)
class UsageHit:
    """One place a secret is referenced."""

    secret_id: int
    category: str
    resource_id: int | None = None
    """The Graph, for flows; the resource itself, for tools, configs and channels.
    Names are not unique for every model, so this is what tells two namesakes apart."""
    resource_name: str = ""
    """Flow name, or the tool / config display name."""
    node_id: int | None = None
    """Flows only — the node's primary key. Names repeat within a graph, so this is
    what tells two nodes apart."""
    node_number: int | None = None
    """Flows only — the node's display-only "#N" badge; nullable."""
    node_name: str | None = None
    """Flows only."""
    node_type: str | None = None
    """Flows only — one of the NODE_TYPE_* values."""
    code_field: str | None = None
    """Which code block declares the secret, for nodes that own more than one."""
    resource_type: str | None = None
    """Named resources only — one of the RESOURCE_TYPE_* values."""


@dataclass(frozen=True)
class UsageSource:
    """One place the platform can reference a Secret."""

    model: type
    secret_path: str
    """ORM path from `model` to the secret id — "api_key_secret_id" for an FK site,
    "python_code__secrets__id" for a declaration site."""
    category: str
    org_path: str | None
    """ORM path from `model` to the org id. None means a hybrid resource that must be
    scoped with org_visible_queryset instead: built-ins carry org=NULL, so an org_id
    filter would hide them."""
    name_field: str
    """ORM path to the display name."""
    rbac_resource_types: frozenset[str]
    """RBAC resource types that grant READ visibility of this resource unconditionally.
    A resource of a type that takes per-item rules (a flow, a tool) is always named:
    how much of it is shown is decided per item, by whoever renders it."""
    id_field: str = "pk"
    """ORM path to the id of the resource a named row reports: the row's own pk, unless
    the name comes through a relation, in which case the related row's id. Unused for
    flows, which are identified by graph."""
    node_type: str | None = None
    """A NODE_TYPE_* value for flow nodes; None for standalone resources."""
    code_field: str | None = None
    """The PythonCode field this source reads, reported so the payload can name the
    block. None for FK sites, which declare nothing in code."""
    resource_type: str | None = None
    """A RESOURCE_TYPE_* value identifying which model a named resource is, so two
    models of one category cannot merge on a shared id. None for flows, which are
    keyed by graph."""
    extra_filter: dict | None = None
    """Additional `.filter(**extra_filter)` applied in `_scoped()`, alongside the
    org/secret filtering every source already gets. `None` (the default) is a
    no-op -- every existing entry omits this and behaves exactly as before.
    Needed when one model's secret FK is shared by more than one conceptual
    site and each site's `UsageSource` entry must exclude the rows the other
    entry already covers."""
    graph_path: str = "graph"
    """ORM path from `model` to its owning `Graph`, for flow (SHAPE_NODE)
    sources only. Defaults to `"graph"`, which is correct for every
    existing flow-node model (the FK is direct) -- every existing entry omits
    this and behaves exactly as before. Overridden by sources whose model
    reaches `Graph` only through a nested relation."""
    conditional_paths: tuple[ConditionalPath, ...] = ()
    """Resource types that grant visibility only while a referencing row exists."""

    def count_pairs(self, *, org_id: int, secret_ids: set[int], readability):
        """(secret_id, resource_key, is_readable) as a queryset, for the union in counts()."""
        return (
            self._scoped(org_id=org_id, secret_ids=secret_ids)
            .annotate(
                usage_key=self._key_expression(),
                is_readable=self._readable_expression(readability=readability),
            )
            .values_list(self.secret_path, "usage_key", "is_readable")
        )

    @property
    def detail_shape(self) -> str:
        """Which projection this source contributes to in the detail union."""
        return SHAPE_NODE if self.category == CATEGORY_FLOWS else SHAPE_NAMED

    def named_rows(self, *, org_id: int, secret_ids: set[int], readability):
        """(secret_id, category, resource_type, resource_id, name) for a standalone resource.

        `resource_id` must stay in the projection: the detail path combines sources with
        a distinct UNION, and without it two same-named resources of one type collapse.
        """
        return (
            self.readable_scoped(org_id=org_id, secret_ids=secret_ids, readability=readability)
            .annotate(
                usage_category=Value(self.category, output_field=TextField()),
                usage_resource_type=Value(self.resource_type, output_field=TextField()),
                usage_name=Cast(self.name_field, output_field=TextField()),
            )
            .values_list(
                self.secret_path,
                "usage_category",
                "usage_resource_type",
                self.id_field,
                "usage_name",
            )
        )

    def node_rows(self, *, org_id: int, secret_ids: set[int], readability):
        """(secret_id, node_type, graph_id, graph_name, node_id, node_number, node_name, code_field).

        `graph_id` is passed straight through (no Cast) so it stays a real
        int, matching every existing caller (`hits_from_node_rows` etc.) that
        assigns it to `UsageHit.resource_id: int | None`.

        `node_id` must stay in the projection: the detail path combines sources
        with a distinct UNION, and without it two same-named nodes of one type in
        one graph produce identical rows and collapse into one.
        """
        return (
            self.readable_scoped(org_id=org_id, secret_ids=secret_ids, readability=readability)
            .annotate(
                usage_node_type=Value(self.node_type, output_field=TextField()),
                usage_graph_name=Cast(f"{self.graph_path}__name", output_field=TextField()),
                usage_node_name=Cast(self.name_field, output_field=TextField()),
                usage_code_field=Value(self.code_field, output_field=TextField()),
            )
            .values_list(
                self.secret_path,
                "usage_node_type",
                f"{self.graph_path}_id",
                "usage_graph_name",
                "id",
                "node_number",
                "usage_node_name",
                "usage_code_field",
            )
        )

    def readability(
        self,
        *,
        readable_types: frozenset[str],
        org_id: int,
        entity_permissions: EntityPermissionResolver,
    ):
        """READABLE_ALWAYS, READABLE_NEVER, or a Q deciding visibility row by row."""
        if self.rbac_resource_types & (readable_types | PER_ENTITY_RESOURCE_TYPES):
            return READABLE_ALWAYS
        granted = [
            path for path in self.conditional_paths if path.grants(readable_types=readable_types)
        ]
        if not granted:
            return READABLE_NEVER
        condition = Q(granted[0].exists(org_id=org_id, entity_permissions=entity_permissions))
        for path in granted[1:]:
            condition |= Q(path.exists(org_id=org_id, entity_permissions=entity_permissions))
        return condition

    def readable_scoped(self, *, org_id: int, secret_ids: set[int], readability):
        """Scoped rows narrowed to the readable ones, for the itemised detail path."""
        rows = self._scoped(org_id=org_id, secret_ids=secret_ids)
        if readability == READABLE_ALWAYS:
            return rows
        return rows.filter(readability)

    @staticmethod
    def _readable_expression(*, readability):
        """The boolean column marking rows the caller may see."""
        if readability == READABLE_ALWAYS:
            return Value(True, output_field=BooleanField())
        if readability == READABLE_NEVER:
            return Value(False, output_field=BooleanField())
        return ExpressionWrapper(readability, output_field=BooleanField())

    def _scoped(self, *, org_id: int, secret_ids: set[int]):
        """Rows of this source in this org that point at one of these secrets."""
        rows = (
            self.model.objects.filter(**{self.org_path: org_id})
            if self.org_path is not None
            else org_visible_queryset(model=self.model, org_id=org_id)
        )
        rows = rows.filter(**{f"{self.secret_path}__in": secret_ids})
        if self.extra_filter:
            rows = rows.filter(**self.extra_filter)
        # order_by() cleared because a combined (UNION) query rejects ordered
        # operands, and count_pairs() feeds exactly that.
        return rows.order_by()

    def _key_expression(self):
        """The text expression whose distinct values ARE the resources counted."""
        if self.category == CATEGORY_FLOWS:
            return Concat(
                Value(f"{CATEGORY_FLOWS}:"),
                Cast(f"{self.graph_path}_id", output_field=TextField()),
                output_field=TextField(),
            )
        return Concat(
            Value(f"{self.category}:{self.resource_type}:"),
            Cast(self.id_field, output_field=TextField()),
            output_field=TextField(),
        )


@dataclass(frozen=True)
class MarkerUsageSource:
    """A model whose dict fields may name a secret in `epicstaff_secret(<name>)` markers.

    The counterpart of `UsageSource` for the resolver's marker convention: a marker
    names its secret by name, not id, inside a string value, so there is no column to
    filter or join on. The rows that may hold a marker are read from the database and
    their markers parsed with the resolver's own parser (`extract_secret_marker_names`);
    which secret a name binds to comes from `secret_ids_by_marker_name`. The rows this
    yields have the shapes of `UsageSource.count_pairs` and `UsageSource.named_rows`
    and the same usage key, so a row referencing a secret both by FK and by marker is
    one resource, counted and listed once.
    """

    model: type
    marker_fields: tuple[str, ...]
    """Fields whose top-level string values the resolver reads markers from."""
    category: str
    org_path: str
    """ORM path from `model` to the org id."""
    name_field: str
    rbac_resource_types: frozenset[str]
    """RBAC resource types that grant READ visibility of this resource."""
    resource_type: str
    """A RESOURCE_TYPE_* value; the same as the model's FK source, so the two merge."""

    def readability(self, *, readable_types: frozenset[str]) -> str:
        """READABLE_ALWAYS or READABLE_NEVER: no row-by-row condition applies here."""
        return READABLE_ALWAYS if readable_types & self.rbac_resource_types else READABLE_NEVER

    def count_pairs(
        self, *, org_id: int, secret_ids_by_name: Mapping[str, set[int]], readability: str
    ) -> list[tuple[int, str, bool]]:
        """(secret_id, resource_key, is_readable), as `UsageSource.count_pairs` yields."""
        is_readable = readability == READABLE_ALWAYS
        return [
            (secret_id, self._usage_key(resource_id=resource_id), is_readable)
            for secret_id, resource_id, _ in self._hits(
                org_id=org_id, secret_ids_by_name=secret_ids_by_name
            )
        ]

    def named_rows(
        self, *, org_id: int, secret_ids_by_name: Mapping[str, set[int]]
    ) -> list[tuple[int, str, str, int, str]]:
        """(secret_id, category, resource_type, resource_id, name), as `UsageSource.named_rows` yields."""
        return [
            (secret_id, self.category, self.resource_type, resource_id, name)
            for secret_id, resource_id, name in self._hits(
                org_id=org_id, secret_ids_by_name=secret_ids_by_name
            )
        ]

    def _hits(
        self, *, org_id: int, secret_ids_by_name: Mapping[str, set[int]]
    ) -> list[tuple[int, int, str]]:
        """(secret_id, row pk, display name) for every in-org row with a marker naming one of the secrets.

        One query. Only rows whose marker fields contain the marker's literal prefix are
        read; the parser then decides which names they hold.
        """
        if not secret_ids_by_name:
            return []
        may_hold_marker = Q()
        annotations = {}
        for field_name in self.marker_fields:
            text_alias = f"{field_name}_as_text"
            annotations[text_alias] = Cast(field_name, output_field=TextField())
            may_hold_marker |= Q(**{f"{text_alias}__contains": SECRET_MARKER_PREFIX})
        rows = (
            self.model.objects.filter(**{self.org_path: org_id})
            .annotate(**annotations)
            .filter(may_hold_marker)
            .values_list("pk", self.name_field, *self.marker_fields)
        )
        hits = []
        for resource_id, name, *marker_values in rows:
            marker_names = set().union(*map(extract_secret_marker_names, marker_values))
            for marker_name in marker_names & secret_ids_by_name.keys():
                hits.extend(
                    (secret_id, resource_id, name) for secret_id in secret_ids_by_name[marker_name]
                )
        return hits

    def _usage_key(self, *, resource_id: int) -> str:
        """The key `UsageSource._key_expression` builds in SQL for a named resource."""
        return f"{self.category}:{self.resource_type}:{resource_id}"


def secret_ids_by_marker_name(*, org_id: int, secret_ids: set[int]) -> dict[str, set[int]]:
    """Map each marker name to the ones of `secret_ids` a marker of that name references.

    A marker binds by name in the secret's organization, and only a live secret
    resolves (`SecretResolver` reads `Secret.objects`), so a live secret owns the
    markers of its name. A binned secret keeps them only while no live secret has its
    name: a restore then gives it its name back and the markers resolve to it again,
    while a live namesake would make the restore rename it. Two binned namesakes both
    claim the name, as either could be restored first. One query.
    """
    if not secret_ids:
        return {}
    requested = Secret.all_objects.filter(org_id=org_id, system=False, pk__in=secret_ids)
    rows = list(
        Secret.all_objects.filter(org_id=org_id, system=False)
        .filter(Q(pk__in=secret_ids) | Q(active=True, name__in=requested.values("name")))
        .values_list("pk", "name", "active")
    )
    live_names = {name for _, name, active in rows if active}
    secret_ids_by_name: dict[str, set[int]] = defaultdict(set)
    for secret_id, name, active in rows:
        if secret_id in secret_ids and (active or name not in live_names):
            secret_ids_by_name[name].add(secret_id)
    return dict(secret_ids_by_name)


def hits_from_named_rows(*, rows) -> list[UsageHit]:
    """Standalone resources, reported by their own ids and names."""
    return [
        UsageHit(
            secret_id=secret_id,
            category=category,
            resource_type=resource_type,
            resource_id=resource_id,
            resource_name=name,
        )
        for secret_id, category, resource_type, resource_id, name in rows
    ]


def hits_from_node_rows(*, rows) -> list[UsageHit]:
    """Named graph nodes, reported under `flows` beneath their own flow."""
    return [
        UsageHit(
            secret_id=secret_id,
            category=CATEGORY_FLOWS,
            resource_id=graph_id,
            resource_name=graph_name,
            node_id=node_id,
            node_number=node_number,
            node_name=node_name,
            node_type=node_type,
            code_field=code_field,
        )
        for (
            secret_id,
            node_type,
            graph_id,
            graph_name,
            node_id,
            node_number,
            node_name,
            code_field,
        ) in rows
    ]


#: Assembler per shape, so the service can group, union and assemble without a branch.
HITS_ASSEMBLERS = {
    SHAPE_NAMED: hits_from_named_rows,
    SHAPE_NODE: hits_from_node_rows,
}

#: Projection method name per shape, paired with the assembler above.
SHAPE_PROJECTIONS = {
    SHAPE_NAMED: "named_rows",
    SHAPE_NODE: "node_rows",
}


def _from_python_code_site(*, site: PythonCodeSite) -> UsageSource:
    """A PythonCode declaration site, read as a usage source."""
    is_flow = bool(site.node_type)
    return UsageSource(
        model=site.model,
        secret_path=f"{site.code_field}__secrets__id",
        category=CATEGORY_FLOWS if is_flow else CATEGORY_TOOLS,
        org_path=site.org_path,
        name_field=site.name_field,
        rbac_resource_types=frozenset({RBAC_FLOWS if is_flow else RBAC_TOOLS}),
        node_type=site.node_type,
        code_field=site.code_field,
        resource_type=None if is_flow else RESOURCE_TYPE_PYTHON_CODE_TOOL,
    )


#: Flows reach a WebhookTrigger only while a live trigger node points at it; both
#: back-references are SET_NULL, so deleting the referencing node produces an orphan.
_WEBHOOK_CONDITIONAL_PATHS: tuple[ConditionalPath, ...] = (
    ConditionalPath(
        resource_type=RBAC_FLOWS,
        model=WebhookTriggerNode,
        trigger_field="webhook_trigger_id",
        outer_field="trigger_id",
        org_path="graph__org_id",
        extra_filter={"active": True},
    ),
    ConditionalPath(
        resource_type=RBAC_FLOWS,
        model=TelegramTriggerNode,
        trigger_field="webhook_trigger_id",
        outer_field="trigger_id",
        org_path="graph__org_id",
        extra_filter={"active": True},
    ),
)


# The sources of the apps that ship with `tables`; other apps add theirs with
# `register_usage_sources`. All of them: `usage_sources()`.
TABLES_USAGE_SOURCES: tuple[UsageSource, ...] = (
    # --- FK-declared: the secret is chosen by reference ---
    UsageSource(
        model=LLMConfig,
        secret_path="api_key_secret_id",
        category=CATEGORY_LLM_CONFIGS,
        org_path="org_id",
        name_field="custom_name",
        rbac_resource_types=frozenset({RBAC_LLM_CONFIGS}),
        resource_type=RESOURCE_TYPE_LLM_CONFIG,
    ),
    UsageSource(
        model=DecisionConfig,
        secret_path="api_key_secret_id",
        category=CATEGORY_LLM_CONFIGS,
        org_path="org_id",
        name_field="custom_name",
        rbac_resource_types=frozenset({RBAC_LLM_CONFIGS}),
        resource_type=RESOURCE_TYPE_DECISION_CONFIG,
    ),
    UsageSource(
        model=EmbeddingConfig,
        secret_path="api_key_secret_id",
        category=CATEGORY_LLM_CONFIGS,
        org_path="org_id",
        name_field="custom_name",
        rbac_resource_types=frozenset({RBAC_LLM_CONFIGS}),
        resource_type=RESOURCE_TYPE_EMBEDDING_CONFIG,
    ),
    UsageSource(
        model=McpTool,
        secret_path="auth_secret_id",
        category=CATEGORY_TOOLS,
        org_path="org_id",
        name_field="name",
        rbac_resource_types=frozenset({RBAC_TOOLS}),
        resource_type=RESOURCE_TYPE_MCP_TOOL,
    ),
    UsageSource(
        model=TelegramTriggerNode,
        secret_path="telegram_bot_api_key_secret_id",
        category=CATEGORY_FLOWS,
        org_path="graph__org_id",
        name_field="node_name",
        rbac_resource_types=frozenset({RBAC_FLOWS}),
        node_type=NODE_TYPE_TELEGRAM_TRIGGER,
    ),
    UsageSource(
        model=WebhookTriggerAuth,
        secret_path="secret_id",
        category=CATEGORY_CHANNELS,
        org_path="trigger__org_id",
        name_field="trigger__path",
        id_field="trigger_id",
        rbac_resource_types=frozenset({RBAC_LLM_CONFIGS}),
        conditional_paths=_WEBHOOK_CONDITIONAL_PATHS,
        resource_type=RESOURCE_TYPE_WEBHOOK_TRIGGER_AUTH,
    ),
    # --- declaration-declared: PythonCode.secrets IS the allow-list ---
    *(_from_python_code_site(site=site) for site in PYTHON_CODE_SITES),
)


#: Every model configuration field a run resolves `epicstaff_secret(<name>)` markers in
#: (a field whose name ends in `extra_headers` or `connection`, see `SecretResolver`),
#: grouped by model. Markers in a surface tool's `settings` are not covered here. Each
#: config is also in TABLES_USAGE_SOURCES through its API-key FK; the shared
#: resource_type makes the two one resource.
MARKER_USAGE_SOURCES: tuple[MarkerUsageSource, ...] = (
    MarkerUsageSource(
        model=LLMConfig,
        marker_fields=("extra_headers", "connection"),
        category=CATEGORY_LLM_CONFIGS,
        org_path="org_id",
        name_field="custom_name",
        rbac_resource_types=frozenset({RBAC_LLM_CONFIGS}),
        resource_type=RESOURCE_TYPE_LLM_CONFIG,
    ),
    MarkerUsageSource(
        model=EmbeddingConfig,
        marker_fields=("extra_headers", "connection"),
        category=CATEGORY_LLM_CONFIGS,
        org_path="org_id",
        name_field="custom_name",
        rbac_resource_types=frozenset({RBAC_LLM_CONFIGS}),
        resource_type=RESOURCE_TYPE_EMBEDDING_CONFIG,
    ),
)

_registered_usage_sources: list[UsageSource] = []


def register_usage_sources(*sources: UsageSource) -> None:
    """Add places another app's models reference a Secret, called from the app's `ready()`.

    A secret they reference counts as used: it is listed in its usage and refuses deletion.
    """
    _registered_usage_sources.extend(sources)


def usage_sources() -> tuple[UsageSource, ...]:
    """Every place a Secret can be referenced: `TABLES_USAGE_SOURCES` and the registered ones."""
    return (*TABLES_USAGE_SOURCES, *_registered_usage_sources)
