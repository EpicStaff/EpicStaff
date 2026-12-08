"""The terminal UI that the bare `epicstaff-plugin` opens at a person's terminal.

It runs the same commands as the command line, in this process (`epicstaff_plugin.cli.invoke`),
and reads their JSON results and progress events; it holds no business logic of its own. Its
task flows (sign in, set up a signing key, publish a version, ...) are data (`flows`), run by an
engine that needs no screen (`engine`); every other command is reached from a screen built from
`describe` (`catalog`).

Textual is an optional extra (`epicstaff-plugin[tui]`): only `app` and `screens` import it, and
nothing outside this package imports them, so a plugin backend never loads it. This module and
`launch`, `catalog`, `engine`, `flows`, `state`, `detect` and `status` import no Textual.
"""
