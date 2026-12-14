"""What the terminal UI knows while it runs: who is signed in where, the plugin folder it works
on, and what it remembers between visits (`state`). No Textual here: the screens show this.

A command runs through `run`, which adds the signed-in market and profile to a market command
that names none, so every pane talks to the market the header shows.
"""

import json
import os
import re
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from epicstaff_store.cli.events import Listener
from epicstaff_store.cli.invoke import CommandResult, invoke
from epicstaff_store.cli.market_service.confirm import Person
from epicstaff_store.cli.market_service.profiles import (
    PROFILE_NAME_LENGTH,
    PROFILE_NAME_PATTERN,
    TOKEN_ENVIRONMENT_VARIABLE,
    CredentialsError,
    SignInNeededError,
    read_profiles,
    resolve_market,
    token_in_environment,
)
from epicstaff_store.cli.output import EXIT_SIGN_IN
from epicstaff_store.tui import detect
from epicstaff_store.tui.catalog import Catalog
from epicstaff_store.tui.engine import Runner, lookup
from epicstaff_store.tui.state import StateFile

ADMIN = "admin"
FROM_ENVIRONMENT = f"account from {TOKEN_ENVIRONMENT_VARIABLE}"
"""How the UI names a credential that comes from the environment."""
FALLBACK_PROFILE = "account"
"""The profile name for an e-mail whose local part has no letter or digit."""
SAMPLE = Path("plugin-samples") / "weather"
NOT_COPIED = frozenset({"node_modules", "dist", ".venv", "__pycache__", ".pytest_cache"})


@dataclass(frozen=True)
class Account:
    """A kept sign-in: the market, the profile it is kept as, and who it is."""

    market: str
    profile: str | None
    email: str | None
    role: str | None
    from_environment: bool = False
    """The credential is `EPICSTAFF_MARKET_TOKEN`'s, which every command sends whatever profile
    it names: who it is comes from the market (`whoami`), and switching account is off."""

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
        self.problem: str | None = None
        """Why the kept sign-ins cannot be read, when they cannot."""
        self.folder = detect.plugin_folder(current)
        if self.folder is not None:
            state.remember_folder(str(self.folder.path))
        else:
            remembered = next(iter(self.folders()), None)
            self.folder = remembered

    # --- signing in --------------------------------------------------------------------------

    def kept_accounts(self) -> list[dict[str, Any]]:
        """Every sign-in kept on this machine, one row each, an expired one marked `expired`.
        Read from the credentials file without changing it (`read_profiles`), not by running
        `market profiles`: commands run one at a time, and this is asked while one may run.

        Raises:
            CredentialsError: The file cannot be used (open to others, not this tool's).
        """
        return kept_profiles(_kept_document())

    def kept_account(self) -> Account | None:
        """The sign-in to work with, without asking the market. With `EPICSTAFF_MARKET_TOKEN`
        set, its credential (who it is, `check` asks). Otherwise the kept one this folder used
        last, else the one used last anywhere, else a remembered market's default profile, else
        the default market's; an expired one is passed over. None when there is none, or the
        credentials file cannot be used (`problem` says why)."""
        self.problem = None
        if token_in_environment():
            try:
                market = resolve_market(None)
            except (ValueError, CredentialsError) as error:
                self.problem = str(error)
                return None
            return Account(market, None, None, None, from_environment=True) if market else None
        try:
            document = _kept_document()
        except CredentialsError as error:
            self.problem = str(error)
            return None
        rows = [row for row in kept_profiles(document) if not row["expired"]]
        memories = [self.values(), self.state.values(None)]
        # (market, profile) to look for in turn; a None profile is the market's default.
        wanted = [(memory.get("market"), memory.get("profile")) for memory in memories]
        wanted += [(memory.get("market"), None) for memory in memories]
        wanted.append((lookup(document, "default_market"), None))
        for market, profile in wanted:
            for row in rows:
                if row["market"] != market:
                    continue
                if (row["profile"] == profile) if profile else row["default"]:
                    return account_of(row)
        return None

    def profile_for(self, market: str, email: str) -> str:
        """The profile a sign-in to `market` as `email` is kept under (`profile_name_for`)."""
        try:
            kept = self.kept_accounts()
        except CredentialsError:
            kept = []  # `market login` itself says why the file cannot be used.
        return profile_name_for(email, [row for row in kept if row["market"] == market])

    def check(self, account: Account) -> CommandResult:
        """Ask the market who the kept sign-in is (`market whoami`)."""
        return self.runner(["market", "whoami", *_market_options(account)])

    def signed_in(self, account: Account) -> None:
        """Work as `account` from now on, here and, next time, in this folder."""
        self.account = account
        chosen = {"market": account.market, "profile": account.profile}
        self.state.remember(None, chosen)
        self.remember(chosen)
        self.state.remember_market(account.market, account.email)

    def signed_out(self) -> None:
        self.account = None
        self.state.remember(None, {"profile": None})
        self.remember({"profile": None})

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
        if self.account.from_environment:
            # Every command sends EPICSTAFF_MARKET_TOKEN's credential: a profile changes nothing.
            return words if _names(words, "--market") else [*words, "--market", self.account.market]
        if _names(words, "--market"):
            return words
        if _names(words, "--profile"):
            # The person named a profile: theirs, at the signed-in market.
            return [*words, "--market", self.account.market]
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

    def forget_folder(self, folder: detect.PluginFolder) -> None:
        """Forget a plugin folder and what was remembered for it; the files stay. Forgetting
        the one worked on moves to the next one remembered, if any."""
        self.state.forget_folder(str(folder.path))
        if self.folder == folder:
            self.folder = next(iter(self.folders()), None)

    def forget(self, folder: detect.PluginFolder, name: str) -> None:
        """Forget one value remembered for `folder` (`state.REMEMBERED`). A signing key is
        forgotten as a key file too, so it is not offered again; its file stays."""
        value = self.values(folder).get(name)
        self.state.remember(str(folder.path), {name: None})
        if name == "key" and value:
            self.state.forget_key_file(value)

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
        name = self.folder.plugin_id if self.folder is not None else "epicstaff-store"
        return str(Path.home() / f"{name}-signing")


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
                    "expires_at": profile.get("expires_at"),
                    "expired": profile.get("expired") is True,
                    "default": profile.get("default") is True,
                }
            )
    return rows


def account_of(row: Mapping[str, Any]) -> Account:
    """The account a `kept_profiles` row keeps."""
    return Account(row["market"], row["profile"], row["email"], row["role"])


def profile_name_for(email: str, kept: Sequence[Mapping[str, Any]]) -> str:
    """The profile a sign-in as `email` is kept under, among the profiles `kept` at its market.

    The account's own profile when it has one, whatever its name (a `default` kept before
    stays `default`), so signing in again replaces only that account's sign-in. Otherwise the
    e-mail's local part as a profile name (`Admin.Ops@…` is `admin-ops`), with `-2`, `-3`… when
    another account holds that name.
    """
    wanted = email.strip().lower()
    for row in kept:
        if isinstance(row.get("email"), str) and row["email"].strip().lower() == wanted:
            return row["profile"]
    local = wanted.split("@", 1)[0]
    base = re.sub(r"[^a-z0-9_-]+", "-", local).strip("-_")[:PROFILE_NAME_LENGTH].strip("-_")
    if not base:
        base = FALLBACK_PROFILE
    taken = {row.get("profile") for row in kept}
    name, number = base, 2
    while name in taken:
        suffix = f"-{number}"
        name = base[: PROFILE_NAME_LENGTH - len(suffix)].rstrip("-_") + suffix
        number += 1
    assert PROFILE_NAME_PATTERN.match(name), name
    return name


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


def _kept_document() -> dict[str, Any]:
    """The credentials file as `read_profiles` lists it; empty when nothing usable is kept (an
    earlier tool's file, replaced by the next sign-in).

    Raises:
        CredentialsError: The file cannot be used for another reason.
    """
    try:
        return read_profiles()
    except SignInNeededError:
        return {}


def _names(words: Sequence[str], option: str) -> bool:
    return any(word == option or word.startswith(option + "=") for word in words)


def _market_options(account: Account) -> list[str]:
    options = ["--market", account.market]
    if account.profile:
        options += ["--profile", account.profile]
    return options
