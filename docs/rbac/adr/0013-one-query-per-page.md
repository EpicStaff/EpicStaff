---
status: accepted
date: 2026-12-07
decision-makers: Artur Drohomeretskyi
---

# Performance: per-item access is computed in the database, one query per page

## Context and Problem Statement

Every list of flows, agents, tools, knowledge sources, secrets and files is now filtered by the caller's View, and every item carries `entity_actions_allowed`. Files inherit rules down the tree (ADR-0003). Refusals, the escalation ceiling, reference checks and copies all ask about many items at once.

Where are per-item permissions computed, and what may they cost?

## Decision Drivers

- No query per item and no query per reference.
- No new cache layer to invalidate.
- Organizations of tens of thousands of files.

## Considered Options

1. **Compute in SQL with the list: one annotated query per page.**
2. A precomputed table of final permissions per (role, item).
3. A cross-request cache of resolved permissions.
4. Load rows, then check each in Python.

## Decision Outcome

Chosen: **option 1**.

- One access query (`EntityPermissionResolver.with_actions`) is the single source of truth for lists, single-item checks, exports and references. It filters by organization (own rows plus shared built-in rows), then annotates each row with the role's mask: `COALESCE(item rule, future permissions)` for flat kinds.
- Files: the mask is one `CASE` branch per file rule of the role, matched by path prefix on the `(org, path)` index. Up to 1000 rules (`_CASE_RULE_CEILING`); measured on 35,000 stored items, listing 100 rows took 16 ms with 1000 rules. Past the ceiling each row finds its nearest rule in a correlated subquery: correct, not fast (1.8 s for 100 rows, measured with 210 rules). If roles ever reach this many file rules, keep the rule paths in a table of their own and join it.
- Budgets:
  - a single item: one more indexed query;
  - a list: one query per page, whatever the page size;
  - a refusal over many items: one query, plus one to name and count when something is refused (ADR-0005);
  - escalation ceiling: one query per kind of item (one more for files when a compared rule is on a binned folder);
  - references, copy and version restore: one query per target kind; the file-list ceiling: one query for all restored rows;
  - editing a python tool's code or libraries: a fixed number of queries, whatever the number of agents using it; not run for other edits or for lists;
  - role audit lines come from the diff the save already computes.
- No cross-request cache. The resolver is built once per request and reused (`for_request`).
- Query-count tests on list and detail endpoints pin the budgets, not long load runs.

### Consequences

- Good, because lists stay one query per page as item rules grow, and there is nothing to invalidate.
- Bad, because the SQL of the files mask grows with the role's file rules; past 1000 rules lists get slow.
- Bad, because a role's file rules are read again on every `with_actions` call within a request (one small query; follow-up).

## Pros and Cons of the Options

### 2. Precomputed table

- Bad, because every rule change, future permissions change, folder move and new item would rewrite many rows; kept as a possible cache behind the same interface if ever measured necessary.

### 3. Cross-request cache

- Bad, because invalidation across roles, folders and items is the hard part, and no measurement asked for it.

### 4. Per-item checks in Python

- Bad, because it is one query per item, and paging would show short pages.
