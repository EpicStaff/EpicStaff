---
status: accepted
date: 2026-12-07
decision-makers: Artur Drohomeretskyi
---

# File rules are inherited down the folder tree

## Context and Problem Statement

Files and folders form a tree; flat kinds do not. Admins think in folders ("Support may read `/finance/`"), and new files appear all the time, uploaded by people and written by agents at run time. A file has a materialized `path` and no parent foreign key; RustFS knows only paths.

How does a rule on a folder reach what is inside it, and what does a person see on the way to an item they may view?

## Decision Drivers

- New files must get sensible access without anyone writing a rule.
- A child may need more than its parent (`/finance/` View, `/finance/drafts/` View + Edit).
- All file permissions live in Postgres; the storage server stays untouched.
- One indexed lookup per item, one query per listing page (ADR-0013).

## Considered Options

1. No inheritance: every file and folder is a flat item.
2. **Inheritance, nearest rule wins; a child may have more or less than its parent.**
3. Inheritance where a child may only narrow (Box) or only folders carry rules (Google Drive, 2025).
4. Attach rules to a path string instead of the `StorageFile` row.

## Decision Outcome

Chosen: **option 2**, rules attached to the **`StorageFile` row id**.

```
final permissions = item rule ?? rule of the nearest folder above that has one ?? future file and folder permissions
```

- A rule is stored only where a file or folder differs from what it inherits; a rule that stops differing is deleted by the save that makes it equal (ADR-0015).
- A folder rule covers everything inside the folder, existing and new. Changing the future file and folder permissions changes no existing item: a top-level item without a rule gets one holding the permissions it had, and what is inside a folder follows that folder (ADR-0015).
- A rule travels with its item on rename and move. A copy gets no rule; it inherits at the destination.
- After a move, item rules travel; everything else inherits from the new place.
- Rare drift (the reconciler re-creates a row with a new id) loses that row's rule. Accepted.
- **Pass-through folders**: folders above a visible item show by name only, marked limited. Listing them shows only the way to visible items. They give no permission. Computed, not stored. Folders with nothing visible below never appear.
- **New files** (from a person or an agent run) inherit from the folder they land in. No setting, no rule written.
- **Drop box**: a folder rule with Create and no View is upload-only. The holder may upload files and make sub-folders and sees nothing inside, own uploads included. The tree marks it "Upload only". An upload or a new folder whose name clashes with an item the actor cannot see is saved under a "#N" name; it never replaces and never errors. A clash with a visible item follows the normal rule (replacing a file needs Edit on it).
- **Create** sits on folder rules only. Creating at a path asks Create of the folder it lands in.

What each file operation needs:

| Operation | Needs |
|---|---|
| List, preview, info, search, tree | View |
| Download a file | Export on it |
| Download a folder as ZIP | partial: what the actor may Export is packed; viewable files without Export are skipped and reported in the `X-Download-Manifest` header (`{"skipped": {"count", "names"}}`, names cut at 2 KB); hidden files are never packed, named or counted; a ZIP of one file needs Export on it, else 403 |
| Upload, new folder | Create on the destination folder; replacing a file also needs Edit on it |
| Rename | Edit on the item |
| Move (or rename into another folder) | Edit on the item + Create on the destination folder; a folder move needs Edit on everything inside, all or nothing |
| Copy | View on the source + Create on the destination folder; a folder copy copies only what the actor may View |
| Delete a folder | Delete on everything inside, all or nothing; viewable blockers named (at most 20, the rest counted), hidden ones only said to exist |
| Import a file into a knowledge source | Export on each file; a folder reached import skips viewable files without Export (reason `export_not_allowed`) and leaves hidden ones out |

- A request path ending with "/" means the folder only. Without "/", the file at that path wins, else the folder.
- The recycle bin lists a binned file or folder only if the role could View it (its own rule, an inherited rule or the future permissions, ignoring the bin mark). A rule of a binned item never reaches a stored item. Inside the bin it decides for its own batch; a rule on a binned folder also takes permissions away from items of other batches binned below that folder, and never adds any.
- The role editor shows a folder ☑/☐ for itself plus "items inside differ" when a visible item inside has a different rule. A folder reset resets only the folder, with an option to also remove the rules inside it on items the saver can view (`include_inside`); the reset does not remove rules on items hidden from the saver (ADR-0015); like any rule, one is dropped once it holds exactly what its item then inherits, which changes no permission.

### Consequences

- Good, because a folder rule covers files that do not exist yet, with no write at create.
- Good, because "drafts editable, finance read-only" is one rule per folder.
- Bad, because the mask of a file depends on the rules of every folder above it. It is computed as one `CASE` branch per rule of the role, up to 1000 rules; past that, a correlated subquery keeps the answers right but slower (ADR-0013).
- Bad, because a rename by the reconciler loses the rule (drift only).
- Neutral: a pass-through folder reveals the name of a folder the person cannot view; only on the way to an item they can.

## Pros and Cons of the Options

### 1. No inheritance

- Bad, because every new file would need a rule, and agent output would land unreachable or open.

### 3. Narrowing only / folders only

- Bad, because "a child may have more than its parent" is a stated need (owner: Linux analogy, rights on a sub-folder do not give rights on its parent).

### 4. Path strings

- Bad, because a rename or move would orphan the rule or need a rewrite of every rule below.
