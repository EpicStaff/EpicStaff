---
status: accepted
date: 2026-12-07
decision-makers: Artur Drohomeretskyi
---

# One refusal owner and the refusal body

## Context and Problem Statement

Many requests touch several items: a bulk delete, a folder delete, a save that references agents and tools, a change to a webhook trigger used by many flows. Before this change a 403 named one missing type-level permission. With item rules the caller needs to know which items were refused, without learning anything about items they cannot see.

The backend review found the "named / counted" refusal built by hand in three places; one copy failed open on missing ids. The database review found a folder refusal that named every item inside it, unbounded.

What does a refusal say, how long may it get, and who builds it?

## Decision Drivers

- Readable by a person and by an MCP client: what was refused, on which items, and why.
- Nothing about hidden items except that there are some: never their names, never their number.
- Bounded size and a bounded number of queries, whatever the number of items.
- One place builds the answer; it fails closed.

## Considered Options

1. Refuse at the first denied item.
2. **Check everything, refuse once (all or nothing); name viewable items up to a cap; count the other viewable ones; only say whether hidden ones are affected.**
3. Name every viewable item, no cap.
4. Partial success: do what is allowed, report the rest (kept only for endpoints whose result is naturally partial).

## Decision Outcome

Chosen: **option 2**, built by one owner on the resolver (`EntityPermissionResolver.assert_can_on_every`, `refused_files`) and raised as `EntityPermissionDeniedError`.

Body (403, code `entity_permission_denied`; the project error envelope carries the sentence in `detail` and the refusal details in `context`):

```json
{
  "type": "client_error",
  "errors": [
    {
      "code": "entity_permission_denied",
      "detail": "You can't edit the flow \"Refund bot\": your role does not have Edit on it.",
      "attr": null,
      "context": {
        "denied_entities": [{"entity_type": "flow", "id": 12, "name": "Refund bot", "action": "update"}],
        "has_hidden_denied_entities": false,
        "more_denied_count": 0
      }
    }
  ]
}
```

- `denied_entities[].entity_type` is the kind code (`flow`, `python_tool`, `file` …), because python and MCP tools share one resource type with separate id spaces. `action` is the permission code. Only permissions an item rule may hold are named; Create on a flat kind is refused all the same and named nowhere.
- `has_hidden_denied_entities`: true when the refusal also affects items the caller cannot view or cannot reach (another organization, the recycle bin, a missing id) — fail closed. It is a yes or no: no number of hidden items leaves the server, in `context` or in `detail`.
- `more_denied_count`: refused viewable items past the cap.
- The cap: every refusal names at most **20** items (`NAMED_DENIED_LIMIT`), whatever the request; `EntityPermissionDeniedError` applies it, so no caller can forget it. An item refused several permissions counts once. An item past the cap that the caller cannot view (a refused reference names one without its id) sets `has_hidden_denied_entities`, never counts in `more_denied_count`.

Two shapes of request:

| Request | Hidden item | Viewable items without the permission |
|---|---|---|
| Items the caller **named by id** (`assert_can`: open, save, delete, bulk delete, export selection) | 404 for the whole request, before anything else | the first 20 named, in the order asked; the rest counted in `more_denied_count` |
| Items **reached through something else** (`assert_can_on_every`, `refused_files`, the machine file ceiling: what lies inside a folder, the flows using a trigger or a secret, the collections sharing a document) | sets `has_hidden_denied_entities` | the first 20 named, ordered by name (only those are read); the rest counted in `more_denied_count` |

Sentences (`_DenialWording`):

- One item: `You can't edit the flow "Refund bot": your role does not have Edit on it.`
- Several of one kind and permission: `You can't delete 3 flows: "A", "B", "C".`
- Past the cap: `… and 5 more.`
- Hidden items with named ones: `It also affects some items you don't have access to.`; hidden items only: `You can't do this: it affects some items you don't have access to.`
- Permission labels come from the catalog (View, Create, Edit, Delete, Export, Use).
- A copy refused over references: `Can't copy: this flow uses the agent "Accountant", which you can't access.` (ADR-0006).
- A refused reference may name an item the caller cannot view, with `id: null`, because the referrer shows that name anyway.

Other refusals carry the same keys: `permission_escalation_denied` (ADR-0007; empty lists when the refusal is about no single item), `trigger_nodes_require_use_permission` (ADR-0010) and the machine file ceiling (ADR-0008).

The frontend (`formatDeniedEntitiesMessage`) shows `detail` first. When `detail` is the wording above, it already names the items and holds "… and N more." and "It also affects some items you don't have access to.", so nothing is added. Only a refusal with a sentence of its own (the copy refusals, the python tool lock) gets more text: "Not allowed:" and the items `detail` does not name, then " … and N more" when `detail` lacks it, then the hidden items when `has_hidden_denied_entities` is true and `detail` lacks "you don't have access to" — ", and some you don't have access to" after a "more" part, " … and some you don't have access to" without one, or "Not allowed: some items you don't have access to." when nothing is named.

Partial endpoints keep partial results and report skips in the success body: folder ZIP (`X-Download-Manifest`), folder copy, export (`excluded`), import from storage (`export_not_allowed`).

### Consequences

- Good, because one owner decides, in at most two queries, however many items are involved: one when nothing is refused, one more to name and count.
- Good, because the body size is bounded for every refusal, whatever the number of items.

## Pros and Cons of the Options

### 1. First denied item

- Bad, because the caller fixes one item, retries, and meets the next.

### 3. No cap

- Bad, because a folder with 10,000 items lacking Delete produced an unbounded body and an unbounded query.

### 4. Partial success everywhere

- Bad, because half-applied saves and deletes are hard to undo; kept only where the result is naturally partial.
