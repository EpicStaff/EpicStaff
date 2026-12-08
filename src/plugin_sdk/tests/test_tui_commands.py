"""Every command the terminal UI runs by itself is one the parser has, with the options and the
argument names the UI uses: a renamed command or option fails here, not in a person's hands."""

import ast
from pathlib import Path

import pytest

pytest.importorskip("textual")

from epicstaff_plugin.tui import views  # noqa: E402
from epicstaff_plugin.tui.catalog import Catalog  # noqa: E402

TUI = Path(views.__file__).parent
CATALOG = Catalog.load()
PROGRAMS = {path.split()[0] for path in (command.path for command in CATALOG)}


def _command_lines():
    """(where, leading words, options) of each list literal in the UI that starts a command."""
    for source in sorted(TUI.glob("*.py")):
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.List) or not node.elts:
                continue
            words = [element.value if isinstance(element, ast.Constant) and isinstance(element.value, str) else None for element in node.elts]
            if words[0] not in PROGRAMS:
                continue
            leading = []
            for word in words:
                if word is None or word.startswith("-"):
                    break
                leading.append(word)
            options = [word for word in words if word is not None and word.startswith("--")]
            yield f"{source.name}:{node.lineno}", leading, options


def _argument_lookups():
    """(where, command path, argument name) of each `catalog.get("…").argument("…")` in the UI."""
    for source in sorted(TUI.glob("*.py")):
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "argument"):
                continue
            getter = node.func.value
            where = f"{source.name}:{node.lineno}"
            assert isinstance(getter, ast.Call), where
            named = getter.args[0]
            paths = [named.body, named.orelse] if isinstance(named, ast.IfExp) else [named]
            for path in paths:
                assert isinstance(path, ast.Constant), f"{where}: name the command literally"
                yield where, path.value, node.args[0].value


def _paths_under(prefix):
    return [command.path for command in CATALOG if command.path.startswith(prefix + " ") or command.path == prefix]


def test_every_command_the_ui_runs_is_in_the_parser_with_the_options_it_passes():
    lines = list(_command_lines())
    assert len(lines) > 30

    for where, leading, options in lines:
        command = CATALOG.command_of(leading)
        assert command is not None or _paths_under(" ".join(leading)), f"{where}: no command {' '.join(leading)}"
        if command is None:
            continue
        flags = {flag for argument in command.arguments for flag in argument.flags}
        assert set(options) <= flags, f"{where}: {command.path} has no {sorted(set(options) - flags)}"


def test_every_argument_the_ui_reads_choices_of_is_in_the_parser():
    for where, path, name in _argument_lookups():
        assert CATALOG.get(path).argument(name) is not None, f"{where}: {path} has no argument {name}"


def test_the_commands_the_ui_builds_from_its_tab_names_are_in_the_parser():
    for tab in views.RELEASE_TABS:
        CATALOG.get(f"market dev builds {tab.lower()}")
        CATALOG.get(f"market admin releases {tab.lower()}")
    for kind in ("dev", "admin"):
        for action in ("list", "create", "revoke"):
            CATALOG.get(f"market {kind} tokens {action}")
