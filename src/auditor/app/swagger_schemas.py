"""
Generic, domain-free OpenAPI/Swagger documentation content for the
auditor service - tag descriptions and the AST/query-language grammar
docs that apply to every domain, not scattered across
`main.py`/`app/controllers/*.py`. Route and model files import from this
module and stay focused on behavior.

Sessions-specific swagger content (the field-list description, search
request examples, match_scope/search-endpoint descriptions - anything
that names sessions' own fields/aliases) lives in
`app/domains/sessions/docs.py` instead. A future second domain gets its
own `app/domains/<name>/docs.py` sibling rather than a growing pile of
domain-specific constants here.
"""

from app.filtering.ast import (
    MAX_FILTER_DEPTH,
    MAX_FILTER_LEAVES,
    MAX_LIST_VALUES,
    MAX_PATTERN_VALUE_LENGTH,
    MAX_QUERY_LENGTH,
)

# --- app/main.py ------------------------------------------------------
#
# Tag order here is the order the groups appear in /docs. Each description
# states which of the two authentication schemes the group uses, because
# that is the least obvious thing about this API: producers authenticate
# with a static shared key, end users with a short-lived token minted
# elsewhere.
OPENAPI_TAGS = [
    {
        "name": "Browse",
        "description": (
            "Read the audit trail. **Auth: `HTTPBearer`** - the short-lived (5 min) "
            "JWT from django_app's `POST /api/audit/token/`, which requires `read` "
            "in the claim named after the domain's resource (e.g. "
            '`"AUDIT": ["read"]`). Results are always scoped to '
            "the token's `org_id`, never older than its `org_created_at` (the "
            "organization's creation time) and clipped to its `retention_days` "
            "window; none of them can be widened by any request parameter."
        ),
    },
    {
        "name": "Export",
        "description": (
            "Export the audit trail as CSV or JSON. **Auth: `HTTPBearer`** with the "
            "`export` action - gated independently of `read`, so a token may browse "
            "without being able to export.\n\n"
            "Asynchronous: `POST` returns a `job_id`, then poll `GET .../{job_id}`, "
            'which answers `{"status": "pending"}` as JSON until the job '
            "finishes and then serves the file body itself (`500` if it failed)."
        ),
    },
    {
        "name": "Ingest",
        "description": (
            "Write endpoint for producer services (crew, django_app), not for end "
            "users. **Auth: `APIKeyHeader`** - the static `X-API-Key` shared secret, "
            "not a user token.\n\n"
            "Idempotent: each event carries its own `id`, which becomes the "
            "OpenSearch document `_id`, so re-sending a batch overwrites in place "
            "instead of duplicating. This is what makes the client's retry path safe."
        ),
    },
    {
        "name": "Health",
        "description": "Liveness probe. Unauthenticated.",
    },
]

# --- app/controllers/query_routes.py -----------------------------------

QUERY_FIELD_DESCRIPTION = """
Textual alternative to `filters` - parses to the identical AST. Grammar:
`field OP value`, combined with `and`/`or`/`not`, parenthesized for grouping.

Operators, and the canonical AST op each parses to: `=`/`==` -> `equals`,
`!=` -> `not_equal`, `:` -> `contains`, `!:` -> `not_contains`, `>` -> `gt`,
`<` -> `lt`, `>=` -> `gte`, `<=` -> `lte`, `in (a, b, c)`/`in [a, b, c]` ->
`in`, `not in (...)` -> `not_in`, `is empty` -> `is_empty`, `is not empty` ->
`is_not_empty`, `starts with` -> `starts_with`, `ends with` -> `ends_with`,
`exists` -> `key_exists`, `not exists` -> `key_not_exists`. Keywords are
case-insensitive. Free text: a bare word, or `text: <term>`, searches everywhere
(-> `{"field": "__text__", "op": "contains", ...}`).

`key_not_equals` has no separate form - write `!=`; it parses to `not_equal`,
which matches identically.

**Filters-only ops** (no query-language form - use `filters` (AST) instead):
`key_equals_value`, `null`, `not_null`. These only apply to flattened
`input`/`output`/`details` paths; there `=` matches like `key_equals_value`, and
`exists`/`not exists` like `not_null`/`null`.

A literal `"` inside a quoted value must be escaped as `\\"` (and, once
more, for the JSON string this whole query travels in as - e.g. to match
`details.expression` against the literal string `variables.yesno2 ==
"Yes"`, the query text is `details.expression == "variables.yesno2 ==
\\"Yes\\""`, sent as JSON `"details.expression == \\"variables.yesno2 == \\\\\\"Yes\\\\\\"\\""`).

Examples (grammar coverage - not every field/op combo is meaningful together,
see the per-op pairs in this request's own `openapi_examples`):
    status in ["error", "warning"] or tool in ["Web_Search_Tool", "Notification_Tool"]
    name == "Session Start"
    Error is not empty and not ID == 66
    input : order1234 and output : Greetings
    status != "completed" and duration >= 60
    text: "timeout"
""" + (
    "\n`*` and `?` in a value match literally - they are not wildcards.\n\n"
    f"Limits (past them the request answers `400`, or `422` for the query length): "
    f"the query is at most {MAX_QUERY_LENGTH} characters; `(` and `not` nest at most "
    f"{MAX_FILTER_DEPTH - 1} levels; a `:`, `!:`, `starts with` or `ends with` value, "
    f"free text included, is at most {MAX_PATTERN_VALUE_LENGTH} characters; an `in` / "
    f"`not in` list holds at most {MAX_LIST_VALUES} values; a query holds at most "
    f"{MAX_FILTER_LEAVES} conditions.\n"
)

CURSOR_FIELD_DESCRIPTION = "Opaque pagination cursor from a previous response's `next_cursor`."
SIZE_FIELD_DESCRIPTION = "Max rows per page (1-1000)."
TIME_ZONE_FIELD_DESCRIPTION = (
    "IANA time zone name (e.g. `Europe/Kyiv`) the file's dates are written in, as "
    "ISO 8601 with that zone's offset (`2026-03-29T05:30:00+03:00`). `Europe/Kiev` is "
    "accepted as `Europe/Kyiv`; an unknown name answers `422`. Omitted or `null` writes "
    "dates as they are stored."
)

VALUES_DESCRIPTION = """
Distinct values of `{{field}}` recorded for the token's `org_id` since its
`org_created_at` and within its `retention_days` window, sorted ascending,
empty values left out. Meant for
filter option lists, so it is always exactly what the data holds.

Listable fields: {fields}. Any other field answers `404`. At most {limit}
values are returned (the first {limit} in sorted order).
"""
