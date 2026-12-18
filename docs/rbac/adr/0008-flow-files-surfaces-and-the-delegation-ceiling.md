---
status: accepted
date: 2026-12-16
decision-makers: Artur Drohomeretskyi
---

# Flow files, surfaces and the delegation ceiling

## Context and Problem Statement

Machines touch files at run time without a person: a code node's code (a Python node, the code of a Webhook Trigger node, the code before and after a Classification Decision Table), a File Extractor or Audio node, and an agent with its tools. A flow runs the same for everyone with Run on it, and also from triggers that have no person at all (ADR-0009). So whatever a machine may do to files is decided by the people who configure the flow, and it reaches everyone who can run it.

Three questions follow:

- Where does a person see, and limit, in one place, which files a flow may touch and how?
- How does a node or an agent in the flow get its part of that?
- How is a person kept from handing a machine a file action they do not hold themselves?

Words used here:

- **Flow files**: the one list a flow owns. Each **row** is one Storage file or folder with the actions the flow may use on it.
- **Pick**: a code, File Extractor or Audio node choosing a row of its flow's Flow files.
- **Surface**: an agent's set of tools, knowledge and files. A *general* surface is edited on the agent page and shared; the *local* surface (the node's own surface) belongs to one agent node or task node.
- **Holds**: a person holds an action on a file when their role gives it; on a folder it means the folder and everything inside it, items they cannot see included.

## Decision Drivers

- A machine never gets a file action its configurer did not hold when they saved.
- One place per flow shows and limits everything the flow may touch. Nothing in the flow reaches more.
- The flow runs the same for every runner (ADR-0009): every check runs at save, and a run's storage credential is built only from what is saved.
- Surfaces on the agent page keep their meaning: allow / deny / unset per action, deny wins.
- A storage credential must stay within RustFS's 4096-byte temporary policy.

## Considered Options

Five choices were made together. In each, the chosen option comes first.

1. Where Flow files live:
   - **a. The table of a flow's attached files (`GraphStorageFile`) is kept and renamed `GraphStorageFilePermission`, with one action column added.**
   - b. A new table, and the attached-files table dropped.
2. How a row's actions are stored:
   - **a. One integer bitmask, as roles store their actions.**
   - b. Four yes/no columns.
3. How a node holds its picks:
   - **a. A many-to-many link from each node slot to the rows; the database deletes a pick with its row.**
   - b. The node keeps a file access list of its own, as an empty wrapper around picks.
   - c. File ids stored on the node and matched against the rows at run start.
   - d. An array of row ids on the node.
4. Where an agent's cap by Flow files is applied:
   - **a. Computed at run start, nothing stored; the same function answers the node lock and the editor's "asks vs gets".**
   - b. Computed when the node is saved and stored per node.
5. How the node lock is enforced:
   - **a. An allow-list: every change of a locked node is refused but its position, its connections and deleting it.**
   - b. A list of locked fields per node type.

## Decision Outcome

Chosen: **1a, 2a, 3a, 4a, 5a**.

### Flow files

- A flow has one list of rows, `GraphStorageFilePermission` (`graph.storage_file_permissions`; from a file, `storage_file.graph_permissions`). A file appears once per flow (`unique_graph_storage_file`).
- A row holds four actions in the bitmask `permissions`: the `rbac.models.enums.Permission` bits `LIST`, `READ`, `UPDATE`, `DELETE`. The UI shows them as List, View, Edit, Delete; the API sends the role action codes `list`, `read`, `update`, `delete`. A database check refuses any other bit. There is no deny on a row.
- A folder row covers everything inside it, now and later. Edit on a folder lets code change files there and add new ones.
- Flow files travel in the flow's save (`POST /api/graphs/{id}/save/`) as `storage_file_permissions: [{"storage_file": 12, "actions": ["list", "read"]}]`. Left out, the rows stay as they are; sent, the list is the whole list. Changing Flow files needs Edit on the flow, like any flow save.
- A row whose file the saver cannot view is never changed by a save. On read it shows `storage_file: null` with the file's name in `reference_names`. Its id in a payload is answered like an id that does not exist.
- A subflow uses its own Flow files.

### Code, File Extractor and Audio nodes

- The node picks rows of its flow's Flow files and gets exactly the row's actions. A File Extractor or Audio node gets View of a picked row and nothing else.
- A pick is the row, not a path: a node cannot pick a file inside a folder row unless that file has a row of its own.
- The pick fields are `graph_storage_file_permissions: [12, 15]` (storage file ids; a file is in a flow once, so the id names the row); on a Classification Decision Table node `pre_graph_storage_file_permissions` and `post_graph_storage_file_permissions`, one per code slot. A pick of a file that is not a row of the flow, or whose file the saver cannot view, is answered like an id that does not exist.
- Every run also has its own folder `sessions/<run id>/` with every action.
- `NODE_FILE_ACCESS_SLOTS` (`machine_file_access/flow_files.py`) is the one table of node models, their pick fields and the code each slot runs.

### Agent and task nodes

- Three places hold an agent's file access in a flow: the general surfaces it uses, the node's local surface, and the Flow files.
- What the agent gets = `(general surfaces ∪ local surface, deny wins) ∩ Flow files`, per file and per action. Where a surface entry and a row meet (one path covers the other), the narrower path gets the actions both allow; a deny of the surfaces stays in force. Examples:
  - Flow files give `rep.txt` View; the surfaces allow View, Edit, Delete on it → the agent may View `rep.txt`.
  - Flow files give `rep.txt` every action; no surface names it → the agent gets nothing on it.
  - The surface Finance allows View and Edit on `finance/` and denies View on `finance/hr/`; Flow files have `finance/2026/` with View → the agent gets View on `finance/2026/`, and the deny on `finance/hr/` stays.
- The cap is computed at run start (`capped_by_flow_files` in `machine_file_access/flow_cap.py`, called from `BaseNodePayloadService._build_surface_resources`) from the saved surfaces and rows. The file list the agent is told it may use is capped the same way. A run outside a flow (an agent's voice chat) is not capped.
- When the flow gives an agent less than its surfaces ask, the run goes on with what the flow gives. The editor shows it on the node.

### The delegation ceiling

`MachineFileAccessCeiling` decides what a person may hand a machine. It runs only at save, on the saver:

| Action | The saver must hold on the file or folder |
|---|---|
| List, View | View |
| Edit | Edit (and Create, on a folder) |
| Delete | Delete |

On a folder the saver needs the action on **everything inside it**, items they cannot see included, all or nothing. A machine must not reach a file hidden from the person who gave it.

What each save is judged on:

- **A cell of Flow files.** Ticking or unticking an action needs that action, whoever ticked it before. Removing a row needs every ticked action of the row. A cell the saver does not hold is frozen for them both ways.
- **A pick.** Picking is a grant: a new pick needs every action the node gets from the row (for a File Extractor or Audio node, View). A pick that stays needs nothing.
- **An agent or task node's surfaces.** Attaching or removing a general surface, or changing the local surface's file rows or storage tools, needs every action the node gets in this flow after the save, judged as one whole. A surface that gives nothing in this flow needs nothing.
- **The node lock.** A node is editable only by a person who holds all the file access it has now: its picked rows (code, File Extractor, Audio) or what it gets in the flow (agent, task). For anyone else the save refuses every change of the node except its `metadata` (the canvas position; on a Classification Decision Table also the explanations the editor shows, which no run reads), its connections (edges, and the routing fields of a Classification Decision Table) and deleting it (`NODE_FIELDS_FREE_OF_THE_LOCK` in `machine_file_access/node_lock.py`). The lock compares the node as it renders before and after the save, so a field added later is locked without anyone listing it. Rename is refused.
- **The lock reaches what a locked node runs on.** An agent or task node runs with its agent, with what each surface it lists or its own surface gives it (instructions, tools, knowledge), and sends what it works on to LLM configs. A Classification Decision Table sends what its code read to the LLM configs and System One configs its prompts run on. A person for whom such a node is locked may not change any of these objects (`NodeRunInputLock` in `machine_file_access/node_run_input_lock.py`; python tools in `tool_lock.py`):
  - **Agent definition** the agent or task node uses: every field but its description, metadata, group and default surfaces. Rename is refused.
  - **Stored surface** the agent or task node lists: its instructions, python tools, MCP tools and knowledge. Its name and group stay free; its file rows and owner agent keep their own checks. The node's own surface is part of the node, and the node lock judges it.
  - **Python tool** a locked machine allows: its name, description and variables, with or without storage; its code and venv libraries when it uses storage (see Python tools below). Labels stay free.
  - **MCP tool** a surface of the node allows (listed or its own): its transport, tool name, name, auth secret and timeouts. Labels stay free.
  - **Knowledge source** a surface of the node has (listed or its own): its name and description, which the agent is told as the knowledge tool's.
  - **LLM config** the node runs on: every field the run sends; its name, visibility, tags and context window stay free. An agent or task node runs on its agent's own and fallback config. A decision table runs on each prompt's own config, the config of a prompt's System One config, and its own default and fallback config.
  - **Custom model** such a config uses: its name and provider, by which LiteLLM routes the config's requests.
  - **System One config** a decision table prompt uses: its provider, model name, API key secret and LLM config. Its name stays free.
  - **Organization default**: which config is the default agent config, while an agent of the node uses the default, and which config is the default decision table config, while the table uses the default; on the AI Models page and in the quickstart apply alike. The default config itself is an LLM config the node runs on.

  The nodes counted are every node that runs on the object, nodes of flows in the recycle bin included. An agent or task node is judged on what it gets in its flow, a decision table on the rows it picked. A value sent as it is stored is no change. Deleting any of these objects is not judged. The refusal is the node lock's body, with a message naming the object only (for example `You can't change what this agent runs: a node that uses it has file access your role doesn't have.`); it never names the node or its flow, and names files only from surfaces the saver is shown. Not covered by this lock: an agent's realtime chat, a knowledge source's documents and search configs, and the code of a tool that does not use storage.
- Removing or unticking a row follows the cell rule only: a person who holds the row may remove it even when a node that picked it is locked for them through another row. The node only loses access.

Surfaces edited on the agent page keep their own checks; a flow only narrows what a surface gives. Every check runs under the organization-wide save lock (ADR-0012).

Refusals are `403 entity_permission_denied` with the body of ADR-0005 (`denied_entities` names the files the saver can view; `has_hidden_denied_entities` says whether others are affected). A refusal about an agent or task node names only what the surfaces the saver may see (and the node's own surface) give it; an action that comes only from a surface they may not see is told through `has_hidden_denied_entities` alone. The texts name the action that is missing, for example:

- `You can't give this flow Edit on the folder "reports/": your role lacks Edit on something inside it.`
- `You can't use "reports/" in this node: your role lacks Edit on it or on something inside it.`
- `You can't change this node: it uses files your role doesn't have full access to.`

A refusal of a Flow files change carries `attr: "storage_file_permissions"`.

### What the editor reads

`GET /api/graphs/{id}/storage-access-summary/` (View on the flow) gives, in a constant number of queries, what the editor cannot work out itself:

- per row: `actions`, `entity_actions_allowed` (the actions the reader holds on the row, a folder judged with everything inside it: this drives frozen cells and greyed picks) and `used_by` (the nodes that pick it, and the agent and task nodes whose surfaces ask for a path overlapping it);
- per node with file access: `is_file_access_locked`, and for an agent or task node `surface_file_requests` (per file or folder its surfaces ask for: `requested_actions` and `given_actions`).

It never counts or names what the reader cannot see: a row of a hidden file shows the file's name only, and is used only by the nodes that picked it. Surfaces the reader may not see (no Surfaces View, or an owner agent they cannot view) ask for nothing here, and what the flow gives is judged only on rows the reader can view.

### Copy, export, versions and the recycle bin

- **Copy of a flow**, and a **new flow from a version** (also from the recycle bin): each row keeps only the actions the copier holds; a row left with no action is dropped, and picks follow the rows that stay. The local surfaces of agent and task nodes are copied as they are: in the new flow the rows are already lowered to what the copier holds. What was dropped is returned in `warnings`: `{"type": "file_access_dropped", "path", "source", "actions", "message"}`, for example `Dropped view on 'reports/q1.csv' in the flow files — you do not hold it`. Files the copier cannot view are told together, without a name or a number: `Dropped actions on some files you don't have access to in the flow files`.
- **Copy of an agent on the agent page** (no flow): its surfaces keep only the flags the copier holds. A copy that would attach a shared surface giving actions the copier lacks is refused: `Can't copy: the surface "Finance" gives file access you don't hold.`
- **Export** carries no Flow files and no picks; import creates none.
- **A flow version** stores the flow's rows at the snapshot's top level (`storage_file_permissions`) and each node's picks, as ids and actions only. Reading a version shows each row's current path, a hidden file as `null` with its name, and leaves out rows and picks of files that no longer exist.
- **Restore of a version is a save of the flow by the restorer**: it is refused when it ticks or unticks a cell, removes a row, adds a pick or changes a locked node that the restorer may not. Rows of files the restorer cannot view stay exactly as they are now. A version without the top-level key leaves the rows as they are. Rows of files that no longer exist are dropped with a warning.
- **Moving a file to the recycle bin** deletes its rows in every flow, and the picks with them; a restored file comes back without them. A binned flow keeps its rows.

### Python tools

A Python tool that uses storage runs with the file access of every agent that allows it. Changing its code or its virtual environment's libraries needs the file actions of every agent and agent node that allows it on a surface (deny-mode rows do not count; hidden and binned agents are counted). Otherwise 403: `Can't edit 'CSV parser': it runs with file access you don't have`. Venv libraries: "Code that runs in this virtual environment has file access you don't have. You can rename it, but not change its libraries." Its name, description and variables (the arguments the model calls it with) are what the model is told about it: while a machine that allows it has file access the editor lacks, changing them is refused the same way, for a tool with or without storage, judged on the same machines as the code. Variables are compared as the run takes them: the arguments schema the model is told and the user inputs' defaults the code gets, so variables sent back in another shape are no change. Labels need nothing extra. The refusal names files only from surfaces the editor is shown, a realtime chat's included. The tool's detail and save responses carry two lock reasons, both with the 403 text above and judged as the save judges: `code_edit_locked_reason` for a tool that uses storage, so the editor shows its code read-only, and `model_facing_fields_locked_reason`, with or without storage, so the editor shows the name, description and variables read-only. The tool list carries neither.

### Policy size

- RustFS rejects a temporary policy over 4096 bytes (`STORAGE_TEMPORARY_POLICY_MAX_BYTES`). About 970 bytes are fixed; the compiler merges a file into a folder that covers it and adds no listing entry for a single file, so **about 40 single files** fit one credential. Folders are practically unlimited.
- The picks of one code slot, and the file rows of a local surface, that do not fit are refused **when saved**: `400 temporary_policy_too_large`, "Too many single files — grant their folder instead".
- An agent's credential combines several surfaces and the flow's cap. One that does not fit is refused **when the run starts** with the same message, never in the middle of a run.
- The credential compiler makes no decisions: list → List only, view → Get, edit → Put, delete → Delete, deny → explicit storage Deny. It refuses IAM wildcards and policy variables in paths.

### Consequences

- Good, because one list per flow says what the flow may touch, and nothing in the flow reaches more: a code node gets a row's actions, an agent gets only what both its surfaces and the Flow files give.
- Good, because every grant to a machine is judged by one rule, at save, on the person who makes it.
- Good, because the cap is computed at run start: a surface edited on the agent page reaches every flow at once, narrowed by each flow's rows, with no stored copy to recompute.
- Good, because the lock is an allow-list: a field added to a node later is locked without anyone listing it.
- Bad, because grants outlive the configurer's rights: the ceiling runs at save only.
- Bad, because a person can lose the ability to edit a tool they wrote once someone attaches it to an agent with wider file access; they can still copy the tool and edit the copy.
- Bad, because about 40 single files fit one credential; more need a folder.
- Accepted: files added later to a folder row are reached at once.
- Accepted: one file the person cannot see inside a folder freezes that row for them and locks the nodes that picked it.
- Accepted: code can ignore library checks and call Storage directly; the credential is the boundary. That is why there is no Create column: it could not be enforced.
- Accepted: an item rule that hides a file from a role does not hide it from a flow whose folder row covers it.
- Accepted: widening a row gives more to code the widener may never have read. The editor asks first and names the nodes that use the row.
- Accepted: code that may read a file can copy it elsewhere.

## Pros and Cons of the Options

### 1b. A new table for Flow files

- Bad, because it adds a table and a copy step for the same result: a flow's attached files already are one row per (flow, file), with the soft-delete fields a binned flow needs.

### 2b. Four yes/no columns

- Bad, because the cap and the lock would each make four comparisons where a bitmask needs one, and roles already store their actions as a bitmask.

### 3b. A file access list per node, kept as an empty wrapper around picks

- Bad, because it keeps a model with nothing of its own between a node and its rows: one more table that every reader and writer of picks must go through.

### 3c. File ids on the node, matched at run start

- Bad, because a row removed and added back would revive old picks nobody made again.

### 3d. An array of row ids on the node

- Bad, because the database cannot guarantee that a pick points at a row of the node's flow, or delete the pick with its row.

### 4b. The cap stored per node at save

- Bad, because every surface edit on the agent page would have to recompute every flow that uses the agent, and a missed recompute leaves access that nobody gives.

### 5b. A list of locked fields per node type

- Bad, because a field someone forgets to list is an open door.
