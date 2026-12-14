from collections.abc import Callable
from typing import Any

from app.domains.base import BaseScopeArgs, FieldCatalog, ScopingPolicy
from app.filtering.ast import FREE_TEXT_FIELD, FilterError, FilterNode


def _escape_wildcard(value: Any) -> str:
    """Make `*`, `?` and `\\` in a user value match literally inside a wildcard pattern.

    The backslash is escaped first, so the escapes added for `*` and `?` stay single.
    """
    return str(value).replace("\\", "\\\\").replace("*", "\\*").replace("?", "\\?")


_ANY_ONE_CHARACTER = str.maketrans({"\\": "?", "*": "?"})


def _match_any_one_character(value: Any) -> str:
    """Turn `*`, `?` and `\\` in a user value into `?` for a field of the `wildcard` type.

    That field type ignores backslash escapes: an escaped `*` or `?` matches nothing
    when the pattern has no other wildcard, and an escaped `\\` never matches. A `?`
    still finds the character, at the cost of also matching any other one there.
    """
    return str(value).translate(_ANY_ONE_CHARACTER)


# The builders take the user value already made safe: the `*` they add are real wildcards.
_WILDCARD_PATTERN_BUILDERS = {
    "contains": lambda literal: f"*{literal}*",
    "not_contains": lambda literal: f"*{literal}*",
    "starts_with": lambda literal: f"{literal}*",
    "ends_with": lambda literal: f"*{literal}",
    "equals": lambda literal: literal,
    "not_equal": lambda literal: literal,
}

_NEGATED_OPS = frozenset({"not_contains", "not_equal", "key_not_equals", "not_in"})

_PAINLESS_COMPARATORS = {"gt": ">", "lt": "<", "gte": ">=", "lte": "<="}


class FilterCompileError(FilterError):
    pass


def _normalize_flattened_path(field: str) -> str:
    """Only the root segment (input/output/details) is case-normalized -
    everything after the first '.' is a real, case-sensitive JSON key and
    must be preserved verbatim."""
    if "." in field:
        root, rest = field.split(".", 1)
        return f"{root.lower()}.{rest}"
    return field.lower()


def _wildcard_clause(
    field: str, op: str, value: Any, *, make_literal: Callable[[Any], str] = _escape_wildcard
) -> dict:
    pattern = _WILDCARD_PATTERN_BUILDERS[op](make_literal(value))
    clause = {"wildcard": {field: {"value": pattern, "case_insensitive": True}}}
    if op in _NEGATED_OPS:
        return {"bool": {"must_not": [clause]}}
    return clause


def _compile_numeric_runtime_filter(path: str, op: str, value: Any) -> dict:
    """flat_object `exists` on the full dotted path only resolves correctly
    one level below root, so it's dropped in favor of the script's own
    `fv == null` check; a root-only `exists` is kept as a safe pre-filter.
    """
    comparator = _PAINLESS_COMPARATORS[op]
    try:
        threshold = float(value)
    except (TypeError, ValueError) as exc:
        raise FilterCompileError(f"op {op!r} on {path!r} requires a numeric value") from exc
    root = path.split(".", 1)[0]
    source = (
        "def fv = doc[params.path]; "
        "if (fv == null) { return false; } "
        "String prefix = params.root + '.' + params.path + '='; "
        "for (entry in fv) { "
        "if (entry.startsWith(prefix)) { "
        "String valueStr = entry.substring(prefix.length()); "
        "double d; "
        "try { d = Double.parseDouble(valueStr); } "
        "catch (Exception e) { return false; } "
        f"return d {comparator} params.value; "
        "} "
        "} "
        "return false;"
    )
    return {
        "bool": {
            "filter": [
                {"exists": {"field": root}},
                {
                    "script": {
                        "script": {
                            "lang": "painless",
                            "source": source,
                            "params": {
                                "path": path,
                                "root": root,
                                "value": threshold,
                            },
                        }
                    }
                },
            ]
        }
    }


def _compile_structured_leaf(
    field: str, op: str, value: Any, *, wildcard_subfield: str | None
) -> dict:
    field = field.lower()
    if wildcard_subfield is not None and op in _WILDCARD_PATTERN_BUILDERS:
        return _wildcard_clause(wildcard_subfield, op, value, make_literal=_match_any_one_character)
    if op == "equals":
        return {"term": {field: value}}
    if op == "not_equal":
        return {"bool": {"must_not": [{"term": {field: value}}]}}
    if op == "in":
        return {"terms": {field: value}}
    if op == "not_in":
        return {"bool": {"must_not": [{"terms": {field: value}}]}}
    if op in _PAINLESS_COMPARATORS:
        return {"range": {field: {op: value}}}
    if op == "is_empty":
        return {"bool": {"must_not": [{"exists": {"field": field}}]}}
    if op == "is_not_empty":
        return {"exists": {"field": field}}
    if op in _WILDCARD_PATTERN_BUILDERS:
        return _wildcard_clause(field, op, value)
    raise FilterCompileError(f"Unsupported op {op!r} for structured field {field!r}")


def _compile_key_existence_filter(path: str, *, negate: bool) -> dict:
    """A flat_object subfield is invisible to both ways of asking directly:
    native `exists` resolves only one level below the root, and `doc[path]`
    in Painless hands back the root's entire value list, so every subpath
    answers identically ("is `details` non-empty?" rather than "is this key
    present?"). Measured against the dev index: the script answered 774 for
    `details.token_usage.total_tokens`, for `details.message_type` and for a
    path that exists nowhere. A wildcard on the subfield does resolve it -
    same three paths give 22 / 774 / 0.
    """
    clause = {"wildcard": {path: {"value": "*"}}}
    if negate:
        return {"bool": {"must_not": [clause]}}
    return clause


def _is_pure_filter_conjunction(compiled: dict) -> bool:
    """True when `compiled` is exactly `{"bool": {"filter": [...]}}` with no
    sibling `must`/`should`/`must_not` key - i.e. splicing its inner list
    into a surrounding `bool.filter` array is a pure flattening (same set of
    ANDed clauses), never a semantic change."""
    return (
        isinstance(compiled, dict)
        and set(compiled.keys()) == {"bool"}
        and set(compiled["bool"].keys()) == {"filter"}
    )


class QueryCompiler:
    def __init__(self, catalog: FieldCatalog, scoping: ScopingPolicy):
        self._catalog = catalog
        self._scoping = scoping

    def compile(self, filter_node, *, scope: BaseScopeArgs, **kwargs):
        """
        The only entry point for client-supplied filters. The compiled filter is
        always wrapped in the ScopingPolicy for `scope`.
        """
        clauses = []
        if filter_node is not None:
            compiled = self._compile_node(filter_node)
            if _is_pure_filter_conjunction(compiled):
                clauses.extend(compiled["bool"]["filter"])
            else:
                clauses.append(compiled)
        return self._scoping(clauses, scope, **kwargs)

    def _compile_node(self, node: FilterNode) -> dict:
        op = node.get("op")
        if op == "and":
            return {"bool": {"filter": self._compile_and_children(node["children"])}}
        if op == "or":
            return {
                "bool": {
                    "should": [self._compile_node(c) for c in node["children"]],
                    "minimum_should_match": 1,
                }
            }
        if op == "not":
            return {"bool": {"must_not": [self._compile_node(node["child"])]}}
        return self._compile_leaf(node["field"], node["op"], node.get("value"))

    def _compile_and_children(self, children: list[FilterNode]) -> list[dict]:
        """Compile every child of an `and` node and flatten out any nested pure
        `bool.filter` conjunction into this level's filter list instead of
        nesting bool-in-bool.

        This is a query-shape optimization only, not a behavior change: an AND
        of ANDs matches exactly the same documents either way. The point is to
        put every leaf clause - including cheap, highly-selective ones like
        org_id/retention scoping or a plain `term`/`terms` filter - as a direct
        sibling of expensive `must_not`/`should` negation clauses in one flat
        array, so OpenSearch's conjunction cost-based clause ordering (used in
        scoring-free `filter` context) can weigh all of them together rather
        than treating a nested `and` subtree as one opaque clause it can't look
        inside of."""
        flat: list[dict] = []
        for child in children:
            compiled = self._compile_node(child)
            if _is_pure_filter_conjunction(compiled):
                flat.extend(compiled["bool"]["filter"])
            else:
                flat.append(compiled)
        return flat

    def _compile_leaf(self, field: str, op: str, value: Any) -> dict:
        if field == FREE_TEXT_FIELD:
            return self._compile_free_text(value)
        resolved = self._catalog.resolve_alias(field)
        if self._catalog.is_flattened_path(resolved):
            return self._compile_flattened_leaf(field, op, value)
        return _compile_structured_leaf(
            field, op, value, wildcard_subfield=self._catalog.wildcard_subfield(field)
        )

    def _compile_free_text(self, term: str) -> dict:
        should = [
            self._compile_leaf(field, "contains", term)
            for field in self._catalog.free_text_fields().fields
        ]
        if not should:
            raise FilterCompileError("Free-text search is not supported for this audit domain")
        return {"bool": {"should": should, "minimum_should_match": 1}}

    def _compile_flattened_leaf(self, field: str, op: str, value: Any) -> dict:
        path = _normalize_flattened_path(self._catalog.resolve_alias(field))

        if op in ("key_exists", "not_null"):
            return _compile_key_existence_filter(path, negate=False)
        if op in ("key_not_exists", "null"):
            return _compile_key_existence_filter(path, negate=True)
        if op in ("equals", "key_equals_value"):
            return {"term": {path: value}}
        if op in ("not_equal", "key_not_equals"):
            return {"bool": {"must_not": [{"term": {path: value}}]}}
        if op == "in":
            return {"terms": {path: value}}
        if op == "not_in":
            return {"bool": {"must_not": [{"terms": {path: value}}]}}
        if op in ("contains", "not_contains", "starts_with", "ends_with"):
            return _wildcard_clause(path, op, value)
        if op in _PAINLESS_COMPARATORS:
            return _compile_numeric_runtime_filter(path, op, value)
        raise FilterCompileError(f"Unsupported op {op!r} for flattened field {field!r}")
