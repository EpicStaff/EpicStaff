---
status: accepted
date: 2026-12-07
decision-makers: Artur Drohomeretskyi
---

# Per-item checks on references

## Context and Problem Statement

Flows reference agents, tools, knowledge sources, secrets, files and other flows (subflows); agents reach tools, knowledge and files through surfaces. A check of the organization alone (`OrgScopedPrimaryKeyRelatedField`, `OrgVisiblePrimaryKeyRelatedField`) would let a member attach an agent they cannot see to their flow and run it: an IDOR inside one organization.

What must a person hold on an item to start referencing it, and where is that checked?

## Decision Drivers

- Close the IDOR everywhere, with one mechanism the next serializer cannot forget.
- A flow must keep saving when its author later loses access to something it already uses.
- The check adds no query to a serializer field, and at most one per target kind elsewhere.

## Considered Options

1. Check at run time, against the runner.
2. **Check when a reference is added or changed, against the saver.**
3. Check every reference on every save, changed or not.
4. Per-serializer hand-written checks.

## Decision Outcome

Chosen: **option 2**, through two entry points only.

- Each kind declares its reference permission once, next to its item permissions: agent, python tool, MCP tool, knowledge source, file → **View**; secret → **Use**; flow as a subflow → **Run** (and View, since a hidden flow is not found).
- `EntityPermissionRelatedField` (access-aware related field with an `action` parameter) is used instead of the org fields wherever the target is one of the six kinds. The org fields stay for every other target. The check is part of the field's own lookup, so it adds no query, and it skips unchanged references.
- `EntityReferenceGuard` serves paths without a serializer: import, copy and version restore. The bulk flow save goes through the access-aware fields of each node, in their own lookup query.
- A guard test fails on any serializer field that references one of the kinds without the access-aware field.

Rules:

- A hidden target → 400 "not found" on that field. A viewable target without the permission → 403 naming it (ADR-0005).
- **Unchanged references keep saving**, even if the saver lost access to the target.
- **No run-time re-check** (ADR-0009): a saved reference is trusted when the flow runs.
- Secret Use refusals are collected over the whole write and raised once, naming every view-only secret. A secret moved between two fields of the same destination (sink) is not new; between different sinks it is.
- A marker in an LLM, embedding or decision config or in a tool's connection settings names a secret by name. A custom role may write a marker only for a secret it can View and Use, so it cannot name a secret that does not exist yet. Superadmin, system keys and a role that has Use in its future secret permissions and no item rules may write any name.
- **Copy** re-creates references. If the copy would reference an agent, tool, knowledge source, secret or subflow the actor cannot reference, it is refused, naming the items: `Can't copy: this flow uses the agent "Accountant", which you can't access.`
- **Create-from-version and version restore**: an item the actor cannot view is handled like a deleted one (its node is left out or its link cleared, with a warning). A viewable item without the reference permission (Run on a subflow, Use on a secret) refuses the whole operation with `403 entity_permission_denied`. On restore only references the current flow does not already hold are checked, and code that declares a secret needs Use on it again when the restore changes that code. One query per target kind, ids taken from the snapshot's dependency manifest.
- **Import** resolves and reuses only items the importer may View. A hidden match behaves like a missing one: a viewable copy is reused if there is one, else a new item is created. Built-in tools are reused only by an importer who can View tools; otherwise they are recreated (which needs tools Create).
- **Secrets an import names.** A file that names a secret, in code, in a link or in a marker, needs Use on some secret, else the whole file is refused. Then each name is decided by itself (`SecretDeclarationBinder`): a live secret is used only with Use on it; one the importer may only view is reported as `not_referenceable`, a hidden one as `not_found`, and neither is linked. A name no live secret has gets a placeholder secret when the importer has Create, View and Use in the future secret permissions. A new config with a marker is checked like any new config: a viewable secret without Use refuses the import, naming it.
- **Copy needs View on the source plus Create** (on the type, or on the destination folder for files), never Export: a copy stays in the organization. Creating a flow from a version is the same (View on the flow + flows Create).
- **Export** of selected items needs Export on each, all or nothing. Bundled dependencies without Export are skipped and listed by name in `excluded`. Built-in python tools stay exportable by everyone past the type-level tools Export gate.
- Copying an MCP tool that holds an auth secret needs Use on that secret: the copy is a new reference to it.

### Consequences

- Good, because the IDOR is closed at write time, on every path, with a test guarding new serializers.
- Good, because existing flows never break when someone's access is narrowed.
- Bad, because a reference outlives the saver's access: a flow keeps using an agent its author can no longer see. Accepted (no run-time re-check).
- Bad, because importing a config or tool connection whose markers name absent secrets fails for a custom role that cannot create them.
- Bad, because a copy is refused outright when it would use a hidden item; the person must ask someone who can see it.

## Pros and Cons of the Options

### 1. Run-time check against the runner

- Bad, because the same flow would behave differently for different runners (ADR-0009), and schedule and webhook runs have no runner.

### 3. Re-check every reference on every save

- Bad, because losing View on one agent would freeze every flow that uses it.

### 4. Per-serializer checks

- Bad, because about 100 field usages in 20 serializer files would each need the same code; one would be forgotten.
