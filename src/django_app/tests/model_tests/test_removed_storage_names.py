"""No name of the node-list approach to file access is left: flows hold Flow files, nodes pick rows.

Nor are the node storage flags of the released flow attachments, whose columns are gone.
Only migrations, and the tests that build the database states before them, keep the
names. Each name below is assembled from parts, so this file does not name it itself.
"""

import os
import re
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[3]
FRONTEND_SOURCE = SOURCE.parent / "frontend" / "src"

_REMOVED_NAMES = re.compile(
    "|".join(
        [
            "NodeStorage" + "Access(?:List|Item)",
            "storage_" + "access_list",
            "storage" + "AccessList",
            "_MACHINE" + "_SLOTS",
            "NodeFile" + "AccessField",
            "FlowStorage" + "AccessSummaryDialog",
            "fileAccess" + "LockedReason",
            # The node storage flags and their models and service.
            "storage" + "_grant_",
            "StorageGrant" + "Fields",
            r"services\.storage" + "_grants",
            # The module of node lists, by path, import or name in a docstring. A flow's
            # `<type>_node_list` collections are another thing and keep their names.
            r"(?:[./`]|\bimport )node" + r"_lists\b",
        ]
    )
)
_SOURCE_SUFFIXES = {".py", ".ts", ".html", ".scss", ".md", ".json", ".yaml", ".yml"}
_SKIPPED_DIRECTORIES = {
    "migrations",
    # Migration tests build the states before the migrations, by their columns' names.
    "migration_tests",
    "node_modules",
    "__pycache__",
    "staticfiles",
    "media",
}


def _source_files(root: Path):
    """Every source file under `root`; hidden directories and virtual environments are never entered."""
    for directory, subdirectories, names in os.walk(root):
        subdirectories[:] = [
            name
            for name in subdirectories
            if name not in _SKIPPED_DIRECTORIES
            and not name.startswith(".")
            and not Path(directory, name, "pyvenv.cfg").exists()
        ]
        yield from (
            Path(directory, name) for name in names if Path(name).suffix in _SOURCE_SUFFIXES
        )


@pytest.mark.parametrize("root", [SOURCE, FRONTEND_SOURCE], ids=["src", "frontend-src"])
def test_no_code_names_the_node_list_approach(root):
    if not root.is_dir():
        pytest.skip(f"{root} is not in this checkout (the test container mounts only src)")
    found = []
    for path in _source_files(root):
        relative_path = path.relative_to(root.parent).as_posix()
        if _REMOVED_NAMES.search(f"/{relative_path}"):
            found.append(relative_path)
        text = path.read_text(encoding="utf-8", errors="replace")
        found.extend(
            f"{relative_path}:{number}"
            for number, line in enumerate(text.splitlines(), start=1)
            if _REMOVED_NAMES.search(line)
        )

    assert not found, found
