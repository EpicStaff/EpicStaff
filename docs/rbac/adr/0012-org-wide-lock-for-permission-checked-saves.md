---
status: accepted
date: 2026-12-07
decision-makers: Artur Drohomeretskyi
consulted: backend code review, database review, security review, frontend code review
---

# One organization-wide lock for permission-checked saves, 10 s wait, then 409

## Context and Problem Statement

Saves that run a machine file ceiling check (ADR-0008) or a secret Use check on code judge rows that other saves may be changing at the same time: the node's own stored rows, and the surfaces, tools, flows and agents it reaches. The security review proved single-user races: two requests from the same person, one attaching a surface to a node and one adding a storage tool to that surface, each passed its check against the other's old state, and together handed a machine access the person did not hold. Row locks per scope closed some races (the tool row, the flow row, the surface row, the agent row) but not the ones that cross scopes. A second review found the first version of the lock had no wait limit and was held across outside calls (venv creation, Telegram), so one slow import could stall every save of the organization.

How are these saves serialized, and how long may one wait?

## Decision Drivers

- Close every cross-scope race, not one path at a time.
- One lock order everywhere, so no two saves deadlock.
- No save may hang a web worker indefinitely.
- Editor-speed writes take milliseconds; contention is rare.

## Considered Options

1. Row locks per scope only.
2. A graph of row locks across scopes, taken in a fixed order.
3. **One per-organization transaction-scoped advisory lock, taken first, with a wait limit.**
4. Per-machine advisory keys.

## Decision Outcome

Chosen: **option 3** (`tables/services/checked_save_locks.py`, `lock_org_checked_saves`).

- Every save that runs a machine file ceiling or a secret Use check on code first takes `pg_advisory_xact_lock(<namespace>, org_id)` inside its transaction, then the row lock of what it writes, then re-reads what it checks. The lock ends with the transaction.
- Taken by: node saves (python, task, agent, webhook trigger, decision-table nodes), the bulk flow save, version restore, import and partial import, flow and agent copy, surface saves, agent default surfaces, python tool saves, recycle-bin restore (single and bulk; the lock comes before the check).
- A row with no organization (a built-in tool) takes none.
- **Wait limit 10 s** (`lock_timeout`). After it the save is refused with **409** `org_save_in_progress`: "Another save in this organization is in progress. Try again in a moment." Nothing is written; the same request can be sent again.
- A bulk recycle-bin restore stops at the first lock wait and reports the rest as not restored.
- Outside calls stay out of the locked span where the order allows: Telegram registration runs after commit (ADR-0014), and a python tool copy creates its venv outside the lock. An import's sandbox, storage and knowledge calls stay under the lock, bounded by the 10 s wait of others.
- The frontend shows the 409 as a warning toast (`saveInProgressInterceptor`); the flow editor keeps the unsaved draft.
- Left unlocked, judged not exploitable by one person: venv and library endpoints, Telegram trigger nodes, node creates.

### Consequences

- Good, because every cross-scope race is closed by one rule with one lock order.
- Bad, because permission-checked saves in one organization run one at a time. A long import or version restore makes other such saves in that organization answer 409 after 10 s.
- Bad, because pages other than the flow editor (agents, tools, import, copy, restore) may show their own generic error next to the warning (follow-up).
- Neutral: the code marks the ceiling (`ponytail:` comment): switch to per-machine keys if throughput ever matters.

## Pros and Cons of the Options

### 1. Row locks only

- Bad, because races across scopes (surface ‖ node, surface ‖ agent, tool ‖ node) stay open.

### 2. Cross-scope row lock graph

- Bad, because every new path must follow the graph's order or deadlock.

### 4. Per-machine keys

- Good, because unrelated saves would not wait.
- Bad, because one save reaches several machines; choosing and ordering the keys is the same problem as option 2. Kept as the upgrade path.
