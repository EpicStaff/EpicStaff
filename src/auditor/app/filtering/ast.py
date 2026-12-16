"""
Shared filter AST for the audit search endpoint.

One tree shape for everything: the visual quick/deep filter panel, the
textual query language (query_language.py), and saved presets all produce -
or consume - this exact structure. There is no field-kind class hierarchy
here; KNOWN_FIELDS is a plain lookup used only to reject unknown
field/op combinations early (400, before ever reaching OpenSearch). The
separate question of "is this field a top-level OpenSearch column or a
dotted flat_object path" belongs entirely to the OpenSearch compiler
(repositories/compiler.py) - this module never answers it.

FilterNode shape:
    {"op": "and" | "or", "children": [FilterNode, ...]}
  | {"op": "not", "child": FilterNode}
  | {"field": str, "op": str, "value": Any}   # leaf
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any, NamedTuple

if TYPE_CHECKING:
    from app.domains.base import FieldCatalog

FilterNode = dict[str, Any]

# AST leaf field produced for a free-text term (bare word or `text:` prefix).
FREE_TEXT_FIELD = "__text__"

# Bounds recursion over the tree, so deeply nested input is a 400, not a RecursionError.
# A leaf alone is depth 1.
MAX_FILTER_DEPTH = 32
# Keeps an oversized `query` from ever reaching the parser.
MAX_QUERY_LENGTH = 20_000
# A long value inside a leading-wildcard pattern is what costs OpenSearch; `equals` is a
# cheap term query, so it is not capped.
MAX_PATTERN_VALUE_LENGTH = 512
# 1000 fits the UI's multi-selects and stays under OpenSearch's default limit of 1024
# clauses in one bool query.
MAX_LIST_VALUES = 1000
MAX_FILTER_LEAVES = 1000

_PATTERN_OPS = frozenset({"contains", "not_contains", "starts_with", "ends_with"})


class FieldSpec(NamedTuple):
    allowed_ops: frozenset[str]
    # Not translatable to OpenSearch DSL at all; must match one of the
    # domain's ComputedField implementations (asserted by AuditDomain) so
    # split_computed_leaves() removes the leaf before compilation.
    computed: bool = False
    allowed_values: frozenset[str] | None = None
    # A numeric OpenSearch column: a value that isn't a number would be
    # rejected by OpenSearch itself and surface as a 500 instead of a 400.
    numeric: bool = False


class FilterError(Exception):
    """Base for every filter-AST error. app/main.py maps this to HTTP 400."""


class FilterValidationError(FilterError):
    pass


class FilterParseError(FilterError):
    pass


def _resolve_field_spec(catalog: FieldCatalog, field: str, *, path: str) -> FieldSpec:
    specs = catalog.field_spec(field)
    if specs is None:
        raise FilterValidationError(f"{path}: {field!r} is not a known filterable field")
    return specs


def validate_filter_node(catalog: FieldCatalog, node: FilterNode) -> None:
    """
    Structural + field/op whitelist + size check. Raises
    FilterValidationError on the first problem found, with a path-qualified
    message.
    """
    leaf_count = _validate_subtree(catalog, node, path="filters", depth=1)
    if leaf_count > MAX_FILTER_LEAVES:
        raise FilterValidationError(
            f"filters: {leaf_count} conditions exceed the limit of {MAX_FILTER_LEAVES}"
        )


def _validate_subtree(catalog: FieldCatalog, node: FilterNode, *, path: str, depth: int) -> int:
    """Validate `node` and everything under it; return how many leaves it holds."""
    # Checked before descending, so even a thousands-deep tree stops here.
    if depth > MAX_FILTER_DEPTH:
        raise FilterValidationError(
            f"{path}: filter is nested deeper than {MAX_FILTER_DEPTH} levels"
        )
    if not isinstance(node, dict):
        raise FilterValidationError(f"{path}: expected an object, got {type(node).__name__}")

    op = node.get("op")

    if op in ("and", "or"):
        children = node.get("children")
        if not isinstance(children, list) or not children:
            raise FilterValidationError(f"{path}: '{op}' requires a non-empty 'children' list")
        return sum(
            _validate_subtree(catalog, child, path=f"{path}.children[{i}]", depth=depth + 1)
            for i, child in enumerate(children)
        )

    if op == "not":
        child = node.get("child")
        if child is None:
            raise FilterValidationError(f"{path}: 'not' requires a 'child'")
        return _validate_subtree(catalog, child, path=f"{path}.child", depth=depth + 1)

    _validate_leaf(catalog, node, path=path)
    return 1


def _validate_leaf(catalog: FieldCatalog, node: FilterNode, *, path: str) -> None:
    field = node.get("field")
    leaf_op = node.get("op")
    if not isinstance(field, str) or not field:
        raise FilterValidationError(f"{path}: leaf node missing a 'field' string")
    if not isinstance(leaf_op, str) or not leaf_op:
        raise FilterValidationError(f"{path}: leaf node missing an 'op' string")

    spec = _resolve_field_spec(catalog, field, path=path)
    if leaf_op not in spec.allowed_ops:
        raise FilterValidationError(
            f"{path}: op {leaf_op!r} is not valid for field {field!r} "
            f"(allowed: {sorted(spec.allowed_ops)})"
        )
    raw_value = node.get("value")
    if leaf_op in ("in", "not_in"):
        if not isinstance(raw_value, list):
            raise FilterValidationError(f"{path}: op {leaf_op!r} requires a list 'value'")
        if len(raw_value) > MAX_LIST_VALUES:
            raise FilterValidationError(
                f"{path}: op {leaf_op!r} takes at most {MAX_LIST_VALUES} values, "
                f"got {len(raw_value)}"
            )
    if (
        leaf_op in _PATTERN_OPS
        and isinstance(raw_value, str)
        and len(raw_value) > MAX_PATTERN_VALUE_LENGTH
    ):
        raise FilterValidationError(
            f"{path}: op {leaf_op!r} takes a value of at most "
            f"{MAX_PATTERN_VALUE_LENGTH} characters, got {len(raw_value)}"
        )
    if spec.allowed_values is not None:
        candidates = raw_value if isinstance(raw_value, list) else [raw_value]
        invalid = [v for v in candidates if v not in spec.allowed_values]
        if invalid:
            raise FilterValidationError(
                f"{path}: value(s) {invalid!r} not allowed for field {field!r} "
                f"(allowed: {sorted(spec.allowed_values)})"
            )
    if spec.numeric:
        candidates = raw_value if isinstance(raw_value, list) else [raw_value]
        invalid = [v for v in candidates if not _is_number(v)]
        if invalid:
            raise FilterValidationError(
                f"{path}: value(s) {invalid!r} for field {field!r} must be numbers"
            )


def _is_number(value: Any) -> bool:
    # bool is an int subclass, and float("1e400") is inf - neither is a usable id.
    if isinstance(value, bool):
        return False
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def iter_leaves(node: FilterNode) -> Iterator[FilterNode]:
    """Flatten every leaf out of an AST, depth-first. Reused by the
    OpenSearch compiler (to check field usage) and split_computed_leaves."""
    op = node.get("op")
    if op in ("and", "or"):
        for child in node.get("children", []):
            yield from iter_leaves(child)
    elif op == "not":
        yield from iter_leaves(node.get("child", {}))
    else:
        yield node
