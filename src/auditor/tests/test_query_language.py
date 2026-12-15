import pytest

from app.domains.sessions.computed import SESSIONS_COMPUTED
from app.domains.sessions.fields import SESSIONS_FIELDS
from app.filtering.ast import FilterParseError, FilterValidationError, validate_filter_node
from app.filtering.computed import split_computed_leaves
from app.filtering.query_language import ast_to_query_text, parse_query
from app.domains.base import DEFAULT_SCOPING, BaseScopeArgs
from app.repositories.compiler import QueryCompiler
from tests._auth import DEFAULT_CLAIMS

QUERIES = {
    'status in ["error", "warning"] or tool in ["Web_Search_Tool", "Notification_Tool"]': {
        "op": "or",
        "children": [
            {"field": "status", "op": "in", "value": ["error", "warning"]},
            {"field": "tool", "op": "in", "value": ["Web_Search_Tool", "Notification_Tool"]},
        ],
    },
    'name == "Session Start"': {"field": "name", "op": "equals", "value": "Session Start"},
    "Error is not empty and not ID == 66": {
        "op": "and",
        "children": [
            {"field": "Error", "op": "is_not_empty"},
            {"op": "not", "child": {"field": "ID", "op": "equals", "value": 66}},
        ],
    },
    "input : order1234 and output !: Greetings": {
        "op": "and",
        "children": [
            {"field": "input", "op": "contains", "value": "order1234"},
            {"field": "output", "op": "not_contains", "value": "Greetings"},
        ],
    },
    'flow_name : "Onboarding"': {"field": "flow_name", "op": "contains", "value": "Onboarding"},
    "duration >= 5 and duration <= 9": {
        "op": "and",
        "children": [
            {"field": "duration", "op": "gte", "value": 5},
            {"field": "duration", "op": "lte", "value": 9},
        ],
    },
    "duration > 5 and duration < 9 and status != failed": {
        "op": "and",
        "children": [
            {"field": "duration", "op": "gt", "value": 5},
            {"field": "duration", "op": "lt", "value": 9},
            {"field": "status", "op": "not_equal", "value": "failed"},
        ],
    },
    "serper": {"field": "__text__", "op": "contains", "value": "serper"},
    "text: serper": {"field": "__text__", "op": "contains", "value": "serper"},
    'name starts with "Session"': {"field": "name", "op": "starts_with", "value": "Session"},
    "name STARTS WITH Session": {"field": "name", "op": "starts_with", "value": "Session"},
    "name ends with Finish": {"field": "name", "op": "ends_with", "value": "Finish"},
    "details.retry_count exists": {"field": "details.retry_count", "op": "key_exists"},
    "details.retry_count NOT EXISTS": {"field": "details.retry_count", "op": "key_not_exists"},
    'status not in ("completed", "failed")': {
        "field": "status",
        "op": "not_in",
        "value": ["completed", "failed"],
    },
    "not details.retry_count exists and name ends with 3": {
        "op": "and",
        "children": [
            {"op": "not", "child": {"field": "details.retry_count", "op": "key_exists"}},
            {"field": "name", "op": "ends_with", "value": 3},
        ],
    },
    # Keywords of the new operators stay ordinary free-text words on their own.
    "starts": {"field": "__text__", "op": "contains", "value": "starts"},
    "exists": {"field": "__text__", "op": "contains", "value": "exists"},
    'text: "starts with"': {"field": "__text__", "op": "contains", "value": "starts with"},
}


@pytest.mark.parametrize(("query", "expected_ast"), QUERIES.items(), ids=list(QUERIES))
def test_query_parses_to_the_filter_tree(query, expected_ast):
    assert parse_query(query) == expected_ast


@pytest.mark.parametrize("query", QUERIES, ids=list(QUERIES))
def test_filter_tree_prints_back_to_an_equivalent_query(query):
    ast = parse_query(query)

    assert parse_query(ast_to_query_text(ast)) == ast


@pytest.mark.parametrize(
    ("node", "expected_text"),
    [
        ({"field": "name", "op": "starts_with", "value": "Session"}, 'name starts with "Session"'),
        ({"field": "name", "op": "ends_with", "value": "Finish"}, 'name ends with "Finish"'),
        ({"field": "details.retry_count", "op": "key_exists"}, "details.retry_count exists"),
        ({"field": "details.retry_count", "op": "key_not_exists"}, "details.retry_count not exists"),
        (
            {"field": "details.retry_count", "op": "key_not_equals", "value": 3},
            "details.retry_count != 3",
        ),
    ],
)
def test_builder_only_ops_print_as_query_text(node, expected_text):
    assert ast_to_query_text(node) == expected_text


def _compiled_leaf(node) -> dict:
    compiler = QueryCompiler(SESSIONS_FIELDS, DEFAULT_SCOPING)
    return compiler.compile(node, scope=BaseScopeArgs.from_claims(DEFAULT_CLAIMS))["bool"]["filter"][0]


@pytest.mark.parametrize(
    ("node", "expected_clause"),
    [
        (
            {"field": "details.retry_count", "op": "key_not_equals", "value": 3},
            {"bool": {"must_not": [{"term": {"details.retry_count": 3}}]}},
        ),
        (
            {"field": "input", "op": "key_not_equals", "value": "x"},
            {"bool": {"must_not": [{"term": {"input": "x"}}]}},
        ),
    ],
    ids=["details-path", "input-root"],
)
def test_key_not_equals_printed_as_query_text_is_accepted_and_matches_the_same(
    node, expected_clause
):
    parsed = parse_query(ast_to_query_text(node))

    validate_filter_node(SESSIONS_FIELDS, parsed)
    assert parsed["op"] == "not_equal"
    assert _compiled_leaf(parsed) == _compiled_leaf(node) == expected_clause


def test_not_after_field_requires_in_or_exists():
    with pytest.raises(FilterParseError, match="Expected 'in' or 'exists' after 'not'"):
        parse_query("status not completed")


def test_bare_word_followed_by_partial_keyword_phrase_is_not_a_comparison():
    # `starts` without `with` must not be taken as an operator - the bare word
    # falls back to free text, so the leftover words are trailing input.
    with pytest.raises(FilterParseError, match="Unexpected trailing input 'starts'"):
        parse_query("name starts Session")


def test_in_accepts_both_paren_and_bracket_spelling():
    assert parse_query('status in ("error", "warning")') == parse_query(
        'status in ["error", "warning"]'
    )


@pytest.mark.parametrize(
    "node",
    [
        {"field": "details.tool", "op": "equals", "value": "Web Search Tool"},
        {"field": "flow_name", "op": "contains", "value": "Onboarding"},
        {"field": "flow_name", "op": "not_contains", "value": "Onboarding"},
        {"field": "status", "op": "equals", "value": "completed"},
        {"field": "status", "op": "not_equal", "value": "failed"},
        {"field": "status", "op": "in", "value": ["completed", "failed"]},
        {"field": "session_id", "op": "gt", "value": 10},
        {"field": "session_id", "op": "equals", "value": "66"},
        {"field": "session_id", "op": "in", "value": [1, 2.5]},
        {"field": "id", "op": "equals", "value": "node-1"},
    ],
)
def test_valid_filter_is_accepted(node):
    validate_filter_node(SESSIONS_FIELDS, node)


@pytest.mark.parametrize(
    "node",
    [
        {"field": "org_id", "op": "equals", "value": 1},
        {"field": "message_thought", "op": "contains", "value": "x"},
        {"field": "duration", "op": "contains", "value": 5},
        # status is Literal["completed", "failed"]; anything else would later fail
        # deserialization on the read path instead of being a 400 here.
        {"field": "status", "op": "equals", "value": "error"},
        {"field": "status", "op": "in", "value": ["completed", "warning"]},
        # A non-numeric id reached OpenSearch and came back as a 500, not a 400.
        {"field": "session_id", "op": "gt", "value": "abc"},
        {"field": "session_id", "op": "in", "value": [1, "x"]},
        {"field": "session_id", "op": "in", "value": [None]},
        {"field": "session_id", "op": "equals", "value": True},
    ],
    ids=[
        "org-id",
        "removed-field",
        "op-not-allowed-for-field",
        "unknown-status",
        "unknown-status-in-list",
        "non-numeric-session-id",
        "non-numeric-session-id-in-list",
        "null-session-id-in-list",
        "boolean-session-id",
    ],
)
def test_invalid_filter_is_rejected(node):
    with pytest.raises(FilterValidationError):
        validate_filter_node(SESSIONS_FIELDS, node)


@pytest.mark.parametrize(
    "node",
    [
        {
            "op": "or",
            "children": [
                {"field": "status", "op": "equals", "value": "failed"},
                {"field": "duration", "op": "gt", "value": 5},
            ],
        },
        {"op": "not", "child": {"field": "duration", "op": "gt", "value": 5}},
    ],
    ids=["under-or", "under-not"],
)
def test_computed_field_is_only_allowed_in_a_plain_conjunction(node):
    with pytest.raises(FilterValidationError):
        split_computed_leaves(node, computed=SESSIONS_COMPUTED)


def test_computed_field_conditions_are_combined_and_split_from_the_rest():
    remainder, conditions = split_computed_leaves(
        {
            "op": "and",
            "children": [
                {"field": "status", "op": "equals", "value": "failed"},
                {"field": "duration", "op": "gt", "value": 10},
                {"field": "duration", "op": "lt", "value": 100},
            ],
        },
        computed=SESSIONS_COMPUTED,
    )

    assert remainder == {"field": "status", "op": "equals", "value": "failed"}
    duration = conditions["duration"]
    assert [duration.matches(value) for value in (5, 10, 50, 100, 200)] == [
        False, False, True, False, False,
    ]


def _negated(times: int) -> dict:
    """A leaf under `times` nested `not`s - an AST `times + 1` levels deep."""
    node = {"field": "status", "op": "equals", "value": "failed"}
    for _ in range(times):
        node = {"op": "not", "child": node}
    return node


def _conjunction_of(leaf_count: int) -> dict:
    return {
        "op": "and",
        "children": [{"field": "status", "op": "equals", "value": "failed"}] * leaf_count,
    }


_FREE_TEXT_A = {"field": "__text__", "op": "contains", "value": "a"}


def _negated_free_text(times: int) -> dict:
    node = _FREE_TEXT_A
    for _ in range(times):
        node = {"op": "not", "child": node}
    return node


@pytest.mark.parametrize(
    ("query", "expected_ast"),
    [
        ("not " * 31 + "a", _negated_free_text(31)),
        # Redundant parentheses add no depth to the tree.
        ("(" * 10 + "a" + ")" * 10, _FREE_TEXT_A),
    ],
    ids=["32-levels-of-not", "10-levels-of-parentheses"],
)
def test_query_nested_up_to_the_depth_limit_parses(query, expected_ast):
    assert parse_query(query) == expected_ast


@pytest.mark.parametrize(
    "query",
    [
        "not " * 32 + "a",
        "not " * 1000 + "a",
        "(" * 33 + "a" + ")" * 33,
        "(" * 300 + "a" + ")" * 300,
    ],
    ids=["33-levels-of-not", "1000-levels-of-not", "33-parentheses", "300-parentheses"],
)
def test_query_nested_past_the_depth_limit_is_a_parse_error(query):
    """Deep nesting is the caller's mistake (400), never a RecursionError (500)."""
    with pytest.raises(FilterParseError):
        parse_query(query)


@pytest.mark.parametrize(
    "node",
    [
        _negated(31),
        _conjunction_of(1000),
        {"field": "flow_name", "op": "contains", "value": "x" * 512},
        {"field": "__text__", "op": "contains", "value": "x" * 512},
        # The pattern-length cap is for wildcard patterns; an exact match is not one.
        {"field": "flow_name", "op": "equals", "value": "x" * 5000},
        {"field": "agent", "op": "in", "value": [f"agent-{i}" for i in range(1000)]},
    ],
    ids=[
        "32-levels-deep",
        "1000-leaves",
        "512-character-pattern",
        "512-character-free-text",
        "long-exact-match",
        "1000-values-in-list",
    ],
)
def test_filter_at_its_size_limits_is_accepted(node):
    validate_filter_node(SESSIONS_FIELDS, node)


@pytest.mark.parametrize(
    "node",
    [
        _negated(32),
        _conjunction_of(1001),
        {"field": "flow_name", "op": "contains", "value": "x" * 513},
        {"field": "flow_name", "op": "not_contains", "value": "x" * 513},
        {"field": "name", "op": "starts_with", "value": "x" * 513},
        {"field": "error", "op": "ends_with", "value": "x" * 513},
        {"field": "input.prompt", "op": "contains", "value": "x" * 513},
        {"field": "__text__", "op": "contains", "value": "x" * 513},
        {"field": "agent", "op": "in", "value": [f"agent-{i}" for i in range(1001)]},
        {"field": "agent", "op": "not_in", "value": [f"agent-{i}" for i in range(1001)]},
    ],
    ids=[
        "33-levels-deep",
        "1001-leaves",
        "long-contains",
        "long-not-contains",
        "long-starts-with",
        "long-ends-with",
        "long-pattern-on-flat-object-path",
        "long-free-text",
        "1001-values-in-list",
        "1001-values-in-not-in-list",
    ],
)
def test_filter_past_its_size_limits_is_rejected(node):
    with pytest.raises(FilterValidationError):
        validate_filter_node(SESSIONS_FIELDS, node)


def test_filter_nested_thousands_deep_is_a_validation_error():
    """Never a RecursionError (500)."""
    with pytest.raises(FilterValidationError):
        validate_filter_node(SESSIONS_FIELDS, _negated(5000))
