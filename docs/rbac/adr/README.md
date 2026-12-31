# Architecture decisions: per-entity permissions

Decisions behind item rules on flows, agents, tools, knowledge sources, secrets, files and folders, and the file access of flows, nodes and agents (Flow files and surfaces). For admins, read [per_entity_permissions.md](../per_entity_permissions.md); for the API, [roles_and_permissions.md](../roles_and_permissions.md).

| ADR | Decision |
|---|---|
| [0001](0001-item-rule-replaces-future-permissions.md) | An item rule replaces the role's future permissions for that one item; every permission needs View. |
| [0002](0002-new-items-follow-the-future-permissions.md) | A new item gets no rule and follows each role's future permissions; a group that must not see another group's new items works in a separate organization. |
| [0003](0003-file-rules-inherit-down-the-folder-tree.md) | File rules inherit down the folder tree; pass-through folders and drop boxes. |
| [0004](0004-hidden-items-answer-404-and-show-only-their-names.md) | A hidden item answers 404 and `id: null`; references show its name through `reference_names`; the dashboard is organization-wide, so the Dashboard permission shows every flow's name and numbers. |
| [0005](0005-one-refusal-owner-and-the-refusal-body.md) | One refusal owner; `denied_entities` (at most 20 items), `more_denied_count` ("… and N more."), `has_hidden_denied_entities` ("It also affects some items you don't have access to."; hidden items are never counted). |
| [0006](0006-per-item-checks-on-references.md) | Adding a reference needs View on the target (secret: Use; subflow: Run), checked at save. |
| [0007](0007-escalation-ceiling-per-item.md) | The escalation ceiling compares per item: a role save checks what it adds, an assignment the whole role. |
| [0008](0008-flow-files-surfaces-and-the-delegation-ceiling.md) | A flow's Flow files say which files it may use and how; only an allowed permission gives anything, and the closest row decides; code, File Extractor and Audio nodes pick rows, agents get what both their surfaces and the Flow files allow; nobody hands a flow or a machine a file permission they lack, and a node whose file access a person does not hold is read-only for them. |
| [0009](0009-a-flow-runs-the-same-for-every-runner.md) | A flow runs the same for every user with Run on it; checks run at save, not at run time. |
| [0010](0010-re-keying-a-trigger-needs-run-on-every-flow-that-uses-it.md) | Re-keying a trigger, or the secret it uses, needs Run on every flow that uses it. |
| [0011](0011-migrations-never-reduce-access.md) | Migrations never reduce access: they over-grant and log. |
| [0012](0012-org-wide-lock-for-permission-checked-saves.md) | Permission-checked saves take one organization-wide lock; after 10 s they answer 409. |
| [0013](0013-one-query-per-page.md) | Per-item access is computed in SQL: one query per list page, no cache. |
| [0014](0014-telegram-registration-after-commit.md) | Telegram trigger registration runs after the save commits. |
| [0015](0015-future-permissions-changes-keep-existing-items.md) | A change of the future permissions keeps the permissions of existing items; the top row changes every item; "Item-specific" means "differs from the future permissions". |

## HTTP status by case

| Case | Status and code | ADR |
|---|---|---|
| The role holds the permission on no item of the resource type (type gate) | `403 permission_denied` | 0001, 0004 |
| The item is hidden from the caller, in another organization, in the recycle bin or missing | `404` (answered like a missing item; endpoints that take the item in the body answer `400`, as they do for a missing one: `POST /api/run-python-code/` on its id field, storage rename, move, copy and ZIP on the path) | 0004 |
| The caller can view the item but lacks the permission | `403 entity_permission_denied` with `denied_entities`, `has_hidden_denied_entities`, `more_denied_count` | 0005 |
| A save references a hidden item | `400`, "not found" on that field | 0004, 0006 |
| A save references a viewable item without the reference permission (View; Use for a secret; Run for a subflow) | `403 entity_permission_denied` naming it | 0006 |
| A copy would reference an item the actor cannot reference | `403 entity_permission_denied`, "Can't copy: …" | 0006 |
| A version restore, or a flow created from a version, would newly reference a viewable item without the reference permission | `403 entity_permission_denied` naming it (an item the actor cannot view is left out with a warning, like a missing one) | 0006 |
| A role save, duplicate or assignment, or the delete of a role with holders, gives more than the caller holds | `403 permission_escalation_denied` (with `denied_entities` (at most 20), `has_hidden_denied_entities`, `more_denied_count`) | 0007 |
| A role save breaks validation: a permission without View, a permission a rule cannot hold, a hidden or missing item in `entity_permission_changes` ("Not found."), more than 5000 changes | `400`, one field error per entry | 0001 |
| A Flow files change (a tick, or removing a row that kept an item closed), a new pick, or an agent or task node's surfaces that give a file permission the saver does not hold, or give up a deny that held it back | `403 entity_permission_denied` (for a Flow files change, `attr` is `storage_file_permissions`) | 0008 |
| Any change of a node whose file access the saver does not fully hold, except its canvas metadata, its connections and deleting it | `403 entity_permission_denied`, "You can't change this node: it uses files your role doesn't have full access to.", then one sentence per permission the saver lacks on a file they can view | 0008 |
| A Flow files entry or a pick naming a file that does not exist, is binned, belongs to another organization or is hidden from the saver; a pick of a file that is not a row of the flow | `400`, "Invalid pk … - object does not exist." on that field | 0004, 0008 |
| A node's picks, or a node's own surface, too long for one storage credential | `400 temporary_policy_too_large`, "Too many single files — grant their folder instead" (at save; at run start for a code node whose access no longer fits; an agent whose access does not fit runs its tools without storage, with a run warning) | 0008 |
| Writing a trigger node, changing a shared webhook trigger or a trigger secret's value without Run on every flow it reaches | `403 trigger_nodes_require_use_permission` | 0010 |
| Copying, importing or restoring a flow with trigger nodes without Run | `403 flow_with_trigger_nodes_requires_use_permission` | 0010 |
| Another permission-checked save of the organization held the lock past 10 s | `409 org_save_in_progress` | 0012 |
