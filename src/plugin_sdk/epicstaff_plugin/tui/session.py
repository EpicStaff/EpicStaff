"""What the terminal UI knows while it runs: the plugin folder, what it remembers for it, and the
home screen's checklist. No Textual here: the screens show what this computes.

What a flow knows (`known`) is, from weakest to strongest: what is remembered without a folder
(the market and profile signed in with), what `detect` finds in the folder, then what is
remembered for the folder. A step's result that names a remembered value updates both `known`
and the state file (`state`); choosing another folder starts again from that folder's values.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from epicstaff_plugin.cli.invoke import CommandResult, invoke
from epicstaff_plugin.cli.keys import read_secret_key
from epicstaff_plugin.cli.output import UsageError
from epicstaff_plugin.tui import detect
from epicstaff_plugin.tui.catalog import Catalog
from epicstaff_plugin.tui.engine import Flow, FlowRun, Runner
from epicstaff_plugin.tui.state import StateFile

FOLDER = "folder"
BUILT_PACKAGE = "package_built"
SIGNED_IN_ACROSS_FOLDERS = ("market", "profile")
"""Remembered without a folder too: signing in is not a folder's."""


@dataclass(frozen=True)
class Status:
    """The home screen's checklist, and the flow it points to."""

    market: str | None
    profile: str | None
    email: str | None
    role: str | None
    expires_at: str | None
    key: str | None
    key_registered: bool | None
    """None: not known (not signed in, no key, or the market could not say)."""
    folder: detect.PluginFolder | None
    next_flow: str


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
        self.folder = detect.plugin_folder(current)
        self.known: dict[str, Any] = {}
        self._load_known()

    # --- what is known ------------------------------------------------------------------------

    def flow_run(self, flow: Flow) -> FlowRun:
        return FlowRun(
            flow, self.catalog, self.known, runner=self.runner, on_remember=self.remember
        )

    def remember(self, values: Mapping[str, Any]) -> None:
        """A step's result named these values: keep them, and follow a new folder."""
        if FOLDER in values:
            folder = detect.plugin_folder(Path(os.path.expanduser(str(values[FOLDER]))))
            if folder is not None and folder != self.folder:
                self.folder = folder
                self._load_known()
                return
        self.state.remember(self._folder_key, values)
        across = {name: values[name] for name in SIGNED_IN_ACROSS_FOLDERS if name in values}
        if across and self.folder is not None:
            self.state.remember(None, across)
        if BUILT_PACKAGE in values and self.folder is not None:
            # The name packed now is taken: the next pack proposes a free one.
            self.known["package"] = str(detect.package_path(self.folder))

    def run(self, command_line: list[str]) -> CommandResult:
        return self.runner(command_line)

    @property
    def _folder_key(self) -> str | None:
        return str(self.folder.path) if self.folder is not None else None

    def _load_known(self) -> None:
        values: dict[str, Any] = dict(self.state.values(None))
        if self.folder is not None:
            values.update(detect.detected_values(self.folder, self.current))
            values.update(self.state.values(self._folder_key))
        values.setdefault("key_label", _machine_name())
        values.setdefault("key_prefix", str(Path.home() / "epicstaff-plugin-signing"))
        self.known.clear()
        self.known.update(values)

    # --- the checklist --------------------------------------------------------------------------

    def status(self, *, ask_market: bool = True) -> Status:
        """Who is signed in where, whether the signing key is registered there, and the plugin
        folder. `ask_market`: ask the market for the registered keys (the network)."""
        profile = self._signed_in_profile()
        if profile is not None:
            self.known.setdefault("market", profile["market"])
            self.known.setdefault("profile", profile["profile"])
            if profile.get("role"):
                self.known["role"] = profile["role"]
        key = self.known.get("key")
        key_registered = None
        if ask_market and profile is not None and isinstance(key, str):
            key_registered = self._key_registered(key)
        return Status(
            market=profile["market"] if profile else None,
            profile=profile["profile"] if profile else None,
            email=profile.get("email") if profile else None,
            role=profile.get("role") if profile else None,
            expires_at=profile.get("expires_at") if profile else None,
            key=key if isinstance(key, str) else None,
            key_registered=key_registered,
            folder=self.folder,
            next_flow=_next_flow(profile, key, key_registered, self.folder),
        )

    def _signed_in_profile(self) -> dict[str, Any] | None:
        """The kept profile the flows use: the one remembered, else the default market's
        default; None when none is kept."""
        result = self.runner(["market", "profiles"])
        if not result.ok:
            return None
        rows = kept_profiles(result.data)
        market, name = self.known.get("market"), self.known.get("profile")
        default_market = (
            result.data.get("default_market") if isinstance(result.data, dict) else None
        )
        for wanted in (
            lambda row: row["market"] == market and row["profile"] == name,
            lambda row: row["market"] == market and row["default"],
            lambda row: row["market"] == default_market and row["default"],
        ):
            found = next((row for row in rows if wanted(row)), None)
            if found is not None:
                return found
        return None

    def _key_registered(self, key: str) -> bool | None:
        try:
            key_id = read_secret_key(Path(os.path.expanduser(key))).public_key.display_id
        except UsageError:
            return None
        command = ["market", "dev", "keys", "list", "--all"]
        if self.known.get("market"):
            command += ["--market", str(self.known["market"])]
            if str(self.known["market"]).startswith("http://"):
                command.append("--allow-http")
        if self.known.get("profile"):
            command += ["--profile", str(self.known["profile"])]
        result = self.runner(command)
        rows = result.data.get("results") if result.ok and isinstance(result.data, dict) else None
        if not isinstance(rows, list):
            return None
        return any(
            isinstance(row, dict) and row.get("key_id") == key_id and row.get("state") != "revoked"
            for row in rows
        )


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
                    "kind": profile.get("kind"),
                    "expires_at": profile.get("expires_at"),
                    "default": profile.get("default") is True,
                }
            )
    return rows


def _next_flow(
    profile: Mapping[str, Any] | None,
    key: Any,
    key_registered: bool | None,
    folder: detect.PluginFolder | None,
) -> str:
    if profile is None:
        return "sign-in"
    if profile.get("role") == "admin":
        return "admin-review"
    if not key or key_registered is False:
        return "signing-key"
    return "publish" if folder is not None else "my-plugins"


def _machine_name() -> str:
    try:
        return os.uname().nodename.split(".")[0] or "this computer"
    except AttributeError:
        return os.environ.get("COMPUTERNAME", "this computer")
