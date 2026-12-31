🔎 Filtering & Query Language Reference

`POST /api/audit/sessions/search` (and `POST /api/audit/sessions/export`) take a
request body with at most one
of `filters` (a `FilterNode` AST) or `query` (this text language) — never
both. Both compile to the identical AST (`src/auditor/app/filtering/ast.py`),
so anything expressible in one is expressible in the other, **except** the
ops flagged "filters only" below, which have no query-language symbol.

See the request body's own `openapi_examples` in `/docs` (Swagger UI, served only with
`AUDITOR_DEBUG=true`) for
runnable examples — one pair (query + filters) per op below, plus nesting
and `match_scope` examples. This doc is the reference; that's the
copy-paste starting point.

## Fields

| Field | Allowed ops |
|---|---|
| `kind` | `in`, `not_in`, `equals`, `not_equal` |
| `id` | those + `gt`, `lt`, `gte`, `lte` |
| `session_id` (numeric) | those + `gt`, `lt`, `gte`, `lte` |
| `session_message_id` | `in`, `not_in`, `equals`, `not_equal` |
| `name` | `equals`, `not_equal`, `contains`, `not_contains`, `starts_with`, `ends_with`, `is_empty`, `is_not_empty` |
| `flow_name` | same set as `name`, + `in`, `not_in` |
| `node_type` | `in`, `not_in`, `equals`, `not_equal` |
| `status` | `in`, `not_in`, `equals`, `not_equal`; the only values are `completed` and `failed`, any other answers `400` |
| `event_time` | `equals`, `gt`, `lt`, `gte`, `lte` |
| `error` | same set as `name` (see `src/auditor/app/domains/sessions/mappings/README.md` for why `contains` must target `error.raw`, never analyzed `error`) |
| `run_type` | `in`, `not_in`, `equals`, `not_equal` |
| `duration` (computed - see below) | `gt`, `lt`, `gte`, `lte`, `equals`, `is_empty`, `is_not_empty` |
| `agent` (deep filter alias -> `details.agent_id`) | `in`, `not_in`, `equals`, `not_equal` |
| `tool` (-> `details.data.name`) | `in`, `not_in`, `equals`, `not_equal` |
| `task` (-> `details.data.task.name`) | same set as `name`, except `is_empty` and `is_not_empty`, which answer `400` |
| `prompt` (-> `details.prompt_text`) | same set as `name`, except `is_empty` and `is_not_empty`, which answer `400` |
| `message_text` (-> `details.data.message`) | same set as `name`, except `is_empty` and `is_not_empty`, which answer `400` |
| `input` / `output` / `details`, bare or dotted (e.g. `details.retry_count`) | `equals`, `not_equal`, `contains`, `not_contains`, `starts_with`, `ends_with`, `key_exists`, `key_not_exists`, `key_equals_value`, `key_not_equals`, `lt`, `gt`, `lte`, `gte`, `null`, `not_null` |
| *(bare word / `text:` prefix)* | free text - always `contains` against the `__text__` sentinel field |

Field names are matched case-insensitively. `duration` is computed from
paired Start/Finish-or-Error event timestamps — it is never sent to
OpenSearch directly, and it may only be combined with other conditions via
top-level `and` (never `or`/`not` — see `src/auditor/app/filtering/computed.py`).

### `user_actions` fields

The `user_actions` domain (`/api/audit/user_actions/...`, catalog in
`src/auditor/app/domains/user_actions/fields.py`) has its own field set. It has no
`match_scope` and no computed `duration`; the operators and query language are the same.
`action` has no fixed vocabulary: it holds a `UserAction` value
(`src/shared/models/audit/user_action_audit.py`), or a custom DRF action name such as
`copy` for a fallback record. A delete is one of two: `moved_to_recycle_bin` (the user
can restore it) and `deleted` (gone for good: at once, or purged from the recycle bin). A
purge is told apart by the earlier `moved_to_recycle_bin` record of the same target.
A storage write that purges bin entries to fit the quota records each one as `deleted` by
the user who made the write.
`number` is the short record number from one deployment-wide sequence: increasing, with
gaps. Records stored before it existed have none: `equals`, `in` and the range ops never
match them, `not_equal` and `not_in` always do.

| Field | Allowed ops |
|---|---|
| `action`, `target_type`, `parent_type` (select) | `in`, `not_in`, `equals`, `not_equal` |
| `number`, `actor_user_id` (numeric) | `in`, `not_in`, `equals`, `not_equal`, `gt`, `lt`, `gte`, `lte` |
| `target_id`, `parent_id`, `actor_api_key_name`, `route` | `in`, `not_in`, `equals`, `not_equal` |
| `id` | `in`, `not_in`, `equals`, `not_equal`, `gt`, `lt`, `gte`, `lte` |
| `event_time` | `equals`, `gt`, `lt`, `gte`, `lte` (see "Working with dates") |
| `actor_email`, `target_name`, `parent_name`, `previous_name` | same set as `name` above; pattern ops run against the `.raw` wildcard sub-field |
| *(bare word / `text:` prefix)* | free text - `contains` across the four text fields above |

## Operators — query symbol → canonical AST `op`

| Query symbol | AST `op` | Notes |
|---|---|---|
| `=` or `==` | `equals` | |
| `!=` | `not_equal` | |
| `:` | `contains` | case-insensitive substring |
| `!:` | `not_contains` | |
| `>` | `gt` | |
| `<` | `lt` | |
| `>=` | `gte` | |
| `<=` | `lte` | |
| `in (a, b, c)` or `in [a, b, c]` | `in` | `(`/`)` and `[`/`]` are interchangeable |
| `not in (...)` | `not_in` | |
| `is empty` | `is_empty` | no `value` |
| `is not empty` | `is_not_empty` | no `value` |
| `starts with` | `starts_with` | |
| `ends with` | `ends_with` | |
| `exists` | `key_exists` | no `value` |
| `not exists` | `key_not_exists` | no `value` |
| *(no symbol — filters only)* | `key_equals_value`, `key_not_equals`, `null`, `not_null` | send these as `filters` |

## Keywords

- `and`, `or`, `not` — boolean composition
- `( )` — grouping/nesting, up to 32 levels, works identically in both forms
- `is`, `empty` — only meaningful as `is empty` / `is not empty`
- `in` — only meaningful as `in (...)` / `not in (...)`
- `starts`, `ends` — only meaningful as `starts with` / `ends with`
- `exists` — only meaningful as `exists` / `not exists` after a field
- `text:` — explicit free-text prefix (a bare word alone has the same effect)

## Grammar (`src/auditor/app/filtering/query_language.py`)

```
expr        := or_expr
or_expr     := and_expr ("or" and_expr)*
and_expr    := unary ("and" unary)*
unary       := "not" unary | atom
atom        := "(" expr ")" | comparison | free_text
comparison  := IDENT ( "=" | "==" | "!=" | ":" | "!:" | ">" | "<" | ">=" | "<=" ) value
             | IDENT ("starts" | "ends") "with" value
             | IDENT ("in" | "not" "in") ("(" | "[") value ("," value)* (")" | "]")
             | IDENT "is" ("not")? "empty"
             | IDENT ("not")? "exists"
free_text   := ("text" ":")? (STRING | NUMBER | IDENT)
value       := STRING | NUMBER | IDENT
```

Quoting: string values need `"..."`. A literal `"` inside a value is escaped
as `\"` in the query text — and once more if the query text itself travels
inside a JSON string in the request body. Example: matching
`details.expression` against the literal string `variables.yesno2 ==
"Yes"`:

- Query text: `details.expression == "variables.yesno2 == \"Yes\""`
- As a JSON request body: `{"query": "details.expression == \"variables.yesno2 == \\\"Yes\\\"\""}`

## Working with dates (`event_time`)

`event_time`'s value is passed straight through into an OpenSearch `range`
query — the auditor does no parsing/validation of it beyond the generic
range-op check. It accepts anything OpenSearch's `date` field accepts:

| Format | Example |
|---|---|
| ISO-8601 datetime | `"2026-08-01T00:00:00Z"` |
| Date-only | `"2026-08-01"` (midnight UTC) |
| Epoch millis | `1785628800000` (unquoted number) |
| OpenSearch date math | `"now-7d"`, `"now-1h"`, `"now/d"` |

A single leaf is one-sided (`gt`/`lt`/`gte`/`lte`/`equals` only) — a range
between two dates needs two leaves ANDed together:

```
event_time >= "2026-08-01" and event_time < "2026-08-10"
```

```json
{
  "op": "and",
  "children": [
    {"field": "event_time", "op": "gte", "value": "2026-08-01"},
    {"field": "event_time", "op": "lt", "value": "2026-08-10"}
  ]
}
```

Quote the date in the query language — a bare `2026-08-01` isn't a valid
`IDENT`/`NUMBER` token (the dashes break tokenization).

## Nesting

Parentheses (query) / nested `and`/`or`/`not` nodes (filters) compose up to
32 levels deep (`MAX_FILTER_DEPTH`; deeper answers `400`) — a child of `and`/`or` can itself be another `and`/`or`/`not`
node, and so on.

Query:
```
(status = "failed" or status = "completed")
and (tool = "Web Search Tool" or agent = 12)
and not kind = "session"
```

Equivalent filters AST:
```json
{
  "op": "and",
  "children": [
    {
      "op": "or",
      "children": [
        {"field": "status", "op": "equals", "value": "failed"},
        {"field": "status", "op": "equals", "value": "completed"}
      ]
    },
    {
      "op": "or",
      "children": [
        {"field": "tool", "op": "equals", "value": "Web Search Tool"},
        {"field": "agent", "op": "equals", "value": 12}
      ]
    },
    {
      "op": "not",
      "child": {"field": "kind", "op": "equals", "value": "session"}
    }
  ]
}
```

## `match_scope` — structural, not a filter condition

Reshapes which rows come back around a match; sent alongside `filters`/`query`
in the same request body, never inside the AST itself.

| Field | Effect |
|---|---|
| `ancestors: true` | pull in the match's owning node/session wrapper doc(s), up to 2 hops |
| `children: true` | a matched session pulls in its whole tree; a matched node pulls in its own events |
| `rows_before: N` (max 20) | include the N rows immediately preceding each match, same session |
| `full_session_history: true` | supersedes the other three — full unfiltered session tree for every matched session |

## Worked examples

```
status in ["failed", "completed"] and tool = "Web Search Tool"
name : "Session" and duration >= 10
(status = "failed" or status = "completed") and (agent = 12 or tool = "Web Fetch Tool")
error is not empty
details.expression == "variables.yesno2 == \"Yes\""
text: timeout
```
