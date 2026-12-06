---
status: accepted
date: 2026-12-07
decision-makers: Artur Drohomeretskyi
consulted: backend code review, database review, security review, frontend code review
---

# Machine file access lists replace flow attachments, with a delegation ceiling at save time

## Context and Problem Statement

Machines touch files at run time without a person: agents (through surfaces), code nodes, File Extractor and Audio nodes. Before this change file access came from three places: files attached to a flow (`GraphStorageFile`, the editor "Files" dialog, "Add to flow"), three Read / Write / Delete boxes on code nodes, and allow / deny flags on agent surfaces. Three holes existed:

- `add-to-graph` checked only type-level Files View and Flows Edit: a Files-View-only member could attach any file to a flow whose node could write or delete it.
- Surface rows had no ceiling: `can_edit = allow` needed nothing.
- Agent python tools ran with **every** storage action on every surface file with any allow; surface flags were only a text manifest for the LLM.
- Attachments also capped agents in a flow silently: a surface file not attached was dropped with a log line.

How does a machine get file access, and how is a person kept from handing a machine more than they hold?

## Decision Drivers

- A machine never gets more than its configurer held at save time.
- One model, one mapping to storage actions, one ceiling.
- The flow behaves the same for every runner (ADR-0009).
- A storage credential must stay within RustFS's 4096-byte temporary policy.

## Considered Options

1. Keep flow attachments as a flow-wide boundary, add a ceiling to each front-end.
2. Two front-ends (node grants over attachments, and surfaces) compiled into one model.
3. **One file access list per machine; attachments and node flags removed.**

## Decision Outcome

Chosen: **option 3**.

The model:

- Every machine owns **one file access list**: rows of file or folder × List / View / Edit / Delete, each allow / deny / unset. A folder row covers its contents. Deny wins.
- Machines: agent surfaces (including the inline surface of a task or agent node), code nodes (python node, webhook trigger code, decision-table pre / post code: `NodeStorageAccessList`, one per code slot, rows `NodeStorageAccessItem`), File Extractor and Audio nodes (View only). Surfaces keep `SurfaceStorageItem`.
- Removed: `GraphStorageFile`, `add-to-graph` / `remove-from-graph` / graph files endpoints, the editor attach dialog, "Add to flow" on the Files page, the three boxes on node panels.
- Agents in flows have no flow-wide cap. A flow author narrows an agent on one node through that node's inline surface (deny rows).
- A python tool of an agent gets exactly the surface's rows. The old "every action" default is deleted.
- The credential compiler makes no decisions: list → List only, view → Get, edit → Put, delete → Delete, deny → explicit storage Deny. It refuses IAM wildcards and policy variables in paths.
- The flow editor "Files" button opens a read-only summary of every file and folder the flow's nodes use, with node and actions (`GET /api/graphs/{id}/storage-access-summary/`, View on the flow).
- Exports strip the lists; old export files' node flags are dropped on import. Flow versions keep each node's list.

The delegation ceiling (`MachineFileAccessCeiling`), checked only at save, on the saver:

| Machine flag | Saver must hold on the file or folder |
|---|---|
| list, view | View |
| edit | Edit (+ Create on a folder) |
| delete | Delete |

- Any allow on a **folder** row needs the matching action on **everything inside it**, all or nothing, hidden items counted, one query. A machine must not read a file hidden from the person who granted it.
- Deny and unset are always allowed. Removing a deny counts as allowing what it denied. A deny dropped from a shared surface counts against every machine that combines it.
- Checked when a row is added or widened; when code under a granted row changes (all rows of that machine then count as new); when a surface is attached to a node or set as an agent's default surface; when a python tool that uses storage is newly allowed on a machine (the saver must hold **all** that machine's rows); on node save (the node's combined rows before and after: only new or wider rows count).
- Toggles the saver lacks are greyed with a tooltip naming the missing action.
- Refusal: 403 with the body of ADR-0005, for example `You can't give a machine view on the folder "hr": your role lacks View on something inside it.`

Copy, versions and tools:

- **Copy** (node, flow, agent): file actions the copier does not hold are dropped and returned as `warnings`: `{"type": "file_access_dropped", "path", "source", "actions", "message"}`, message `Dropped view on 'reports/q1.csv' in 'Python node' — you do not hold it`. Rows the copier cannot see are left out. A copy that would attach a shared surface giving actions the copier lacks is refused: `Can't copy: the surface "Finance" gives file access you don't hold.`
- **Version restore**: judged per machine like a node save; the restore is refused (403) if the restorer lacks an action it newly hands out. Rows of files that no longer exist are dropped and reported in `warnings` ("— the file no longer exists", or "on a deleted file"). Create-from-version lowers rows like a copy.
- **Python tools used with file access**: a tool runs with the file rows of the agents that use it. Changing its code or its virtual environment's libraries needs the file actions of every agent and agent node that allows it on a surface (deny-mode rows do not count; hidden and binned agents counted). Otherwise 403: `Can't edit 'CSV parser': it runs with file access you don't have`. Venv libraries: "Code that runs in this virtual environment has file access you don't have. You can rename it, but not change its libraries." Rename, description and labels need nothing extra. The tool's detail response carries the lock reason (`code_edit_locked_reason`) so the editor shows the code read-only.

Policy size:

- RustFS rejects a temporary policy over 4096 bytes (`STORAGE_TEMPORARY_POLICY_MAX_BYTES`). Measured: about 970 bytes are fixed, and a single file cost about 140 bytes before this change (15–28 files fitted). This change drops the ListBucket prefix entry for single files and merges rows into a folder that covers them, so **about 40 single files** fit one credential. Folders are practically unlimited.
- A list that does not fit is refused **when saved**: `400 temporary_policy_too_large`, "Too many single files — grant their folder instead".
- A credential that combines several lists (an agent node: default surfaces + listed surfaces + inline surface) is refused **when the run starts** with the same message, never in the middle of a run.

### Consequences

- Good, because the three holes are closed and every machine is judged by one rule.
- Good, because a file added to an agent's surface now reaches every flow that uses the agent, without a second step per flow.
- Bad, because grants outlive the configurer's rights: the ceiling runs at save only.
- Bad, because a person can lose the ability to edit a tool they wrote once someone attaches it to an agent with wider file access; they can still copy the tool and edit the copy.
- Bad, because about 40 single files per credential is the ceiling until another attach mechanism exists (follow-up).
- Accepted risk: code that may read a file can copy it elsewhere.

## Pros and Cons of the Options

### 1. Keep attachments

- Bad, because each file needs two steps (attach to the flow, allow on the node), silent drops stay, and the ceiling would be duplicated per front-end.

### 2. Two front-ends, one compiled model

- Bad, because node grants over attachments over-grant per node and file, and two UIs stay.
