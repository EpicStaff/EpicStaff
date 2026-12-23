import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Generic, Protocol, TypeVar

from app.filtering.ast import FieldSpec, FilterNode
from app.filtering.constants import FLATTENED_OPS, SELECT_OPS
from pydantic import BaseModel
from src.shared.audit.token import AUDIT_TOKEN_ORG_CREATED_AT_CLAIM
from src.shared.models import BaseAuditEvent

EventT = TypeVar("EventT", bound=BaseAuditEvent)


@dataclass(frozen=True)
class IndexSpec:
    """A domain's family of OpenSearch indices.

    Attributes:
        name: Name of the index template, and the prefix of every index in the family.
        mapping_path: Settings and mappings JSON the template applies to each new index.
        sort_keys: Sort order of every search, as (field, direction) pairs.
        ism_policy_prefix: Prefix of the family's ISM policy ids, one per retention tier
            (`{prefix}-{tier}`). ISM policy ids are cluster-wide, so it must be unique
            per domain.
    """

    name: str
    mapping_path: Path
    sort_keys: tuple[tuple[str, str], ...]
    ism_policy_prefix: str

    @property
    def read_pattern(self) -> str:
        """Return the pattern every search reads, matching each index in the family.

        The hyphen is load-bearing: `audit_events-*` never matches a bare `audit_events`.
        """
        return f"{self.name}-*"

    @property
    def flat_object_fields(self) -> frozenset[str]:
        """Return the top-level fields the mapping types as `flat_object`.

        Read from the mapping file on every access; callers read it once.
        """
        mapping = json.loads(self.mapping_path.read_text(encoding="utf-8"))
        return frozenset(
            name
            for name, field_mapping in mapping["mappings"]["properties"].items()
            if field_mapping.get("type") == "flat_object"
        )


@dataclass(frozen=True)
class FreeTextFields:
    """Where a free-text (`__text__`) term is searched: an OR of the
    `contains` leaf compiled on each of `fields`, exactly as an explicit
    `{"field": f, "op": "contains"}` filter would be. A flat_object root
    (`input`, `output`, `details`) is listed by its root name."""

    fields: tuple[str, ...] = ()


class FieldCatalog(Protocol):
    def is_flattened_path(self, field: str) -> bool: ...
    def resolve_alias(self, field: str) -> str: ...
    def field_spec(self, field: str) -> FieldSpec | None: ...
    def computed_field_names(self) -> frozenset[str]: ...
    def free_text_fields(self) -> FreeTextFields: ...
    def wildcard_subfield(self, field: str) -> str | None: ...


class DictFieldCatalog:
    """FieldCatalog backed by plain lookup tables. Every lookup is
    case-insensitive on the field name."""

    def __init__(
        self,
        *,
        known_fields: Mapping[str, FieldSpec],
        aliases: Mapping[str, str] | None = None,
        flat_roots: frozenset[str] = frozenset(),
        flattened_path_spec: FieldSpec = FieldSpec(FLATTENED_OPS),
        free_text: FreeTextFields = FreeTextFields(),
        wildcard_subfields: Mapping[str, str] | None = None,
    ):
        self._known_fields = dict(known_fields)
        self._aliases = dict(aliases or {})
        self._flat_roots = flat_roots
        self._flattened_path_spec = flattened_path_spec
        self._free_text = free_text
        self._wildcard_subfields = dict(wildcard_subfields or {})

    def is_flattened_path(self, field: str) -> bool:
        return field.lower().split(".", 1)[0] in self._flat_roots

    def resolve_alias(self, field: str) -> str:
        return self._aliases.get(field.lower(), field)

    def field_spec(self, field: str) -> FieldSpec | None:
        lower = field.lower()
        if lower in self._known_fields:
            return self._known_fields[lower]
        if self.is_flattened_path(lower):
            return self._flattened_path_spec
        return None

    def computed_field_names(self) -> frozenset[str]:
        return frozenset(name for name, spec in self._known_fields.items() if spec.computed)

    def free_text_fields(self) -> FreeTextFields:
        return self._free_text

    def wildcard_subfield(self, field: str) -> str | None:
        return self._wildcard_subfields.get(field.lower())


@dataclass(frozen=True)
class BaseScopeArgs:
    """The slice of audit events one caller may read, taken from their audit token.

    Attributes:
        org_id: Organization whose events are read.
        retention_days: How many days back the caller may read; 0 means no window.
        org_created_at: The organization's creation time in epoch seconds. Events
            older than it belong to an earlier organization that had the same id
            (a database restored from an older backup, or reset while the
            OpenSearch data was kept), so they are never read.
    """

    org_id: int
    retention_days: int
    org_created_at: float

    @classmethod
    def from_claims(cls, claims: Mapping) -> "BaseScopeArgs":
        """Build the scope from audit token claims already checked by `verify_user_jwt`."""
        return cls(
            org_id=claims["org_id"],
            retention_days=claims["retention_days"],
            org_created_at=claims[AUDIT_TOKEN_ORG_CREATED_AT_CLAIM],
        )


class MissingScopeError(RuntimeError):
    """Raised instead of silently compiling an unscoped query. BaseAuditEvent.org_id
    is a required field on every event this service stores, so a query compiled
    without an org_id filter term would return every organization's rows, and one
    compiled without the organization's creation time would return the rows of a
    deleted organization that had the same id. This is the single tenancy gate in
    the service - it must fail closed, not skip the filter, whenever either is
    missing (no base_args at all, or a base_args built with None)."""


class ScopingPolicy:
    @staticmethod
    def _get_org_scope(org_id: int) -> dict:
        return {"term": {"org_id": org_id}}

    @staticmethod
    def _get_org_lifetime_scope(org_created_at: float) -> dict:
        # ISO 8601 in UTC, as the other absolute event_time ranges are written
        # (see the sessions expansion); the field is a plain `date`, so OpenSearch
        # parses it with its default strict_date_optional_time format.
        created_at = datetime.fromtimestamp(org_created_at, UTC).isoformat()
        return {"range": {"event_time": {"gte": created_at}}}

    @staticmethod
    def _get_retention_days_scope(days: int) -> dict:
        return {"range": {"event_time": {"gte": f"now-{days}d"}}}

    def __call__(
        self,
        extra_clauses: list[dict],
        base_args: BaseScopeArgs,
        **kwargs,
    ) -> dict:
        if base_args is None or base_args.org_id is None:
            raise MissingScopeError("Refusing to compile an audit query with no org_id scope.")
        if base_args.org_created_at is None:
            raise MissingScopeError(
                "Refusing to compile an audit query with no organization creation time."
            )
        filter_clauses: list[dict] = list(extra_clauses)
        filter_clauses.append(self._get_org_scope(base_args.org_id))
        filter_clauses.append(self._get_org_lifetime_scope(base_args.org_created_at))
        if base_args.retention_days and base_args.retention_days > 0:
            filter_clauses.append(self._get_retention_days_scope(base_args.retention_days))
        for field, value in kwargs.items():
            filter_clauses.append({"term": {field: value}})
        return {"bool": {"filter": filter_clauses}}


@dataclass(frozen=True)
class ScopedQueryBuilder:
    """A domain's ScopingPolicy bound to one request's BaseScopeArgs.
    Handed to expanders and computed fields so their follow-up queries are
    scoped by the same policy as the main query, never a hardcoded default."""

    policy: ScopingPolicy
    args: BaseScopeArgs

    def build(self, clauses: list[dict]) -> dict:
        return self.policy(clauses, self.args)


class ComputedField(Protocol):
    name: str

    def combine(self, leaves: list[FilterNode]): ...
    async def resolve(
        self, repository, candidates, query_builder: ScopedQueryBuilder
    ) -> dict[str, float | None]: ...


class MatchExpander(Protocol):
    async def expand(
        self, repository, events, match_scope, query_builder: ScopedQueryBuilder
    ) -> list: ...


class NullExpander:
    """MatchExpander no-op for a domain with no match-scope expansion
    concept at all."""

    async def expand(self, repository, events, match_scope, query_builder):
        return events


@dataclass(frozen=True)
class ApiSpec:
    """Request/response shapes + OpenAPI decoration for a domain's search
    and export endpoints. A request model may omit `match_scope` entirely
    when the domain has no expansion concept."""

    search_request_model: type[BaseModel]
    search_response_model: type[BaseModel]
    export_request_model: type[BaseModel]
    search_description: str
    search_examples: dict[str, dict]


@dataclass(frozen=True)
class AuditDomain(Generic[EventT]):  # noqa: UP046 - matches Generic usage in app/repositories/base.py
    name: str
    event_model: type[EventT]
    index: IndexSpec
    fields: FieldCatalog
    scoping: ScopingPolicy
    computed: tuple[ComputedField, ...]
    expander: MatchExpander
    resource: str
    api: ApiSpec
    # Fields whose distinct values `GET /api/audit/{name}/values/{field}` lists.
    # The route is mounted only when this is non-empty.
    value_fields: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        # The AST splitter keys on `computed`, validation keys on the catalog's
        # FieldSpec(computed=True). A mismatch would send a computed leaf to the
        # OpenSearch compiler as a plain term on a nonexistent field and
        # silently return zero rows, so it must fail at import time instead.
        declared = self.fields.computed_field_names()
        implemented = frozenset(field.name for field in self.computed)
        if declared != implemented:
            raise ValueError(
                f"Audit domain {self.name!r}: fields marked computed in the catalog "
                f"{sorted(declared)} do not match its ComputedField implementations "
                f"{sorted(implemented)}"
            )
        self._validate_value_fields()

    def _validate_value_fields(self) -> None:
        # Values are listed with a terms aggregation on the field itself, which
        # only works on a keyword column: an analyzed text field fails in
        # OpenSearch, an alias or a computed field names no column, and a
        # numeric one would not return strings. A select field is the
        # catalog's mark of a keyword column, so anything else fails here.
        for field in sorted(self.value_fields):
            spec = self.fields.field_spec(field)
            is_keyword_select = (
                spec is not None
                and spec.allowed_ops >= SELECT_OPS
                and not spec.computed
                and not spec.numeric
                and self.fields.resolve_alias(field) == field
            )
            if not is_keyword_select:
                raise ValueError(
                    f"Audit domain {self.name!r}: value field {field!r} is not a "
                    "keyword select field of its catalog"
                )


DEFAULT_SCOPING = ScopingPolicy()
