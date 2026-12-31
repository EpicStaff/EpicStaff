---
status: accepted
date: 2026-12-24
decision-makers: Artur Drohomeretskyi
---

# New items follow the role's permissions for new items

## Context and Problem Statement

An item's permissions are its rule, else the role's future permissions: its permissions for new items, the row "Future {flow} permissions" of the role editor (ADR-0001). A change of the future permissions keeps the permissions of existing items (ADR-0015), so the future permissions say only what a role gets on items created later.

Some organizations want "Support may create flows, but must not see the flows the admins create" (S2). Rules written on every create could give that, at the cost of rules that pile up and a second answer to "what does a role get on a future item".

How does a new item get its permissions, and where does the S2 boundary live?

## Decision Drivers

- One answer per question: what a role gets on a future item is its future permissions, nothing else.
- Creating an item must stay cheap, whatever the number of roles and items.
- Access is never derived from who created an item (ADR-0015).
- The access check on the hot path stays `item rule, else future permissions` (ADR-0013).

## Considered Options

1. A setting per role and type that keeps new items made by other roles hidden, through a rule written at create.
2. **Lazy:** a new item gets no rule; the role's future permissions apply to it.
3. Eager: a create writes one rule per role on the new item, holding that role's future permissions.
4. Containers or labels for flat kinds (a role may see only the flows in its own container).

## Decision Outcome

Chosen: **option 2**.

- A new flow, agent, tool, knowledge source or secret gets no rule. Every role holds on it what its future permissions give, through the resolver's `item rule, else future permissions` (`Coalesce`, `rbac/access/entity_permissions/kinds.py`). Example: Support's future flow permissions hold View; a member of another role creates the flow Refund bot; Support sees it at once.
- A new file or folder follows the folder it lands in, and a top-level one the future permissions (ADR-0003).
- Copy, import, quickstart and subflow creation are creates: the new item gets no rule and the original's rules are not copied.
- Creating a role follows ADR-0015: its future permissions reach no existing item, so every existing item gets a rule with no permissions for the new role at save time. The create dialog shows such an item as "No access".
- The ceiling judges a gain in the future permissions only by the saver's own future permissions (ADR-0007). Assigning a role and deleting a role with holders are judged only by the whole role, compared per item.
- S2 ("may create, must not see others' new items") is out. Where a group must not see the items of another, they work in separate organizations.
- Containers and labels for flat kinds are postponed.

### Lazy or eager

- **Lazy (chosen):** a create costs no query for permissions, and storage does not grow.
- **Eager** costs one rule per role on every create, and roles × items rules overall (100 roles × 100,000 flows = 10,000,000 rules). It slows the role editor lists, the "everywhere" keys and the ceiling. Its only effect, that a later change of the future permissions reaches no existing item, ADR-0015 already gives.
- **The cost that stays:** when a role's future permissions change (also when a role is created), ADR-0015 writes a rule on every existing item of the type that keeps its permissions. It runs at save time, one bulk statement per kind; it is the price of "a change reaches only new items".

### Consequences

- Good, because the role editor has one row for new items, "Future {flow} permissions".
- Good, because a create runs no permission query and writes no rule; no create path can forget anything.
- Good, because role assignment and role delete are judged by the role alone, with no refusal that names no item.
- Bad, because S2 needs a separate organization: two roles of one organization cannot both create flows and each see only their own.

## Pros and Cons of the Options

### 1. A setting per role and type

- Good, because S2 works inside one organization.
- Bad, because it is a second answer to "what does a role get on a future item", and every create pays a query (and an insert for each role that opts out).

### 3. Eager rules

- Bad, because of the rule count above, for an effect ADR-0015 already has.

### 4. Containers or labels

- Good, because S2 would work inside one organization without rules per item.
- Bad, because it is a new concept across the backend, the role editor and every list; postponed.
