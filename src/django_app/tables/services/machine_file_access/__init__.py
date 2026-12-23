"""Machine file access: what code-running machines may do to an organization's files.

A flow holds its Flow files: rows of storage files and folders, each with the actions the
flow may use. Only an allowed action gives anything. A code node slot, a File Extractor
or an Audio node picks rows of its flow and gets the flow's resolved Flow files at and
under them (a File Extractor or Audio node View alone). An agent or task node gets what
its surfaces give it where its flow's Flow files allow too; an agent outside a flow gets
what its surfaces give. One module resolves all of it, and a machine's storage credential
is the entries of that result and nothing else:

- `file_access_resolution`: rows resolved per item and action (nearest row decides, only
  allow gives), merged across surfaces, intersected with a flow, narrowed to picks, and
  turned into the entries a credential grants (`to_entries`).
- `file_access_entries`: the shapes the resolver reads and writes: a row
  (`FileAccessRow`), the entries of one credential and their key (`CompiledFileAccess`),
  how a path is written as an entry (`entry_path`), and which paths a credential may
  grant (`is_normalized_path`).
- `size`: the check that a list's resolved entries still fit in one credential.
- `ceiling`: the delegation ceiling, a machine gets only the file actions its configurer
  holds (`MachineFileAccessCeiling`).
- `flow_files`: a flow's Flow files rows, their action bitmask, the node fields
  picking them (`NODE_FILE_ACCESS_SLOTS`), and a run's read of them (`FlowFilesOfRun`).
- `flow_file_save`: saving a flow's whole list of Flow files with the flow
  (`FlowFileSave`).
- `flow_file_pick_save`: saving the picks of a flow's nodes with each node
  (`FlowFilePickSave`).
- `flow_file_access_summary`, `flow_file_access_preview`: what the flow editor is told of
  a saved flow's file access, and of what an unsaved Flow files list would change, each
  computed on everything and told only as one reader may see it; `flow_node_file_access`
  holds the per-node reading both share.
- `node_lock`: a node is read-only, but for its position and connections, for a person
  who lacks an action of the file access it has (`NodeFileAccessLock`).
- `node_run_input_lock`: the node lock beyond the node: what a node runs on through its agent
  definition, the stored surfaces it lists, its LLM configs and their models
  (`NodeRunInputLock`).
- `surface_rows`: the rows surfaces give agents: a surface's own rows, the surfaces a
  copy or an import attaches, and a node save judged on what the node newly gets in its
  flow and on the denies its surfaces give up.
- `default_surfaces`: the rows an agent's realtime chat gets from its default and
  owned surfaces.
- `copying`: what a copy carries over, and what it drops for the response to warn about.
- `versions`: the file access a flow version keeps, and what restoring it or making a
  flow from it brings back.
- `tool_lock`: what changing a python tool's code or a venv's libraries requires: every
  file action of the machines that code runs with (`PythonToolCodeLock`), and what
  changes the code a nested PythonCode runs (`PYTHON_CODE_STEERING_FIELDS`).
- `rows`: reading rows, stored or about to be saved, and the storage tools surfaces
  allow, for all of the above.
- `errors`: the errors of this package.

Who is checked when no person acts: an import without entity permissions and a system
restore (a recycle-bin `RestoreService.restore` or a version restore called without a
user) are trusted system paths and hold everything. Every other path without a user (a
copy, a flow made from a version, a node serializer without a request) holds nothing:
it keeps no allowed flag and attaches no surface that grants one (fail closed).
"""
