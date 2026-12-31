---
status: accepted
date: 2026-12-07
decision-makers: Artur Drohomeretskyi
---

# An item rule replaces the future permissions for that one item

## Context and Problem Statement

Before this change a role held one set of permissions per resource type (`RolePermission.permissions`). "Support may View and Edit flows" meant every flow of the organization. Organizations need to say "Support may edit the flow Refund bot but must not see the flow Payroll", and the same for agents, tools, knowledge sources, secrets and files.

How does a role hold permissions on a single item, and how does that combine with its per-type permissions?

## Decision Drivers

- A role without any item rule must behave exactly as before.
- One mechanism for every kind; files differ only in inheritance (ADR-0003).
- An admin must be able to give one item more than the future permissions and another item less.
- Access must come from the role and its rules only, never from who created the item.
- The answer must be computable inside the database for whole lists (ADR-0013).

## Considered Options

1. **Replace**: an item rule is the whole permission set for that item; without one, the future permissions apply.
2. **Merge**: an item rule adds to (or subtracts from) the future permissions.
3. **Clip**: an item rule may only narrow the future permissions.
4. Per-user rules instead of per-role rules.

For storage:

- A. One table with seven nullable foreign keys.
- B. One table with a generic `(entity_type, entity_id)` pair and no foreign keys.
- C. One table per kind on a shared abstract base, each with a real foreign key.

## Decision Outcome

Chosen: **option 1, replace**, stored as **option C**.

### Resolution

```
flat kinds:  final permissions = item rule ?? future permissions
files:       final permissions = item rule ?? nearest folder rule above ?? future permissions   (ADR-0003)
```

- An item rule replaces the future permissions for that item. It is never merged. It may hold more or fewer permissions than the future permissions.
- A rule with no permissions (`[]`) hides the item from the role.
- A rule is stored only where an item's permissions differ from the future permissions; the role editor marks such an item "Item-specific". A rule that stops differing is deleted by the save that makes it equal, and a reset (`actions: null`) sets the item to the future permissions (ADR-0015).
- Changing the future permissions changes what new items get and no existing item: an item that had no rule gets one holding the permissions it had. Changing every item at once is a separate, explicit change (ADR-0015).
- A new item gets no rule; every role's future permissions apply to it (ADR-0002).

### Who rules attach to

- **Custom roles only.** Built-in roles never get item rules. A need for one person is solved with a dedicated custom role ("Duplicate role", ADR-0007).
- There are no per-user rules, so removing a member needs no clean-up.
- Superadmin bypasses every check.
- Principals without a role (plugin service accounts, the system key) keep type-level behaviour and see every item of the organization. A user API key resolves through its user's role and is covered.

### Kinds and their permissions

| Kind (wire code) | Model | Permissions an item rule may hold | Create |
|---|---|---|---|
| `flow` | `Graph` | View, Edit, Delete, Export, Run (`use`) | type level only |
| `agent` | `AgentDefinition` | View, Edit, Delete, Export | type level only |
| `python_tool` | `PythonCodeTool` | View, Edit, Delete, Export | type level only |
| `mcp_tool` | `McpTool` | View, Edit, Delete, Export | type level only |
| `knowledge_source` | `SourceCollection` | View, Edit, Delete, Export | type level only |
| `secret` | `Secret` | View, Edit (change the value), Use, Delete | type level only |
| `file` | `StorageFile` | View, Edit, Delete, Export; Create on folder rules only | per folder |

- The kinds are declared once, in `ENTITY_PERMISSION_KINDS` (`rbac/access/entity_permissions/registry.py`). Adding a kind is one registry entry, one rule model and one migration; a kind of a new resource type also needs its words in `_FUTURE_ROW_WORDS` (`_wording.py`).
- The catalog (`GET /api/permissions/catalog/`) exposes each resource type's `entity_actions` (the permissions an item rule may hold), so the frontend draws per-item columns from data.
- The catalog label of `use` is "Use". On flows it means Run. Refusal sentences built from the catalog say "Use"; the trigger messages (ADR-0010) say "Run".
- On a flat kind, Create comes only from the future permissions; a rule never adds it.
- `system=True` secrets are never reachable. Shared built-in items (built-in python tools, `org = NULL`) cannot have a rule ("A built-in item is shared by every organization and cannot have its own rule."). Delete is withheld on them for every role; the other permissions follow the future permissions.
- The `LIST` permission bit stays unused.

### Every permission requires View

Backend validation refuses (400) any permission without View on every write of role access: future permissions, built-in role rows and item rules. Message: `"<permissions> cannot be given without View."`

- One exception: a **folder** rule may hold Create without View (drop box, ADR-0003). The future file and folder permissions follow the strict rule.
- Dependencies are a per-type value object (`ActionDependencies`). Only "requires View" is strict. Cross-type hints in `RECOMMENDED_WITH` stay advisory.

### The computed mask

`RolePermission.allowed_permissions` = future permissions ∪ every item rule of that role and type, binned items included. It is recomputed on every role save, and after commit when a purge deletes rules. It serves the type gate on every request (a role with View in its future permissions and Edit on one flow is not refused early) and the effective-permissions endpoints. If the recompute after a purge fails, it stays wider until the next role save; that is harmless, because the per-item check still decides. For resource types outside the six kinds it equals `permissions`.

### Editing rules

- Rules travel as a delta in `entity_permission_changes` on `POST` / `PATCH /api/admin/roles/{id}/`: `{entity_kind, entity_id, actions}` where the `actions` key lists the permissions, `actions: []` hides, `actions: null` resets. A folder change may carry `include_inside: true` to remove the rules inside it on items the saver can view (an item in the recycle bin judged as if restored); the reset does not remove rules on items hidden from the saver; like any rule, one is dropped once it holds exactly what its item then inherits, which changes no permission. With a permission list the folder then gets those permissions.
- `remove_actions_everywhere` and `give_actions_everywhere` (`[{entity_kind, actions}]`, each kind at most once) remove permissions from, or give them to, every stored item of a kind, with or without a rule, hidden and unloaded ones included (ADR-0015). Removing View on files keeps Create on folders (drop boxes stay). A given set must hold View next to any other permission.
- At most 5000 changes in one save (`ENTITY_PERMISSION_CHANGES_MAX`); more is a 400: "List at most 5000 changes in one save." There is no limit on the number of rules a role holds.
- An item that does not exist, is in the recycle bin, belongs to another organization or is hidden from the saver is refused as `"Not found."`. An item listed twice: "Listed more than once; list each item at most once."
- `?dry_run=true` runs the whole save and rolls it back. It answers the summary lines and how many items gain or lose each permission.
- The User Actions Audit records each change as plain lines: "Future flow permissions: + Edit" ("LLM configs: + Edit" for a resource type without items), an item's permissions added or removed, `Flow "Old bot": reset to the future flow permissions`, `File "hr": reset to what it inherits`, `File "hr": 3 rules inside it removed`. A permission on every item writes one counted line per kind ("Removed Edit from 5 flows and from some you don't have access to.", "Added Edit to 7 flows."; a number covers only the items the saver can view), and a change of the future permissions alone writes "Existing flows keep their permissions."

### Lifecycle

| Event | Item rules |
|---|---|
| Item moved to the recycle bin | rows stay; ignored by the access check on items; hidden in the role editor; kept and reached by role saves (ADR-0015) and counted by the escalation ceiling (ADR-0007) |
| Item restored | the same rows apply again; no rule → current future permissions |
| Item purged | rows deleted (CASCADE) |
| Role deleted | its rows deleted (CASCADE) |
| Copy, import, quickstart | a new item: the original's rules are not copied; it gets no rule (ADR-0002) |
| Export | rules are never exported |

### Data model

`RoleEntityPermissionBase` (abstract: `role` FK CASCADE, `permissions` mask, 0 = no permissions), with one model and table per kind: `RoleFlowEntityPermission` (`rbac_role_flow_entity_permission`), `RoleAgentEntityPermission`, `RolePythonToolEntityPermission`, `RoleMcpToolEntityPermission`, `RoleKnowledgeSourceEntityPermission`, `RoleSecretEntityPermission`, `RoleFileEntityPermission`. Each has `UNIQUE (role, item)`, the item FK CASCADE and no nullable columns. `RolePermission` gains `allowed_permissions`.

`RolePermissionEditor` is the only writer of future permissions and item rules (validate dependencies → ceiling → save → recompute `allowed_permissions` → audit). `BuiltInRoleSeeder` is the only other writer. `EntityPermissionResolver` is the read side.

### Consequences

- Good, because a role with no rules is unchanged: the migration creates no rules.
- Good, because a rule can both widen and narrow, so one mechanism covers "only this flow" and "everything but this flow".
- Good, because real foreign keys give CASCADE on purge and role delete, and indexed lookups per kind.
- Bad, because seven rule tables must be kept in step; the registry and one abstract base keep the code in one place.
- Neutral: a rule equal to the future permissions is not stored. That is safe because a later change of the future permissions keeps every existing item as it was (ADR-0015).

## Pros and Cons of the Options

### 1. Replace

- Good, because the rule on screen is the whole truth for that item.
- Good, because the resolution is one `COALESCE` per row.

### 2. Merge

- Bad, because "remove Export from flow 5 only" needs a negative rule, and the result is harder to read.

### 3. Clip to the future permissions

- Bad, because "View on every flow, Edit on one flow" is impossible, which is the most common request.

### 4. Per-user rules

- Bad, because member removal would need clean-up, and the ticket's need is met by a dedicated custom role.

### A. One table, nullable FKs / B. Generic type + id

- Bad, because A needs a check constraint per kind and B loses CASCADE and referential integrity.
