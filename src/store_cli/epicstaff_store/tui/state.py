"""What the terminal UI remembers between visits: conveniences only, never a secret.

- per plugin folder (its absolute path; `""` for none): the market and profile signed in with,
  the secret key's path, the paths of the built app, its lock and the SDK wheel when the person
  chose them, the package packed and verified last, the last validate's outcome, and
  the build uploaded from it with the version and the state it was last seen in (how watching
  its market check is resumed);
- the markets signed in to before, each with the e-mail used there, newest first;
- the plugin folders opened before, newest first;
- the secret key files used or made here, newest first (their paths, never their content).

Nothing else is written: never a password, a code, a token or a key's content, only the names in
`REMEMBERED` and the histories, and never a value that looks like a market credential.

Forgetting (`forget_folder`, `forget_key_file`, a None value in `remember`) changes this file
only: the folder, the key or the file a path names stays on disk.

The file is `terminal-ui.json` beside the market credentials (`$XDG_CONFIG_HOME/epicstaff-store/`,
`%APPDATA%\\epicstaff-store\\` on Windows), never in the plugin folder, where it could be packed
or committed. It is written `0600` through a temporary file renamed over it. A file that cannot be
read is treated as empty: it holds only conveniences.
"""

import json
import os
import secrets
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from epicstaff_store.cli.market_service.profiles import (
    SECRET_PATTERN,
    CredentialsError,
    credentials_path,
)

STATE_FILE_NAME = "terminal-ui.json"
FILE_VERSION = 1
MAX_STATE_FILE_BYTES = 1024 * 1024
MAX_VALUE_LENGTH = 4096
HISTORY_LIMIT = 20
REMEMBERED = frozenset(
    {
        "market",
        "profile",
        "key",
        "package_built",
        "validated",
        "uploaded_release",
        "uploaded_version",
        "uploaded_release_state",
        "spa_dir",
        "spa_lock",
        "sdk_wheel",
    }
)
NO_FOLDER = ""
MARKETS = "markets"
FOLDERS = "folder_history"
KEYS = "key_history"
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

    # --- per folder -------------------------------------------------------------------------------

    def values(self, folder: str | None) -> dict[str, str]:
        """What is remembered for `folder` (None: no plugin folder)."""
        entry = self._load()["folders"].get(folder or NO_FOLDER)
        return dict(entry) if isinstance(entry, dict) else {}

    def remember(self, folder: str | None, values: Mapping[str, Any]) -> None:
        """Keep the remembered names among `values` for `folder`; a None value forgets one."""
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
        self._save(document)

    # --- histories ----------------------------------------------------------------------------------

    def markets(self) -> list[dict[str, str]]:
        """The markets and accounts signed in to before, newest first: `url`, and `email` when
        known."""
        found = []
        for entry in self._load().get(MARKETS) or []:
            if isinstance(entry, dict) and _keepable(entry.get("url")):
                email = entry.get("email")
                found.append(
                    {"url": entry["url"], **({"email": email} if _keepable(email) else {})}
                )
        return found

    def remember_market(self, url: str, email: str | None) -> None:
        """Put the market and the e-mail signed in with there first in the history: one entry
        per market and e-mail, so several accounts at one market are all remembered."""
        if not _keepable(url):
            return
        document = self._load()
        entry = {"url": url, **({"email": email} if email and _keepable(email) else {})}
        others = [
            item
            for item in self.markets()
            if (item["url"], item.get("email")) != (entry["url"], entry.get("email"))
        ]
        document[MARKETS] = [entry, *others][:HISTORY_LIMIT]
        self._save(document)

    def folders(self) -> list[str]:
        """The plugin folders opened before, newest first."""
        return self._paths(FOLDERS)

    def remember_folder(self, path: str) -> None:
        self._remember_path(FOLDERS, path)

    def forget_folder(self, path: str) -> None:
        """Forget a plugin folder: out of the history, and what was remembered for it."""
        document = self._load()
        document[FOLDERS] = [item for item in self._paths(FOLDERS) if item != path]
        document["folders"].pop(path, None)
        self._save(document)

    def key_files(self) -> list[str]:
        """The secret key files used or made here, newest first."""
        return self._paths(KEYS)

    def remember_key_file(self, path: str) -> None:
        self._remember_path(KEYS, path)

    def forget_key_file(self, path: str) -> None:
        """Forget a key file: it is no longer offered."""
        document = self._load()
        document[KEYS] = [item for item in self._paths(KEYS) if item != path]
        self._save(document)

    # --- inside -----------------------------------------------------------------------------------

    def _paths(self, name: str) -> list[str]:
        return [path for path in self._load().get(name) or [] if _keepable(path)]

    def _remember_path(self, name: str, path: str) -> None:
        if not _keepable(path):
            return
        document = self._load()
        document[name] = [path, *(item for item in self._paths(name) if item != path)][
            :HISTORY_LIMIT
        ]
        self._save(document)

    def _save(self, document: dict[str, Any]) -> None:
        if self._path is None:
            return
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
