"""The terminal UI's task flows, as data: each step names an existing command and where its
arguments come from (`engine`). The commands do the work; a flow only orders them, carries one
step's result into the next, and remembers what the next visit needs (`state`).

The local step that builds the package is "Pack"; the market's own build and checks are
"Market check". Neither is ever called "build".
"""

from epicstaff_plugin.tui.engine import Flow

FLOWS: tuple[Flow, ...] = ()


def flow(key: str) -> Flow:
    for candidate in FLOWS:
        if candidate.key == key:
            return candidate
    raise KeyError(f"no flow {key}")
