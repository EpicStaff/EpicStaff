"""What the terminal UI knows while it runs: who is signed in where, the plugin folder it works
on, and what it remembers between visits (`state`). No Textual here: the screens show this.

A command runs through `run`, which adds the signed-in market and profile to a market command
that names none, so every pane talks to the market the header shows.
"""

import json
import os
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from epicstaff_plugin.cli.events import Listener
from epicstaff_plugin.cli.invoke import CommandResult, invoke
from epicstaff_plugin.cli.market_service.confirm import Person
from epicstaff_plugin.cli.market_service.profiles import market_origin
from epicstaff_plugin.cli.output import EXIT_SIGN_IN
from epicstaff_plugin.tui import detect
from epicstaff_plugin.tui.catalog import Catalog
from epicstaff_plugin.tui.engine import Runner, lookup
from epicstaff_plugin.tui.state import StateFile

ADMIN = "admin"
SAMPLE = Path("plugin-samples") / "weather"
NOT_COPIED = frozenset({"node_modules", "dist", ".venv", "__pycache__", ".pytest_cache"})


@dataclass(frozen=True)
class Account:
    """A kept sign-in: the market, the profile it is kept as, and who it is."""

    market: str
    profile: str | None
    email: str | None
    role: str | None

    @property
    def is_admin(self) -> bool:
        return self.role == ADMIN


class Session:
    def __init__(
        self,
        current: Path,
        state: StateFile,
        *,
        catalog: Catalog | None = None,
        runner: Runner = invoke,
    ):
        self.current = current
        self.state = state
        self.catalog = catalog or Catalog.load()
        self.runner = runner
        self.account: Account | None = None
        self.folder = detect.plugin_folder(current)
        if self.folder is not None:
            state.remember_folder(str(self.folder.path))
        else:
            remembered = next(iter(self.folders()), None)
            self.folder = remembered

    # --- signing in --------------------------------------------------------------------------

    def kept_account(self) -> Account | None:
        """The kept sign-in to work with, without asking the market: the one remembered last,
        else the default market's default profile."""
        result = self.runner(["market", "profiles"])
        if not result.ok:
            return None
        rows = kept_profiles(result.data)
        remembered = self.state.values(None)
        market, profile = remembered.get("market"), remembered.get("profile")
        default_market = lookup(result.data, "default_market")
        for wanted in (
            lambda row: row["market"] == market and row["profile"] == profile,
            lambda row: row["market"] == market and row["default"],
            lambda row: row["market"] == default_market and row["default"],
        ):
            found = next((row for row in rows if wanted(row)), None)
            if found is not None:
                return Account(found["market"], found["profile"], found["email"], found["role"])
        return None

    def check(self, account: Account) -> CommandResult:
        """Ask the market who the kept sign-in is (`market whoami`)."""
        return self.runner(["market", "whoami", *_market_options(account)])

    def signed_in(self, account: Account) -> None:
        self.account = account
        self.state.remember(None, {"market": account.market, "profile": account.profile})
        self.state.remember_market(account.market, account.email)

    def signed_out(self) -> None:
        self.account = None
        self.state.remember(None, {"profile": None})

    @staticmethod
    def needs_sign_in(result: CommandResult) -> bool:
        return result.exit_code == EXIT_SIGN_IN

    # --- running commands --------------------------------------------------------------------

    def run(
        self,
        command_line: Sequence[str],
        *,
        person: Person | None = None,
        listener: Listener | None = None,
    ) -> CommandResult:
        return self.runner(self.with_market(command_line), person=person, listener=listener)

    def with_market(self, command_line: Sequence[str]) -> list[str]:
        """The command line, with the signed-in market and profile when it is a market command
        that names no market itself."""
        words = list(command_line)
        command = self.catalog.command_of(words)
        if self.account is None or command is None or not command.takes_market:
            return words
        if "--market" in words or any(word.startswith("--market=") for word in words):
            return words
        return [*words, *_market_options(self.account)]

    # --- plugin folders ----------------------------------------------------------------------

    def folders(self) -> list[detect.PluginFolder]:
        """The plugin folders known: opened before, newest first; gone ones left out."""
        found = []
        for path in self.state.folders():
            folder = detect.plugin_folder(Path(path))
            if folder is not None and folder not in found:
                found.append(folder)
        return found

    def open_folder(self, path: str) -> detect.PluginFolder | None:
        """Work on the plugin at `path`; None when it holds no manifest."""
        folder = detect.plugin_folder(Path(os.path.expanduser(path)))
        if folder is not None:
            self.folder = folder
            self.state.remember_folder(str(folder.path))
        return folder

    def values(self, folder: detect.PluginFolder | None = None) -> dict[str, str]:
        """What is remembered for a folder (the current one by default)."""
        chosen = folder or self.folder
        return self.state.values(str(chosen.path)) if chosen is not None else {}

    def remember(self, values: Mapping[str, Any]) -> None:
        """Keep values for the current folder (`state.REMEMBERED`)."""
        if self.folder is not None:
            self.state.remember(str(self.folder.path), values)

    def key_files(self) -> list[str]:
        """The secret key files known: remembered for the folder, then made or used here."""
        remembered = self.values().get("key")
        found = [remembered] if remembered else []
        found += [path for path in self.state.key_files() if path not in found]
        return [path for path in found if Path(os.path.expanduser(path)).is_file()]

    def key_prefix(self) -> str:
        """Where keygen writes a new key by default: the home folder, outside any source."""
        name = self.folder.plugin_id if self.folder is not None else "epicstaff-plugin"
        return str(Path.home() / f"{name}-signing")


def market_address(text: str) -> str:
    """The market origin a person typed: `localhost:8090` is `http://localhost:8090`,
    `market.example.com` is `https://market.example.com`.

    Raises:
        ValueError: It is not a market address (the message says why).
    """
    return market_origin(text.strip())


def kept_profiles(data: Any) -> list[dict[str, Any]]:
    """`market profiles`'s markets and profiles as one row per profile."""
    rows = []
    markets = data.get("markets") if isinstance(data, dict) else None
    for market in markets if isinstance(markets, list) else []:
        if not isinstance(market, dict):
            continue
        for profile in market.get("profiles") or []:
            if not isinstance(profile, dict):
                continue
            account = profile.get("account") if isinstance(profile.get("account"), dict) else {}
            rows.append(
                {
                    "market": market.get("origin"),
                    "profile": profile.get("name"),
                    "email": account.get("email"),
                    "role": account.get("role"),
                    "default": profile.get("default") is True,
                }
            )
    return rows


def find_sample(*starts: Path) -> Path | None:
    """The weather sample of an EpicStaff checkout above one of `starts`; None when none is."""
    for start in starts:
        for folder in (start.resolve(), *start.resolve().parents):
            candidate = folder / SAMPLE
            if (candidate / detect.MANIFEST).is_file():
                return candidate
    return None


def new_plugin(sample: Path, target: Path, plugin_id: str) -> detect.PluginFolder:
    """Copy the sample to `target` (which must not exist) as plugin `plugin_id`, version 0.1.0:
    its manifest gets the new id; everything else is the sample's, to rename as you go.

    Raises:
        ValueError: `target` exists, or the copy has no readable manifest.
    """
    if target.exists():
        raise ValueError(f"{target} exists: choose a new folder")
    shutil.copytree(sample, target, ignore=shutil.ignore_patterns(*NOT_COPIED))
    manifest_path = target / detect.MANIFEST
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["id"] = plugin_id
    manifest["version"] = "0.1.0"
    manifest_path.write_text(json.dumps(manifest, indent=4) + "\n", encoding="utf-8")
    folder = detect.plugin_folder(target)
    if folder is None:
        raise ValueError(f"{target} has no readable manifest")
    return folder


def _market_options(account: Account) -> list[str]:
    options = ["--market", account.market]
    if account.profile:
        options += ["--profile", account.profile]
    return options
