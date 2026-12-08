"""What the terminal UI remembers per plugin folder, so the next visit starts where this one left.

Per folder (its absolute path; `""` for none): the market and profile it signs in with, the
secret key's path, the built app's folder, the SDK wheel, the package packed last, the build
uploaded from it with the state it was last seen in (how its market check is resumed), and the
pending action being followed. Nothing else is written: never a password, a code, a token or a
key's content, only the names in `REMEMBERED`, and never a value that looks like a market
credential. A build chosen in My plugins is not kept: it is not this folder's upload.

The file is `terminal-ui.json` beside the market credentials (`$XDG_CONFIG_HOME/epicstaff-plugin/`,
`%APPDATA%\\epicstaff-plugin\\` on Windows), never in the plugin folder, where it could be packed
or committed. It is written `0600` through a temporary file renamed over it. A file that cannot be
read is treated as empty: it holds only conveniences.
"""

import json
import os
import secrets
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from epicstaff_plugin.cli.market_service.profiles import (
    SECRET_PATTERN,
    CredentialsError,
    credentials_path,
)

STATE_FILE_NAME = "terminal-ui.json"
FILE_VERSION = 1
MAX_STATE_FILE_BYTES = 1024 * 1024
MAX_VALUE_LENGTH = 4096
REMEMBERED = frozenset(
    {
        "market",
        "profile",
        "key",
        "spa_dir",
        "local_wheel",
        "package_built",
        "uploaded_release",
        "uploaded_release_state",
        "pending_action",
        "plugin",
    }
)
NO_FOLDER = ""
_PRIVATE_DIRECTORY_MODE = 0o700
_PRIVATE_FILE_MODE = 0o600


def state_path() -> Path | None:
    """Where the file is; None when this user has no configuration directory."""
    try:
        return credentials_path().parent / STATE_FILE_NAME
    except CredentialsError:
        return None


class StateFile:
    def __init__(self, path: Path | None):
        self._path = path

    def values(self, folder: str | None) -> dict[str, str]:
        """What is remembered for `folder` (None: no plugin folder)."""
        entry = self._load()["folders"].get(folder or NO_FOLDER)
        return dict(entry) if isinstance(entry, dict) else {}

    def remember(self, folder: str | None, values: Mapping[str, Any]) -> None:
        """Keep the remembered names among `values` for `folder`; a None value forgets one."""
        if self._path is None:
            return
        document = self._load()
        entry = dict(document["folders"].get(folder or NO_FOLDER) or {})
        for name, value in values.items():
            if name not in REMEMBERED:
                continue
            if value is None:
                entry.pop(name, None)
            elif _keepable(value):
                entry[name] = value
        document["folders"][folder or NO_FOLDER] = entry
        try:
            _write(self._path, document)
        except OSError:
            # A convenience: the UI goes on without it.
            return

    def _load(self) -> dict[str, Any]:
        empty: dict[str, Any] = {"version": FILE_VERSION, "folders": {}}
        if self._path is None:
            return empty
        try:
            with self._path.open("rb") as file:
                raw = file.read(MAX_STATE_FILE_BYTES + 1)
            document = json.loads(raw) if len(raw) <= MAX_STATE_FILE_BYTES else None
        except (OSError, ValueError):
            return empty
        if (
            not isinstance(document, dict)
            or document.get("version") != FILE_VERSION
            or not isinstance(document.get("folders"), dict)
        ):
            return empty
        return document


def _keepable(value: Any) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= MAX_VALUE_LENGTH
        and not SECRET_PATTERN.match(value.strip())
    )


def _write(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(mode=_PRIVATE_DIRECTORY_MODE, parents=True, exist_ok=True)
    temporary = path.parent / f".{path.name}.{secrets.token_hex(4)}.part"
    descriptor = os.open(
        temporary,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
        _PRIVATE_FILE_MODE,
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(document, stream, indent=2, sort_keys=True)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
