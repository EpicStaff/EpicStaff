---
status: superseded by ADR-0016
date: 2026-12-07
decision-makers: Artur Drohomeretskyi
---

# New items: the "Apply to new …" setting and rules written at create

Superseded by ADR-0016: [New items follow the role's permissions for new items](0016-new-items-follow-the-future-permissions.md).

## Context and Problem Statement

An item's actions are its rule, else the Default Actions (ADR-0001). A new flow therefore gets the Default Actions of every role at once. Some organizations need "Support must not see the flows the admins create", while Support may still create flows of its own.

How does a role opt out of new items, and how is that guaranteed on every create path?

## Decision Drivers

- Simple from the admin's side: one choice per role and type.
- Access must never be derived from `created_by` at read time.
- No create path may leave a new item open to a role that opted out.
- A member must be able to see what they create.

## Considered Options

1. Always the Default Actions (as before).
2. A per-role, per-type checkbox; when off, new items are hidden from the whole role, the creator's role included.
3. The checkbox, and Create is forbidden while it is off.
4. **The checkbox, and items created by the role's own members always get the role's Default Actions.**
5. A three-way choice (all / only those created by members of this role / none).
6. A separate "items we create" row per role (owner row).

How the rows get written:

- A. An explicit call in each of about 15 create paths.
- B. Automatically, on the first save of an item and on `bulk_create`.

## Decision Outcome

Chosen: **option 4**, written **automatically (B)**.

- Each custom role has, per flat resource type (flows, agents, tools, knowledge sources, secrets), the setting **"Apply to new {flows | agents | tools | knowledge sources | secrets}"** (`RolePermission.auto_grant_new_entities`, default true). In the role editor it is a switch on the "Default Actions" row of the type.
- Tooltip: "On: every new {flow} gets the Default Actions. Off: only {flows} that members of this role create get them."
- **On**: a new item gets no rule for this role; its Default Actions apply.
- **Off**: when an item is created by a member of another role, or by a principal without a role, an item rule with no actions is written for this role. The role does not see the item until an admin edits that rule.
- **Own creations**: an item created by a member of the role gets no rule for that role, whatever the setting says. The role is the creator's single membership in the item's organization (`OrganizationUser.role`) at the moment of creation. Afterwards nothing reads `created_by`: the result belongs to the whole role and survives the creator leaving or changing role. A creator who is no member of the organization exempts no role.
- Turning the setting on later does not open items created while it was off (intended). Removing a rule is an explicit edit.
- A later change of the Default Actions reaches no existing item either, whoever created it (ADR-0015): an item hidden at create stays hidden, and an item a member created keeps the actions it had.
- Built-in roles behave as on. Files have no setting: a new file or folder inherits from the folder it lands in (ADR-0003). On any other resource type the key is refused: "This resource type has no such setting."
- `NewEntityPermissionWriter` runs in the transaction of the create: from `post_save` (created) wired in `rbac.apps`, and from the item models' `bulk_create`. It costs one SELECT, plus one bulk INSERT when a role must be kept out, whatever the number of items. Copy, import, quickstart and subflow creation are creates and are covered. A recycle-bin restore is not a create. The writer records nothing in the user audit trail; the rows are part of the create.

Ceiling rules for the setting (ADR-0007):

- Turning it on, creating a role with it on, or widening Default Actions while it is on, counts as widening: the saver's own role must have the setting on for that type (or be built-in, or superadmin) and hold the gained actions in its own Default Actions.
- Assigning a role checks the setting too: an assigner whose custom role has it off for a type cannot assign a role that has it on for that type. This includes built-in roles that act on the type, and deleting a custom role with holders (they would land on the built-in Viewer). The 403 is `permission_escalation_denied` with an empty `denied_entities` list.

### Consequences

- Good, because S1 ("Support sees every new flow, cannot create": setting on, Default View) and S2 ("Support may create, must not see the admins' new flows": setting off, Create) both work.
- Good, because no create path can forget the rows: the hook is on the model, and one test per kind and create path pins it.
- Bad, because rules with no actions accumulate in the role editor for roles with the setting off. The save summary says how many items stay hidden.
- Bad, because an admin whose own setting is off cannot assign built-in roles that act on that type. This is open for the product owner.
- Neutral: the creator's role is read once, at create time, from a single FK.

## Pros and Cons of the Options

### 2. Hidden from the whole role

- Bad, because a member who creates a flow gets 404 on it.

### 3. Forbid Create while off

- Bad, because S2 becomes impossible.

### 5. Three-way choice / 6. Owner row

- Bad, because an extra row or choice confused the admins it was shown to; the owner chose the simplest option.

### A. Explicit calls

- Bad, because a future create path that forgets the call leaves the item open to roles that opted out.
