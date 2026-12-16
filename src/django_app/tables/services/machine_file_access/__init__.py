"""Machine file access: what code-running machines may do to an organization's files.

Every machine (an agent surface, a code node slot, a File Extractor or Audio node) owns
one file access list. Its storage credential is compiled from those lists and nothing
else:

- `compiler`: lists into the entries a credential grants (`MachineFileAccessCompiler`).
- `size`: the check that a list still fits in one credential.
- `ceiling`: the delegation ceiling, a machine gets only the file actions its configurer
  holds (`MachineFileAccessCeiling`).
- `flow_files`: a flow's Flow files rows, their action bitmask, and the node fields
  picking them (`NODE_FILE_ACCESS_SLOTS`).
- `flow_file_save`: saving a flow's whole list of Flow files with the flow
  (`FlowFileSave`).
- `flow_file_pick_save`: saving the picks of a flow's nodes with each node
  (`FlowFilePickSave`).
- `node_lists`: the node models owning a file access list, and what changes the code a
  nested PythonCode runs.
- `surface_rows`: the rows surfaces give agents: a surface's own rows and the surfaces
  a node attaches (a save, a copy or an import attaching one).
- `default_surfaces`: the rows an agent's realtime chat gets from its default and
  owned surfaces.
- `copying`: what a copy carries over, and what it drops for the response to warn about.
- `versions`: the file access a flow version keeps, and what restoring it or making a
  flow from it brings back.
- `tool_lock`: what changing a python tool's code or a venv's libraries requires: every
  file action of the machines that code runs with (`PythonToolCodeLock`).
- `rows`: reading rows, stored or about to be saved, and the storage tools surfaces
  allow, for all of the above.
- `errors`: the errors of this package.

Who is checked when no person acts: an import without entity permissions and a system
restore (a recycle-bin `RestoreService.restore` or a version restore called without a
user) are trusted system paths and hold everything. Every other path without a user (a
copy, a flow made from a version, a node serializer without a request) holds nothing:
it keeps no allowed flag and attaches no surface that grants one (fail closed).
"""
