"""Machine file access: what code-running machines may do to an organization's files.

Every machine (an agent surface, a code node slot, a File Extractor or Audio node) owns
one file access list. Its storage credential is compiled from those lists and nothing
else:

- `compiler`: lists into the entries a credential grants (`MachineFileAccessCompiler`).
- `size`: the check that a list still fits in one credential.
- `ceiling`: the delegation ceiling, a machine gets only the file actions its configurer
  holds (`MachineFileAccessCeiling`).
- `lists`: every write of a list, checked against the ceiling: node saves, surface
  saves and copies.
- `errors`: the errors of this package.
"""
