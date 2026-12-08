"""The terminal UI that the bare `epicstaff-plugin` opens at a person's terminal.

Full-screen and keyboard-driven, like htop or lazygit: an octopus while a kept sign-in is
checked (`octopus`), signing in when there is none, then a menu of things (plugin folders, your
plugins on the market, signing keys, your account, the review queue) beside a work pane, a
popup for every question, and a key bar (`screens`, `main`, `views`, `popup`, `widgets`).

It runs the same commands as the command line, in this process (`epicstaff_plugin.cli.invoke`),
and reads their JSON results and progress events; it holds no business logic of its own. `:`
runs any command (`catalog`, read from `describe`). Following a build's market check and packing
then verifying run without a screen (`engine`).

Textual is an optional extra (`epicstaff-plugin[tui]`): only `app`, `screens`, `main`, `views`
and `widgets` import it, and only `launch` imports `app`, inside the function that opens the UI,
so a plugin backend never loads it. This module and `launch`, `catalog`, `engine`, `octopus`,
`state`, `detect`, `session` and `presenting` import no Textual at import time.
"""
