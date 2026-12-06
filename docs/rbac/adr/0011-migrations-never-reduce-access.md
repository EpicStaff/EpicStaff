---
status: accepted
date: 2026-12-07
decision-makers: Artur Drohomeretskyi
consulted: backend code review, database review, security review
---

# Migrations never reduce access: over-grant and log

## Context and Problem Statement

This change ships in one PR with no feature flag. It moves several writes to other actions (content writes now need Edit on the root, references need View, copy needs View + Create), makes View strict for every action, and replaces flow attachments with machine file access lists. An exact conversion of every stored role and every machine is sometimes hard (for example, a surface folder row broader than an attachment inside it).

What does the upgrade do to existing roles and machines?

## Decision Drivers

- Binding owner rule: after the upgrade everything that worked keeps working. Never less access than before.
- Where an exact conversion is too complex, grant more without big calculations, and say so in the release notes.
- Migrations must be robust: re-runnable, never failing on unclean data.

## Considered Options

1. **Compensating migrations that only add, logged for review.**
2. No compensation; list the losses in the release notes.
3. Endpoints that accept the old type-level action for roles without item rules (exact, more code paths).

## Decision Outcome

Chosen: **option 1**.

`rbac`:

- **0016** adds the rule tables, `allowed_permissions`, and `auto_grant_new_entities = true` for every row. No item rules are created.
- **0017** adds View to every `RolePermission` row (built-in roles included) that holds an action of its type without View, and adds `permissions` into `allowed_permissions`. A row with only bits that grant nothing is left as it is. Nothing is removed. Each widened row is logged as a warning.
- **0018** compensates custom roles for the actions that moved, deciding from the roles as they were before it ran (one pass, no cascade):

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

  Every added action comes with View on its type. Each widened role is logged (`Access kept on upgrade: added=…`).
- **0019** merges the migration graph with `developer`.

`tables`:

- **0308** adds the indexes the access queries use.
- **0309** adds `NodeStorageAccessList` / `NodeStorageAccessItem`.
- **0310** converts attachments and node flags into file access lists:
  - Code node slot: one row per file attached to its flow (read → list + view, write → edit, delete → delete). File Extractor and Audio nodes: list + view on every attachment.
  - Task and agent nodes: each surface row wholly outside the flow's attachments gets a deny row in the node's own surface (reproduces the old silent cap). A surface folder row broader than an attachment inside it gets **no** deny row: the agent now reaches the whole folder in that flow (over-grant, logged per path).
  - A python tool with `use_storage` keeps "every action" on the node's combined rows inside the attachments, written into the node's own surface (shared surfaces never change). In an agent's realtime chat the same rows go into one new agent-owned surface named `Migrated file access (agent <id>)` (`, 2` … on a clash), default for realtime only.
  - Binned flows, nodes and surfaces are converted like live ones. Stored flow versions get the same lists per snapshot node, in batches; an unreadable snapshot or node is left as it is and logged.
- **0311** drops `GraphStorageFile` and the node storage flags.
- **0314** merges the migration graph with `developer`.
- Old export files still import: a converter step drops the node storage flags. `IMPORT_VERSION` is unchanged.

Deliberate exceptions, each decided by the owner and logged:

- Copying an MCP tool that holds an auth secret now needs Use on that secret. No Use on secrets is granted to compensate, because Use on secrets is a security choice.
- An explicit deny in a storage tool's surface combination now applies to the tool (it used to get every action), logged per path.
- The run-wide shared storage account is closed: a tool that read another node's files straight from storage stops working (breaking change).
- An attachment to a file already in the recycle bin gives no row.
- Copy and create-from-version need View + Create, not Export; the built-in Member role keeps copy.

### Consequences

- Good, because on release day nothing changes for anyone until an admin adds an item rule.
- Bad, because the over-grants are wide. A custom role that could edit flows can now run every flow and view every agent, tool, knowledge source and file. A role that could only delete voice chats can now edit every agent. Admins narrow roles afterwards; the log names every widened role.
- Bad, because the migration must be rehearsed on a real dump before release.
- Neutral: every migration only adds; running it again changes nothing.

## Pros and Cons of the Options

### 2. Release notes only

- Bad, because roles would silently lose actions on upgrade, which the owner ruled out.

### 3. Endpoints accepting the old action

- Bad, because it keeps two rules per endpoint forever and makes "no item rules" a special case.
