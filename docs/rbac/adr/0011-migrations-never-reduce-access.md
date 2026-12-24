---
status: accepted
date: 2026-12-07
decision-makers: Artur Drohomeretskyi
---

# Migrations never reduce access: over-grant and log

## Context and Problem Statement

This change ships in one PR with no feature flag. It moves several writes to other permissions (content writes now need Edit on the root, references need View, copy needs View + Create), makes View strict for every permission, turns the files attached to a flow into the flow's Flow files: rows with their own permissions that nodes pick and that bound agents (ADR-0008), and makes a permission left unset on a surface row mean not allowed (ADR-0008, R1). An exact conversion of every stored role and every machine is sometimes hard (for example, a surface folder row broader than an attachment inside it).

What does the upgrade do to existing roles and machines?

## Decision Drivers

- Binding owner rule: after the upgrade everything that worked keeps working. Never less access than before.
- Where an exact conversion is too complex, grant more without big calculations, and say so in the release notes.
- Migrations must be robust: re-runnable, never failing on unclean data.

## Considered Options

1. **Compensating migrations that only add, logged for review.**
2. No compensation; list the losses in the release notes.
3. Endpoints that accept the old type-level permission for roles without item rules (exact, more code paths).

## Decision Outcome

Chosen: **option 1**.

`rbac`:

- **0016** adds the rule tables and `allowed_permissions`. No item rules are created.
- **0017** adds View to every `RolePermission` row (built-in roles included) that holds a permission of its type without View, and adds `permissions` into `allowed_permissions`. A row with only bits that grant nothing is left as it is. Nothing is removed. Each widened row is logged as a warning.
- **0018** compensates custom roles for the permissions that moved, deciding from the roles as they were before it ran (one pass, no cascade):

| A custom role that holds | Gains |
|---|---|
| Delete or Create on flows | Edit on flows |
| Create or Delete on agents, tools or knowledge sources | Edit on that type |
| Edit on files | Create on files |
| View on files and any of Create, Edit, Delete on knowledge sources | Export on files |
| Delete on voice | Edit on voice |
| View on voice, or View on surfaces | View on agents |
| Create, Edit or Delete on voice, or on surfaces | Edit on agents |
| Edit or Create on flows | Run on flows; View on agents, tools, knowledge sources and files |
| Create or Edit on surfaces, or Create on agents | View on tools, knowledge sources and files |

  Every added permission comes with View on its type. Each widened role is logged (`Access kept on upgrade: added=…`).
- **0019** merges the migration graph with `developer`.

`tables`:

What the released version stores about files, and what is converted:

- A flow has attached files and folders (`GraphStorageFile`; the editor's "Files" dialog and "Add to flow" on the Files page attach them).
- Each code slot has Read / Write / Delete boxes that apply to every attachment of its flow: `storage_grant_read`, `storage_grant_write`, `storage_grant_delete` on Python and Webhook Trigger nodes, and the same with `pre_` and `post_` on Classification Decision Table nodes (twelve columns).
- File Extractor and Audio nodes read every attachment.
- An agent or task node reaches the rows of its surfaces (the general surfaces it lists and its own surface) that lie inside the attachments; a storage Python tool of such a node runs with every permission on those rows.
- Attachments are not stored in flow versions; the node boxes are.

The migrations:

- **0308** adds the indexes the access queries use.
- **0326** renames `GraphStorageFile` to `GraphStorageFilePermission` in place, so every attachment stays as a row of its flow; adds the permission bitmask `permissions`; adds the pick fields on the five node models with file access (six slots: `graph_storage_file_permissions`, and `pre_…` / `post_…` on the decision table). It also joins the migration graph with `developer`.
- **0327** converts the attachments and boxes into Flow files and picks (`tables/migrations/_flow_files_conversion.py`):
  - Each attachment becomes a row of its flow. Its permissions are the union of: List + View when the flow has a File Extractor or Audio node, or a code slot with Read; Edit when a code slot has Write; Delete when a code slot has Delete; per permission, what the combined surfaces of the flow's agent and task nodes allow on that path or inside it, with List wherever they allow View on a folder (View listed a folder, List lists it); every permission when such a node runs a Python tool on rows inside the attachment.
  - A row's own permissions alone decide its item (ADR-0008, R2), so each row also gets the permissions of every row covering it: an attached file inside an attached folder keeps what the folder gave it.
  - An attachment nothing used gets List + View.
  - Every code slot that had a box picks every row of its flow. Every File Extractor and Audio node picks every row. A slot without a box picks nothing.
  - Every Python tool counts as a storage tool: the tools' storage switch is gone, and each runs with the files its node reaches.
  - An agent or task node that runs a Python tool gets, in its own surface (created when missing), every permission on each of its rows inside the attachments. Without it the tool would lose permissions. Shared surfaces never change.
  - In an agent's voice chat a Python tool ran with every permission on the chat's combined rows. Those files go, every permission allowed, into one new surface owned by the agent, named `Migrated file access (agent <id>)` (`, 2` … on a clash), default for voice chats only.
  - A stored flow version gets at its top level (`storage_file_permissions`) the flow's rows as converted, each **widened by what that version's own nodes needed of it** and then by the rows covering it, so restoring an old version never gives a node less than it had. Each code slot picks from its stored boxes as above; a slot without a box stores an empty pick list. The boxes leave the snapshot, and its agent and task nodes get their Python tool's rows in their stored own surface. A snapshot or node that cannot be read is left as it is and logged.
  - Binned flows, nodes and surfaces are converted like live ones, so a restore from the recycle bin gives back what they had.
  - Re-runnable: permissions, picks and own-surface rows are only added or raised, a surface is created only when missing, and a snapshot that already holds Flow files counts as converted.
- **0328** removes the twelve `storage_grant_*` columns.

`agents`:

- **0029** runs after `tables.0328`, so 0327 reads the surface rows as they were stored. It rewrites every surface file access row (shared surfaces, task node and agent node own surfaces; binned rows included), per surface, so that each tick holds what it effectively gave when an unset permission took its value from the folder rows above:
  1. Each permission of a row takes the strongest value (deny > allow > unset) of the row and every folder row above it in the same surface.
  2. A folder row whose View is deny gets List deny: a View deny on a folder also closed listing it.
  3. A folder row whose View is allow and whose List is not deny gets List allow: View on a folder listed it.
  4. List on a file row stays as stored; it gives nothing on a file.

  A live row is raised by live rows only. A binned row is raised by live rows and by binned rows of its own bin batch, so a binned folder never opens a live file at its path, and restoring from the recycle bin gives back what the binned rows gave. Under the nearest-row rule every item then resolves within its surface exactly as before, and the deny-wins merge across surfaces gives the same result: every agent keeps exactly its access. Pure Python over each surface's rows, no assumption about paths beyond the stored "/" ending of folders. Backward does nothing.
- Old export files still import: the node boxes they carry reached nothing in the importing organization and are ignored. `IMPORT_VERSION` is unchanged.
- Flow versions and export files keep the surface rows they were saved with. One saved before 0029 holds unset permissions written for the rule where they took their value from the folder above; restored or imported, it gives its agents less file access, never more, until a later conversion rewrites such rows as 0029 does.

Over-grants of 0327, each logged as one count line (`Flow files over-grant: …`):

- A slot that had only some boxes gets every permission of the rows it picks: a slot with Read only also gets the Edit or Delete another slot of the flow needed.
- An attachment no machine used becomes a row with List and View.
- A surface folder broader than an attachment reached nothing and now reaches the attached part, where the flow allows it.
- A Python tool's rows written into an own surface (or the voice-chat surface) give every permission to the agent too.
- A Python tool that had storage off runs with the files its node reaches, as every tool does: a flow may reach more through it.

Deliberate exceptions, each decided by the owner and logged:

- Copying an MCP tool that holds an auth secret now needs Use on that secret. No Use on secrets is granted to compensate, because Use on secrets is a security choice.
- Copy and create-from-version need View + Create, not Export; the built-in Member role keeps copy.

Three file losses stay, each logged with a count for the release notes (`Flow files, kept loss: …`):

- An explicit deny in a Python tool's surfaces applies to the tool (it had every permission).
- The run-wide shared storage account is closed: a Python tool of an agent or task node reaches only its own node's files, not the paths of every agent and task node of the run. A tool that read another node's files straight from storage stops working (breaking change).
- An attachment to a file already in the recycle bin gives nothing: its row has no permission and no node picks it.

### Consequences

- Good, because on release day nothing changes for anyone until an admin adds an item rule.
- Good, because every surface row is rewritten to what it gave: no agent gains or loses a file permission, so the node, tool and run-input locks, which read what machines get, lock nobody out who could edit before.
- Bad, because surface rows show ticks nobody set by hand: they show what the agent already had.
- Bad, because flow versions and export files saved before 0029 come back stricter until a later conversion.
- Bad, because the over-grants are wide. A custom role that could edit flows can now run every flow and view every agent, tool, knowledge source and file. A role that could only delete voice chats can now edit every agent. Admins narrow roles afterwards; the log names every widened role.
- Bad, because the migration must be rehearsed on a real dump before release.
- Neutral: every data migration only adds access, or keeps it exactly; running it again changes nothing.

## Pros and Cons of the Options

### 2. Release notes only

- Bad, because roles would silently lose permissions on upgrade, which the owner ruled out.

### 3. Endpoints accepting the old permission

- Bad, because it keeps two rules per endpoint forever and makes "no item rules" a special case.
