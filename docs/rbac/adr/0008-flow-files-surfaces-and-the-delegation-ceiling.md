---
status: accepted
date: 2026-12-16
decision-makers: Artur Drohomeretskyi
---

# Flow files, surfaces and the delegation ceiling

## Context and Problem Statement

Machines touch files at run time without a person: a code node's code (a Python node, the code of a Webhook Trigger node, the code before and after a Classification Decision Table), a File Extractor or Audio node, and an agent with its tools. A flow runs the same for everyone with Run on it, and also from triggers that have no person at all (ADR-0009). So whatever a machine may do to files is decided by the people who configure the flow, and it reaches everyone who can run it.

Four questions follow:

- Where does a person see, and limit, in one place, which files a flow may touch and how?
- How do the rows of a list give access: what does a folder row reach, and what does a permission left unset mean?
- How does a node or an agent in the flow get its part of that?
- How is a person kept from handing a machine a file permission they do not hold themselves?

Words used here:

- **Flow files**: the one list a flow owns. Each **row** is one Storage file or folder with the permissions the flow may use on it.
- **Pick**: a code, File Extractor or Audio node choosing a row of its flow's Flow files.
- **Surface**: an agent's set of tools, knowledge and files. A *general* surface is edited on the agent page and shared; the *local* surface (the node's own surface) belongs to one agent node or task node.
- **Holds**: a person holds a permission on a file when their role gives it; on a folder it means the folder and everything inside it, items they cannot see included.
- **Resolved**: what a list gives on an item and a permission, after its rows are read by the rules below.

## Decision Drivers

- A machine never gets a file permission its configurer did not hold when they saved.
- Only a permission someone allowed is given. Nothing reaches an item through a row that leaves it unset.
- One model for machines and people: a folder covers everything inside it, and an item's own row decides that item, as with role file rules (ADR-0003).
- One place per flow shows and limits everything the flow may touch. Nothing in the flow reaches more.
- The flow runs the same for every runner (ADR-0009): every check runs at save, and a run's storage credential is built only from what is saved.
- Starting a run adds no query, no check and no warning: access is worked out in memory from the rows the run already loads.
- A storage credential must stay within RustFS's 4096-byte temporary policy.

## Considered Options

Nine choices were made together. In each, the chosen option comes first.

1. Where Flow files live:
   - **a. The table of a flow's attached files (`GraphStorageFile`) is kept and renamed `GraphStorageFilePermission`, with one permission column added.**
   - b. A new table, and the attached-files table dropped.
2. How a row's permissions are stored:
   - **a. One integer bitmask, as roles store their permissions.**
   - b. Four yes/no columns.
3. How a node holds its picks:
   - **a. A many-to-many link from each node slot to the rows; the database deletes a pick with its row.**
   - b. The node keeps a file access list of its own, as an empty wrapper around picks.
   - c. File ids stored on the node and matched against the rows at run start.
   - d. An array of row ids on the node.
4. Where an agent's access in a flow (its surfaces and the Flow files together) is computed:
   - **a. At run start, nothing stored; the same resolver answers the node lock and the editor.**
   - b. When the node is saved, stored per node.
5. How the node lock is enforced:
   - **a. An allow-list: every change of a locked node is refused but its position, its connections and deleting it.**
   - b. A list of locked fields per node type.
6. What a permission left unset on a row means:
   - **a. Not allowed: only an allow gives a permission; the item's own row, else the nearest folder row above it, decides.**
   - b. Take the value of the folder row above.
7. Where a deny counts:
   - **a. Inside one surface a deny is a row value like any other (the nearest row decides); across an agent's surfaces a deny closes what another surface allows.**
   - b. A deny wins everywhere, also over a closer allow in the same surface.
   - c. Across surfaces an unset permission also closes what another surface allows.
8. Who may take access away:
   - **a. Anyone who may edit the list; the editor asks first when they could not give it back.**
   - b. Only a person who holds the permission; a cell they do not hold is frozen both ways.
9. When folder access is checked:
   - **a. At save only: a folder row covers files added later, and a run gets the same access whoever starts it.**
   - b. Again at every run start, against the person who gave the row.

## Decision Outcome

Chosen: **1a, 2a, 3a, 4a, 5a, 6a, 7a, 8a, 9a**.

### How rows give access

These rules hold for surfaces and for Flow files alike. One resolver applies them for every reader: the run's credential, the checks at save, the node lock, the editor's summary and the combined surface views (`machine_file_access/file_access_resolution.py`).

- **R1. Permissions.** A row is one file or folder with four permissions: List, View, Edit, Delete. In a surface each permission is allow, deny or unset; in Flow files it is ticked (allow) or not (unset). Only allow gives the permission.
- **R2. One list.** For an item and a permission, the item's own row decides; without one, the nearest folder row above it; without one, nothing (`resolve_list`). A closer allow beats a farther deny, so "the folder is closed, except this file" works. A folder row covers everything inside it, now and later, except the items with rows of their own below it. Example: Flow files have `reports/` with View and Edit, and `reports/q1.csv` with nothing ticked. Every node of the flow may change `reports/2026.csv`, and no node may touch `reports/q1.csv`.
- **R3. Several surfaces of one agent.** Each surface is resolved alone (R2), then per item and permission: any deny closes; else any allow gives; else nothing (`resolve_surfaces`). A deny matters only here: it settles a conflict between surfaces. Example: the surface Finance allows View on `finance/` and denies View on `finance/hr/`; the surface Office allows View on `finance/hr/handbook.pdf`. The agent may View `finance/2026/q1.csv` but not `finance/hr/handbook.pdf`. An unset permission closes nothing in another surface: had Finance left `finance/hr/` unset instead of denying it, the agent could View `handbook.pdf` through Office.
- **R4. An agent in a flow.** A permission on an item is allowed only where the agent's surfaces allow it (R3) **and** the flow's Flow files, resolved by R2, allow it (`intersect`).
- **R5. Code nodes.** A code node slot gets the flow's resolved Flow files (R2 over every row of the flow), kept only at and under the rows it picks; a File Extractor or Audio node keeps View alone (`narrow_to_picks`). A pick only narrows: an item the flow closes stays closed.
- **R6. Permissions on a folder.** List shows the names of everything inside the folder, at any depth; on a file it does nothing (the editor shows "–"). View opens files by their name and does not list. Edit changes files anywhere inside and adds new ones: storage cannot tell creating a file from overwriting one. Delete deletes files anywhere inside; a file closed by its own row stays. The editor says so under the folder's ticks: "Change and add files anywhere inside", "Delete files anywhere inside; files closed below stay".
- **R7. What storage cannot express.** The credential is built at run start from the rows alone, with no extra logic, so two shapes behave as storage applies them:
  - Allowed, then closed, then allowed again: `docs/` with View, `docs/private/` closed, `docs/private/readme.md` with View. Storage applies a Deny over every Allow, so `readme.md` stays closed.
  - Listing closed on a folder inside a listed folder: `docs/` with List, `docs/private/` without it. `docs/private/` cannot be listed by itself, but a full listing of `docs/` still shows the names inside it. Their content stays closed. Hiding the names needs a listing proxy in front of storage.

  The Flow files dialog shows both as access notes (`access_notes` below).
- **R8. Changes are judged on what they give.** See [The delegation ceiling](#the-delegation-ceiling).
- **R9. Folder access over time.** Every check runs at save. A folder row covers files added to the folder later, and a run gets the same access whoever starts it. Files added, moved or renamed, and role rules changed after the save, are not judged again.
- **R10. Run start.** Resolution, the merge of surfaces and the intersection with the flow run in memory on the rows the run already loads. Starting a run adds no query, no check and no warning.

Rows of files in the recycle bin give nothing. A live file at the same path is decided by live rows only.

### Flow files

- A flow has one list of rows, `GraphStorageFilePermission` (`graph.storage_file_permissions`; from a file, `storage_file.graph_permissions`). A file appears once per flow (`unique_graph_storage_file`).
- A row holds four permissions in the bitmask `permissions`: the `rbac.models.enums.Permission` bits `LIST`, `READ`, `UPDATE`, `DELETE`. The UI shows them as List, View, Edit, Delete; the API sends the role permission codes `list`, `read`, `update`, `delete`. A database check refuses any other bit. There is no deny on a row: a permission not ticked is closed (R1), so a row with nothing ticked closes its item.
- A folder row covers everything inside it, now and later, except the rows below it (R2). The editor explains this once, in a "?" next to the Resource column header; a folder with a visible row inside that holds different ticks is tagged "Items inside differ". An item without its own row shows its folder row's ticks greyed, with "Inherited from reports" after its name; when the deciding row is one the reader cannot see, "Inherited from a folder you can't see".
- A row added inside a folder starts with the ticks its folder row gives the item, so adding a row changes nothing by itself. A row added where no folder row decides starts with nothing ticked.
- Flow files travel in the flow's save (`POST /api/graphs/{id}/save/`) as `storage_file_permissions: [{"storage_file": 12, "actions": ["list", "read"]}]`. Left out, the rows stay as they are; sent, the list is the whole list. Changing Flow files needs Edit on the flow, like any flow save.
- A row whose file the saver cannot view is never changed by a save. On read it shows `storage_file: null` with the file's name in `reference_names`. Its id in a payload is answered like an id that does not exist.
- A subflow uses its own Flow files.

### Code, File Extractor and Audio nodes

- The node picks rows of its flow's Flow files and gets the flow's resolved Flow files at and under them (R5). A picked folder also gives what the rows inside it give, and closes what they close. A File Extractor or Audio node keeps View and nothing else.
- A pick is a row, not a path: a node cannot pick a file inside a folder row unless that file has a row of its own.
- A row that gives nothing at or under it is greyed in the node's picker: "Closed in this flow".
- The pick fields are `graph_storage_file_permissions: [12, 15]` (storage file ids; a file is in a flow once, so the id names the row); on a Classification Decision Table node `pre_graph_storage_file_permissions` and `post_graph_storage_file_permissions`, one per code slot. A pick of a file that is not a row of the flow, or whose file the saver cannot view, is answered like an id that does not exist.
- Every run also has its own folder `sessions/<run id>/` with every permission.
- `NODE_FILE_ACCESS_SLOTS` (`machine_file_access/flow_files.py`) is the one table of node models, their pick fields and the code each slot runs.

### Agent and task nodes

- Three places hold an agent's file access in a flow: the general surfaces it uses, the node's local surface, and the Flow files.
- What the agent gets = `resolve_surfaces(general surfaces, local surface) ∩ resolve_list(Flow files)`, per item and per permission (R2 to R4). Examples:
  - Flow files give `rep.txt` View; the surfaces allow View, Edit, Delete on it → the agent may View `rep.txt`.
  - Flow files give `rep.txt` every permission; no surface names it → the agent gets nothing on it.
  - The surface Finance allows View and Edit on `finance/` and denies View on `finance/hr/`; Flow files have `finance/` with View → the agent may View the files in `finance/`, but not in `finance/hr/`, and may change none of them.
- It is computed at run start (`BaseNodePayloadService._build_surface_resources`) from the saved surfaces and rows, in memory (R10). The file list the agent is told it may use is the access its credential enforces. A run outside a flow (an agent's voice chat) gets what its surfaces give.
- When the flow gives an agent less than its surfaces ask, the run goes on with what the flow gives. The editor shows it on the node.

### The delegation ceiling

`MachineFileAccessCeiling` decides what a person may hand a machine. It runs only at save, on the saver. To give a permission, the saver must hold:

| Permission | The saver must hold on the file or folder |
|---|---|
| List, View | View |
| Edit | Edit (and Create, on a folder) |
| Delete | Delete |

On a folder the saver needs the permission on **everything inside it**, items they cannot see included, all or nothing. A machine must not reach a file hidden from the person who gave it.

**The cell rule.** A change is judged on resolved results (R2 to R5), before and after the save, per item and permission. Only a permission that becomes newly allowed needs the saver to hold it (`newly_allowed`), whoever set it before. Taking access away needs nothing: unticking an allow, adding a deny, adding a row that closes an item. Both editors save at once, so when the person could not give the permission back, the editor asks first: "Remove View on finance/report.csv? You don't hold View there, so you won't be able to give it back." For a deny: "Deny View on finance/report.csv? You don't hold View there, so you won't be able to clear this deny." A cell they could not give is greyed for ticking only.

**Giving up a deny is giving.** A deny of a surface closes what another surface allows (R3), so removing it is a grant of what it held back (`given_up_denies`): unticking a deny, resetting or removing a row that holds one, binning a surface that has one, detaching such a surface from a node, or changing its owner agent. It needs the permissions the deny held back, judged on that surface alone, without looking at other surfaces or agents. In the editor such a cell is greyed ("Clearing its View deny needs your View"), and its row cannot be removed. Otherwise, deleting a whole surface, flow or node follows that object's own Delete permission.

**The reset rule.** Removing a row inside a folder resets the item to the folder row above it. That can open the item, so the reset is judged by the cell rule on what it opens. Before it, the editor asks what changes:

- In the Flow files dialog, one server request on the unsaved rows (`POST /api/graphs/{id}/storage-access-preview/`) tells per node what it would gain or lose, for example: "**Reset theory.txt to general_folder/?** Agent-Node will get List and View on it." or "Agent-Node loses View on it." When nothing changes, there is no question. When access the reader cannot see changes too, the question adds "It also changes access you can't see." When the request fails, nothing is removed.
- On the agent page a surface reaches agents in many flows, some hidden from the editor, so the question names only the surface's own change, for example: "theory.txt will take View from general_folder/ in this surface."

What each save is judged on:

- **A cell of Flow files.** Ticking a permission needs that permission. Unticking needs nothing. Removing a row is a reset: it needs what it newly opens.
- **A pick.** Picking is a grant: a new pick needs every permission the node newly gets through it (the flow's resolved Flow files at and under the row; for a File Extractor or Audio node, View). A pick that stays needs nothing.
- **An agent or task node's surfaces.** Attaching or removing a general surface, or changing the local surface's file rows, needs every permission the node newly gets in this flow after the save, and every deny a surface of the node gives up. Newly allowing a Python tool, through either kind of surface, needs every permission the node gets, because the tool runs with all of it. What the node keeps or loses needs nothing. A surface that gives nothing in this flow needs nothing.
- **An agent's realtime chat.** Setting an agent's default surfaces, or giving a surface a new owner agent, is judged on what the surfaces then reaching the chat newly give it, and each surface that newly reaches it is also judged alone. Restoring a surface or an agent from the recycle bin is judged on what it gives back to chats and to the nodes that list it; restoring a flow is not judged (`default_surfaces.py`).
- **The node lock.** A node is editable only by a person who holds all the file access it has now: what it gets through its picks (code, File Extractor, Audio) or what it gets in the flow (agent, task). For anyone else the save refuses every change of the node except its `metadata` (the canvas position; on a Classification Decision Table also the explanations the editor shows, which no run reads), its connections (edges, and the routing fields of a Classification Decision Table) and deleting it (`NODE_FIELDS_FREE_OF_THE_LOCK` in `machine_file_access/node_lock.py`). The lock compares the node as it renders before and after the save, so a field added later is locked without anyone listing it. Rename is refused.
- **The lock reaches what a locked node runs on.** An agent or task node runs with its agent, with what each surface it lists or its own surface gives it (instructions, tools, knowledge), and sends what it works on to LLM configs. A Classification Decision Table sends what its code read to the LLM configs and System One configs its prompts run on. A person for whom such a node is locked may not change any of these objects (`NodeRunInputLock` in `machine_file_access/node_run_input_lock.py`; python tools in `tool_lock.py`):
  - **Agent definition** the agent or task node uses: every field but its description, metadata, labels and default surfaces. Rename is refused.
  - **Stored surface** the agent or task node lists: its instructions, python tools, MCP tools and knowledge. Its name and labels stay free; its file rows and owner agent keep their own checks. The node's own surface is part of the node, and the node lock judges it.
  - **Python tool** a locked machine allows: its name, description, variables, code and venv libraries (see Python tools below). Labels stay free.
  - **MCP tool** a surface of the node allows (listed or its own): its transport, tool name, name, auth secret and timeouts. Labels stay free.
  - **Knowledge source** a surface of the node has (listed or its own): its name and description, which the agent is told as the knowledge tool's.
  - **LLM config** the node runs on: every field the run sends; its name, visibility, tags and context window stay free. An agent or task node runs on its agent's own and fallback config. A decision table runs on each prompt's own config, the config of a prompt's System One config, and its own default and fallback config.
  - **Custom model** such a config uses: its name and provider, by which LiteLLM routes the config's requests.
  - **System One config** a decision table prompt uses: its provider, model name, API key secret and LLM config. Its name stays free.
  - **Organization default**: which config is the default agent config, while an agent of the node uses the default, and which config is the default decision table config, while the table uses the default; on the AI Models page and in the quickstart apply alike. The default config itself is an LLM config the node runs on.

  The nodes counted are every node that runs on the object, nodes of flows in the recycle bin included. An agent or task node is judged on what it gets in its flow, a decision table on what it gets through its picks. A value sent as it is stored is no change. Deleting any of these objects is not judged. The refusal is the node lock's body, with a message naming the object only (for example `You can't change what this agent runs: a node that uses it has file access your role doesn't have.`); it never names the node or its flow, and names files only from surfaces the saver is shown. Not covered by this lock: an agent's realtime chat, and a knowledge source's documents and search configs.
- Taking access away from a row needs nothing, even when a node that picked it is locked for the saver through another row: the node only loses access.

Surfaces edited on the agent page follow the same rules: giving needs the permission, taking away is free, giving up a deny is giving. A flow only narrows what a surface gives. Every check runs under the organization-wide save lock (ADR-0012).

Refusals are `403 entity_permission_denied` with the body of ADR-0005 (`denied_entities` names the files the saver can view; `has_hidden_denied_entities` says whether others are affected). A refusal about an agent or task node names only what the surfaces the saver may see (and the node's own surface) give it; a permission that comes only from a surface they may not see is told through `has_hidden_denied_entities` alone. The texts name the permission that is missing, for example:

- `You can't give this flow Edit on the folder "reports/": your role lacks Edit on something inside it.`
- `You can't remove the file "reports/q1.csv" from this flow: your role lacks View on it.`
- `You can't use "reports/" in this node: your role lacks Edit on it or on something inside it.`
- `You can't change this node: it uses files your role doesn't have full access to.`

A refusal of a Flow files change carries `attr: "storage_file_permissions"`.

### What the editor reads

`GET /api/graphs/{id}/storage-access-summary/` (View on the flow) gives, in a constant number of queries, what the editor cannot work out itself:

- per row: `actions`, `entity_actions_allowed` (the permissions the reader holds on the row, a folder judged with everything inside it: this decides which cells the reader may tick and which rows they may pick) and `used_by` (the nodes that pick it, and the agent and task nodes whose surfaces ask for a path overlapping it);
- per node with file access: `is_file_access_locked`, and for an agent or task node `surface_file_requests` (per file or folder its surfaces ask for: `requested_actions`, `given_actions` and `affected_by_hidden`; a path inside a requested folder is its own request when the flow's own row there closes what the folder gives, with `given_actions` and `affected_by_hidden` judged at that path alone);
- `access_notes`: per node and path, where storage gives less than the rows say (R7), told only where the node as the reader sees it hits the same limit: `closed_inside_open` ("<permissions> allowed, yet storage can't open it: a folder above it is closed.") and `names_visible_in_listing` ("Closed for listing, yet its file names show when the folder above is listed."), with the node's agent to link when the reader can view it. The dialog shows them in a collapsed bar, hidden when there are none.

The dialog also lists, read-only, what surfaces ask for and the flow does not give in full: "Asked by nodes, not fully given by this flow (N)".

`POST /api/graphs/{id}/storage-access-preview/` (Edit on the flow, as its save) takes an unsaved Flow files list and answers, per node, what it would gain and lose (`gained`, `lost`) and `has_hidden_changes`. It writes nothing. The reset question is built from it.

What a node gets is computed on everything: all its surfaces and every row of the flow, hidden ones included. The answers show only what the reader can see. Where access they cannot see changes a shown value, the value is marked (`affected_by_hidden`, `has_hidden_changes`) and the editor says "Affected by access you can't see.". A row of a hidden file shows the file's name only, and is used only by the nodes that picked it. Surfaces the reader may not see (no Surfaces View, or an owner agent they cannot view) ask for nothing here. Nothing counts or names what the reader cannot see.

### Copy, export, versions and the recycle bin

- **Copy of a flow**, and a **new flow from a version** (also from the recycle bin): each row keeps only the permissions the copier holds. Every row is kept, also one left with no permission: it closes its item under a folder row above, and lowering a permission only ever closes more. Picks follow the rows. The local surfaces of agent and task nodes are copied as they are: in the new flow the rows are already lowered to what the copier holds. What was dropped is returned in `warnings`: `{"type": "file_access_dropped", "path", "source", "actions", "message"}`, for example `Dropped view on 'reports/q1.csv' in the flow files — you do not hold it`. Files the copier cannot view are told together, without a name or a number: `Dropped permissions on some files you don't have access to in the flow files`.
- **Copy of an agent on the agent page** (no flow): every row of its surfaces is kept, with only the allows the copier holds; denies and unset permissions stay as they are. A copy that would attach a shared surface giving permissions the copier lacks is refused: `Can't copy: the surface "Finance" gives file access you don't hold.`
- **Export** carries no Flow files and no picks; import creates none.
- **A flow version** stores the flow's rows at the snapshot's top level (`storage_file_permissions`) and each node's picks, as ids and permissions only. Reading a version shows each row's current path, a hidden file as `null` with its name, and leaves out rows and picks of files that no longer exist.
- **Restore of a version is a save of the flow by the restorer**: it is judged by the cell rule on what the flow and its nodes newly get, and refused when it gives a permission, adds a pick or changes a locked node that the restorer may not. Rows of files the restorer cannot view stay exactly as they are now. A version without the top-level key leaves the rows as they are. Rows of files that no longer exist are dropped with a warning.
- **Moving a file to the recycle bin** deletes its rows in every flow, and the picks with them; a restored file comes back without them. A binned flow keeps its rows.

### Python tools

A Python tool runs with the file access of every agent that allows it. Changing its code or its virtual environment's libraries needs the file permissions of every agent and of every agent and task node that allows it on a surface, judged on their surfaces alone, not narrowed by the flow (deny-mode rows do not count; hidden and binned ones are counted). A virtual environment is also locked by the code nodes whose code runs in it, and uploading or deleting a version of a custom library, or deleting the library, by the code waiting in an environment that has still to install it. An environment in the recycle bin counts as one, because a restore can install its libraries again; a restore that does so needs the same file permissions as changing its libraries. Otherwise 403: `Can't edit 'CSV parser': it runs with file access you don't have`. Venv libraries: "Code that runs in this virtual environment has file access you don't have. You can rename it, but not change its libraries." Its name, description and variables (the arguments the model calls it with) are what the model is told about it: while a machine that allows it has file access the editor lacks, changing them is refused the same way, judged on the same machines as the code. Variables are compared as the run takes them: the arguments schema the model is told and the user inputs' defaults the code gets, so variables sent back in another shape are no change. Labels need nothing extra. The refusal names files only from surfaces the editor is shown, a realtime chat's included. The tool's detail and save responses carry two lock reasons, both with the 403 text above and judged as the save judges: `code_edit_locked_reason`, so the editor shows its code read-only, and `model_facing_fields_locked_reason`, so the editor shows the name, description and variables read-only. The tool list carries neither.

### Policy size

- RustFS rejects a temporary policy over 4096 bytes (`STORAGE_TEMPORARY_POLICY_MAX_BYTES`). About 970 bytes are fixed; a file under a folder entry that already gives it is left out, and a single file gets no listing entry, so **about 40 single files** fit one credential. A row that closes an item inside an open folder costs about as much as a file: it becomes a Deny. Folders are practically unlimited.
- The picks of one code slot (also when a Flow files save changes what they give) and the file rows of any surface that do not fit are refused **when saved**, measured on what they resolve to: `400 temporary_policy_too_large`, "Too many single files — grant their folder instead".
- An agent's credential combines its surfaces and the flow's rows. One that does not fit does not stop the run: the agent's tools run without storage, and the run records the warning "The Python tools of this flow's agents have no access to file storage in this run." with the reason. A code node's credential that does not fit stops the run **when it starts**, with the same message, never in the middle of a run.
- `to_entries` turns a resolved result into the entries of a credential: an entry allows what is allowed on its path and not already given by an allowed entry above; it denies what is closed on its path while an allowed entry above would reach it. A closing entry is never repeated under one that already closes the same permissions. The policy builder makes no decisions: list → `s3:ListBucket` on a folder only, view → Get, edit → Put, delete → Delete, a denied permission → an explicit storage Deny. It refuses IAM wildcards and policy variables in paths.

### Consequences

- Good, because only what someone allowed is given: an unset permission never opens an item, on a surface or in Flow files.
- Good, because machines and people follow one model: a folder covers what is inside it, and the closest row decides.
- Good, because one list per flow says what the flow may touch, and nothing in the flow reaches more: a code node gets the flow's access under its picks, an agent gets only what both its surfaces and the Flow files give.
- Good, because every grant to a machine is judged by one rule, at save, on the person who makes it, on what the change gives rather than on which ticks it touches.
- Good, because access is computed at run start in memory: a surface edited on the agent page reaches every flow at once, narrowed by each flow's rows, with no stored copy to recompute and nothing added to starting a run.
- Good, because the lock is an allow-list: a field added to a node later is locked without anyone listing it.
- Bad, because grants outlive the configurer's rights: the ceiling runs at save only.
- Bad, because a person can take away access they cannot give back; the editor asks first.
- Bad, because a person can lose the ability to edit a tool they wrote once someone attaches it to an agent with wider file access; they can still copy the tool and edit the copy.
- Bad, because about 40 single files, or rows closing items inside open folders, fit one credential; more need a folder.
- Accepted: a folder row reaches files added to the folder later at once, and files moved or role rules changed after the save are not judged again (R9).
- Accepted: an item allowed inside a closed folder inside an open folder stays closed, and a full listing of a listed folder shows the names inside a folder closed for listing (R7). The editor shows both as access notes.
- Accepted: one file the person cannot see inside a folder keeps them from ticking that folder row's permissions and locks the nodes that picked it.
- Accepted: code can ignore library checks and call Storage directly; the credential is the boundary. That is why there is no Create column: it could not be enforced.
- Accepted: an item rule that hides a file from a role does not hide it from a flow whose folder row covers it.
- Accepted: widening a row gives more to code the widener may never have read. The editor asks first and names the nodes that use the row.
- Accepted: code that may read a file can copy it elsewhere.

## Pros and Cons of the Options

### 1b. A new table for Flow files

- Bad, because it adds a table and a copy step for the same result: a flow's attached files already are one row per (flow, file), with the soft-delete fields a binned flow needs.

### 2b. Four yes/no columns

- Bad, because resolution and the lock would each make four comparisons where a bitmask needs one, and roles already store their permissions as a bitmask.

### 3b. A file access list per node, kept as an empty wrapper around picks

- Bad, because it keeps a model with nothing of its own between a node and its rows: one more table that every reader and writer of picks must go through.

### 3c. File ids on the node, matched at run start

- Bad, because a row removed and added back would revive old picks nobody made again.

### 3d. An array of row ids on the node

- Bad, because the database cannot guarantee that a pick points at a row of the node's flow, or delete the pick with its row.

### 4b. Stored per node at save

- Bad, because every surface edit on the agent page would have to recompute every flow that uses the agent, and a missed recompute leaves access that nobody gives.

### 5b. A list of locked fields per node type

- Bad, because a field someone forgets to list is an open door.

### 6b. An unset permission takes the value of the folder above

- Bad, because a folder's allow reaches a file whose own row has nothing ticked, so an agent can read files nobody allowed, and a Flow files row with nothing ticked closes nothing.
- Bad, because removing a row can then open access while the editor reads it as taking access away.

### 7b. A deny wins inside a surface too

- Bad, because "the folder is closed, except this file" cannot be written in one surface.

### 7c. An unset permission also closes across surfaces

- Bad, because a deny would then mean nothing an unset permission does not already mean.

### 8b. Only a person who holds the permission may take it away

- Bad, because it blocks safe changes, such as closing access that is too broad, while deleting the whole surface stays possible anyway.

### 9b. Folder access checked again at every run start

- Bad, because a flow would stop working when the person who gave a row loses access, and starting a run would cost a check and a query.
