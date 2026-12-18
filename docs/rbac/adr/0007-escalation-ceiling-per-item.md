---
status: accepted
date: 2026-12-07
decision-makers: Artur Drohomeretskyi
---

# The escalation ceiling compares per item

## Context and Problem Statement

Before this change the ceiling was one mask comparison (`assert_within_ceiling`): a role could be saved or assigned when every action it held, per resource type, was within the saver's own. With item rules a mask comparison leaks. Lena's role has View by default and Edit on one flow; her `allowed_permissions` holds Edit on flows, so a mask comparison would let her give the role Interns Edit on every flow.

How is "nobody gives more than they hold" checked when access differs per item?

## Decision Drivers

- No escalation through a role save, a role assignment, a duplicate or a role delete.
- Scoped admins must still be able to work: a hidden item must not block a save that does not touch it.
- One rule for roles and for machines (ADR-0008).
- One query per resource type.

## Considered Options

1. **Per item, only what the save adds.**
2. The whole role, compared per item, on every save (Kubernetes style).
3. Masks only (as before).

## Decision Outcome

Chosen: **option 1** for saves; the whole role per item for assignment.

Saving a role (`POST` / `PATCH /api/admin/roles/`, `?dry_run=true` included):

- Every (item, action) the role gains must be held by the saver on that item. Removing is always allowed.
- Widening Default Actions reaches no existing item, in the recycle bin or not (ADR-0015): each keeps the actions it had, so the comparison finds no gain there, and the change is judged as a gain on future items (next point). Files are judged more strictly: a file or folder can later be moved, or restored from the recycle bin, to a place where it follows the Default Actions, so a wider Default for files also needs the gained actions at every file rule of the saver. A saver whose own rule on `reports/q4.csv` lacks Delete cannot add Delete to another role's Default Actions for files. Giving an action to every item (`give_actions_everywhere`, the top row of the role editor) needs the action on every existing item it reaches, hidden items counted.
- What the role gains on future items (ADR-0002) needs the saver's own "Apply to new …" setting on for that type (or a built-in role, or superadmin) and the gained actions in the saver's Default Actions. Turning the setting on does not check existing items.
- Rule points of items in the recycle bin count on both sides, so "bin, widen, restore" cannot give an action the saver lacks.
- A rule change naming an item hidden from the saver answers "Not found." Hidden items are still reached through `give_actions_everywhere`, `remove_actions_everywhere` and resets.

Assigning a role (memberships): the whole role must be within the assigner, compared per item, the new-items setting included.

Deleting a role with holders: they land on the built-in Viewer, so the delete (and its `?dry_run=true` preview) runs the assignment ceiling against Viewer.

Duplicating a role (`POST /api/admin/roles/{id}/duplicate/`): runs in the backend.

- Same organization: Default Actions, new-items settings and every item rule are copied, including rules on items the copier cannot see.
- Another organization: Default Actions and settings only; the dialog says "Per-item rules are not copied to another organization."
- Plugin role permissions are copied too.
- The ceiling judges the copy as a whole (a new role gains everything). A name clash answers `400 role_name_conflict`.
- The audit records "Copied from role "<name>"" and "Copied 3 own rules and some on items you don't have access to." The number counts only the rules on items the copier can view; rules on items the copier cannot view are told as "some", never counted, and when every copied rule is on such an item the line is "Copied own rules on items you don't have access to."

The comparison runs only at the rule points of both sides plus the defaults: one query per type. Superadmin bypasses. A refusal is `403 permission_escalation_denied` and always carries `denied_entities`, `has_hidden_denied_entities` and `more_denied_count` (empty when it is about no single item). Like every refusal it names at most 20 items the caller can view, counts the other viewable ones in `more_denied_count` and only says whether hidden items are affected (ADR-0005).

In the role editor, a cell the saver cannot turn on is greyed (only while it is unticked: removing is always allowed). A per-item row's `editable_actions` is the caller's own actions on the item, within what a rule there may hold.

### Consequences

- Good, because Lena can manage the one flow she edits without being able to give Edit on all flows.
- Good, because a hidden item never blocks a save that does not reach it.
- Bad, because an admin whose own new-items setting is off for a type cannot assign built-in roles that act on that type, nor delete a role with holders. The refusal body does not name the setting. Open for the product owner.
- Neutral: the same "checked on change, removing is free" rule guards machines (ADR-0008).

## Pros and Cons of the Options

### 2. Whole role on every save

- Bad, because scoped admins are locked out by rules on items they cannot see, and it contradicts the machine rule.

### 3. Masks only

- Bad, because it allows the escalation above.
