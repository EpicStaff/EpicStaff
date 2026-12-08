"""Market credentials kept on this machine: version 2 of the credentials file, with profiles.

A market service gives three kinds of bearer credential, told apart by their prefix:

- a CLI session (`esm_cs_...`): `epicstaff-plugin market login` signs a person in with their
  e-mail, password and code; it lasts hours and is never refreshed;
- a developer API token (`esm_dt_...`) and an admin API token (`esm_at_...`): created in the
  console or with `market dev tokens create` / `market admin tokens create`, with scopes.

The file keeps any number of them, per market origin and per profile name:

    {"version": 2, "default_market": "<origin>" | null,
     "markets": {"<origin>": {"default_profile": "<name>",
                              "profiles": {"<name>": {"kind", "secret", "account": {"id", "email",
                                                      "role"}, "label", "expires_at",
                                                      "saved_at"}}}}}

It is `$XDG_CONFIG_HOME/epicstaff-plugin/market-credentials.json` (default `~/.config/...`), or
`%APPDATA%\\epicstaff-plugin\\market-credentials.json` on Windows. Its directory is made `0700`
and the file is written `0600`, through a temporary file renamed over it, and opened with
`O_NOFOLLOW`. On Linux and macOS a file another user may read or write, or that is not yours, is
refused, as ssh refuses such a key. There is no OS keyring: its back ends are unreliable on
headless Linux and in CI.

A version 1 file (one developer token per origin) is refused for use, and replaced by the next
`market login`. A CLI session past its `expires_at` is dropped when the file is read.

Which credential a command uses, first match wins: `EPICSTAFF_MARKET_TOKEN` (any kind, never
written anywhere), then the profile `--profile` names, then `EPICSTAFF_MARKET_PROFILE`, then the
market's default profile. Which market: `--market`, then `EPICSTAFF_MARKET_URL`, then the file's
`default_market`.

A secret is held in a `Secret`, whose `repr` and `str` hide it; no message of this module
includes it.
"""

import json
import os
import re
import secrets
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

TOKEN_ENVIRONMENT_VARIABLE = "EPICSTAFF_MARKET_TOKEN"
MARKET_ENVIRONMENT_VARIABLE = "EPICSTAFF_MARKET_URL"
PROFILE_ENVIRONMENT_VARIABLE = "EPICSTAFF_MARKET_PROFILE"
CLI_SESSION = "cli_session"
DEVELOPER_TOKEN = "developer_token"
ADMIN_TOKEN = "admin_token"
SECRET_PREFIXES = {"esm_cs_": CLI_SESSION, "esm_dt_": DEVELOPER_TOKEN, "esm_at_": ADMIN_TOKEN}
"""Every bearer prefix the market issues, and the credential kind it names."""
# The market issues a prefix and 43 base64url characters (256 bits); a little room either way
# keeps a later length readable.
SECRET_PATTERN = re.compile(r"^esm_(?:cs|dt|at)_[A-Za-z0-9_-]{32,128}$")
PROFILE_NAME_LENGTH = 32
"""The longest profile name."""
PROFILE_NAME_PATTERN = re.compile(rf"^[a-z0-9][a-z0-9_-]{{0,{PROFILE_NAME_LENGTH - 1}}}$")
DEFAULT_PROFILE_NAME = "default"
FILE_VERSION = 2
CREDENTIALS_DIRECTORY_NAME = "epicstaff-plugin"
CREDENTIALS_FILE_NAME = "market-credentials.json"
MAX_CREDENTIALS_FILE_BYTES = 1024 * 1024
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
"""Loopback hosts: a market here is on this machine and may be spoken to over plain http."""
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_DEFAULT_PORTS = {"https": 443, "http": 80}
_HOST_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?$")
_PRIVATE_DIRECTORY_MODE = 0o700
_PRIVATE_FILE_MODE = 0o600
_PROFILE_TEXT_FIELDS = ("kind", "secret", "saved_at")


class CredentialsError(Exception):
    """The stored credentials cannot be used: unreadable, open to others, or not this tool's."""


class SignInNeededError(CredentialsError):
    """Nothing usable is kept: the profile asked for is not (never stored, forgotten, or its
    session expired), or the file is from an earlier version of this tool."""


class Secret:
    """A bearer credential. Its `repr` and `str` never show it; `reveal` does, for the header."""

    __slots__ = ("_value",)

    def __init__(self, value: str):
        self._value = value

    def reveal(self) -> str:
        return self._value

    @property
    def kind(self) -> str:
        return SECRET_PREFIXES[self._value[:7]]

    def __repr__(self) -> str:
        return "Secret(<redacted>)"

    __str__ = __repr__


@dataclass(frozen=True)
class Profile:
    """A credential kept for one market under one name."""

    name: str
    kind: str
    secret: Secret
    account_id: str | None
    email: str | None
    role: str | None
    label: str | None
    expires_at: str | None
    saved_at: str

    @property
    def is_session(self) -> bool:
        return self.kind == CLI_SESSION

    def public(self, *, default: bool) -> dict[str, Any]:
        """What `market profiles` shows: everything but the secret."""
        return {
            "name": self.name,
            "kind": self.kind,
            "account": {"id": self.account_id, "email": self.email, "role": self.role},
            "label": self.label,
            "expires_at": self.expires_at,
            "saved_at": self.saved_at,
            "default": default,
        }


@dataclass(frozen=True)
class FoundCredential:
    """The credential a command sends, and where it came from."""

    secret: Secret
    profile: Profile | None
    """None when it came from `EPICSTAFF_MARKET_TOKEN`."""

    @property
    def kind(self) -> str:
        return self.secret.kind

    @property
    def is_session(self) -> bool:
        return self.kind == CLI_SESSION


def market_origin(url: str) -> str:
    """Return the origin a market URL names, as credentials are stored under it.

    The scheme and host are lower-cased and a default port is dropped:
    `HTTPS://Market.Example.com:443/` is `https://market.example.com`. `https://` is accepted
    for any host; `http://` only for a loopback host (`localhost`, `127.0.0.1`, `[::1]`), a
    market on this machine. An address without a scheme is `http://` for a loopback host and
    `https://` for any other: `localhost:8090` is `http://localhost:8090`. Spaces around the
    address are ignored.

    Raises:
        ValueError: The URL is not a market origin in that form.
    """
    url = url.strip()
    if any(character.isspace() for character in url):
        raise ValueError("the market address must not contain spaces")
    if url and not _SCHEME.match(url):
        url = f"{_default_scheme(url)}://{url}"
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise ValueError("the market address is not a URL") from None
    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS:
        raise ValueError("the market address must start with https://")
    if parts.username is not None or parts.password is not None:
        raise ValueError("the market address must not carry a user name or password")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ValueError(
            "the market address is its origin alone, such as https://market.example.com"
        )
    host = parts.hostname or ""
    if host not in LOCAL_HOSTS and not _HOST_PATTERN.match(host):
        raise ValueError(
            "the market address needs a host name of ASCII letters, digits, '.' and '-'"
        )
    if scheme == "http" and host not in LOCAL_HOSTS:
        raise ValueError(
            "plain http:// is refused for a market on another machine; use https://. Only "
            "localhost, 127.0.0.1 and [::1] are spoken to over http"
        )
    shown_host = f"[{host}]" if ":" in host else host
    shown_port = "" if port is None or port == _DEFAULT_PORTS[scheme] else f":{port}"
    return f"{scheme}://{shown_host}{shown_port}"


def _default_scheme(address: str) -> str:
    """The scheme of an address typed without one: http for a loopback host, else https."""
    try:
        host = urlsplit(f"//{address}").hostname or ""
    except ValueError:
        return "https"
    return "http" if host in LOCAL_HOSTS else "https"


def parse_secret(text: str) -> Secret:
    """Read a CLI session or API token as pasted, spaces around it ignored.

    Raises:
        ValueError: It is none of the market's bearer credentials. The message does not repeat it.
    """
    value = text.strip()
    if not SECRET_PATTERN.match(value):
        raise ValueError(
            "this is not a market credential: a developer token starts with esm_dt_, an admin "
            "token with esm_at_ and a CLI session with esm_cs_"
        )
    return Secret(value)


def profile_name(text: str) -> str:
    """Check a profile name: 1-32 lower-case letters, digits, '-' and '_'.

    Raises:
        ValueError: It is not one.
    """
    if not PROFILE_NAME_PATTERN.match(text):
        raise ValueError(
            "a profile name is 1-32 lower-case letters, digits, '-' and '_', starting with a "
            "letter or digit"
        )
    return text


def credentials_path(environment: Mapping[str, str] | None = None) -> Path:
    """Return where the credentials file is, for this user."""
    environment = os.environ if environment is None else environment
    if os.name == "nt":
        base = environment.get("APPDATA")
        if not base:
            raise CredentialsError("APPDATA is not set, so there is nowhere to keep credentials")
        return Path(base) / CREDENTIALS_DIRECTORY_NAME / CREDENTIALS_FILE_NAME
    configured = environment.get("XDG_CONFIG_HOME", "")
    # The XDG specification ignores a relative path.
    base_path = Path(configured) if os.path.isabs(configured) else Path.home() / ".config"
    return base_path / CREDENTIALS_DIRECTORY_NAME / CREDENTIALS_FILE_NAME


def resolve_market(flag: str | None) -> str | None:
    """The market a command talks to: `--market`, `EPICSTAFF_MARKET_URL`, then the default.

    Raises:
        ValueError: The address given is not a market origin.
        CredentialsError: The file cannot be used.
    """
    if flag:
        return market_origin(flag)
    from_environment = os.environ.get(MARKET_ENVIRONMENT_VARIABLE, "")
    if from_environment:
        try:
            return market_origin(from_environment)
        except ValueError as error:
            raise ValueError(f"{MARKET_ENVIRONMENT_VARIABLE}: {error}") from None
    default = _load(credentials_path(), replace_old=True).get("default_market")
    return default if isinstance(default, str) else None


def chosen_profile_name(flag: str | None) -> str | None:
    """The profile name `--profile` or `EPICSTAFF_MARKET_PROFILE` names, if any."""
    if flag:
        return flag
    from_environment = os.environ.get(PROFILE_ENVIRONMENT_VARIABLE, "")
    if from_environment:
        try:
            return profile_name(from_environment)
        except ValueError as error:
            raise CredentialsError(f"{PROFILE_ENVIRONMENT_VARIABLE}: {error}") from None
    return None


def token_in_environment() -> bool:
    return bool(os.environ.get(TOKEN_ENVIRONMENT_VARIABLE))


def find_credential(origin: str, profile: str | None) -> FoundCredential | None:
    """Return the credential to send to `origin`, or None when none is kept for it.

    Raises:
        CredentialsError: The environment variable holds no credential, the profile named does
            not exist, or the file cannot be used.
    """
    from_environment = os.environ.get(TOKEN_ENVIRONMENT_VARIABLE, "")
    if from_environment:
        try:
            return FoundCredential(parse_secret(from_environment), None)
        except ValueError as error:
            raise CredentialsError(f"{TOKEN_ENVIRONMENT_VARIABLE}: {error}") from None
    found = kept_profile(origin, profile)
    return FoundCredential(found.secret, found) if found is not None else None


def kept_profile(origin: str, profile: str | None) -> Profile | None:
    """Return the profile kept in the file for `origin`: the one `--profile` or
    `EPICSTAFF_MARKET_PROFILE` names, else the market's default; None when none is kept.
    `EPICSTAFF_MARKET_TOKEN` is not looked at: `market logout` ends what the file keeps.

    Raises:
        CredentialsError: The profile named does not exist, or the file cannot be used.
    """
    document = _load(credentials_path())
    market = document["markets"].get(origin, {"default_profile": None, "profiles": {}})
    chosen = chosen_profile_name(profile)
    name = chosen or market.get("default_profile")
    entry = market["profiles"].get(name) if isinstance(name, str) else None
    if entry is None:
        if chosen is not None:
            raise SignInNeededError(
                f"no profile {chosen} is kept for {origin} (it may have expired): log in with "
                f"`epicstaff-plugin market login --market {origin} --profile {chosen}`"
            )
        return None
    return _profile(name, entry)


def store_profile(origin: str, profile: Profile, *, make_default: bool) -> Path:
    """Keep `profile` for `origin`, replacing one of the same name. Returns the file's path.

    The first profile of a market becomes its default, and the first market the file's default;
    `make_default` makes both so.

    Raises:
        CredentialsError: The file or its directory cannot be used or written.
    """
    path = credentials_path()
    document = _load(path, replace_old=True)
    market = document["markets"].setdefault(origin, {"default_profile": None, "profiles": {}})
    market["profiles"][profile.name] = {
        "kind": profile.kind,
        "secret": profile.secret.reveal(),
        "account": {"id": profile.account_id, "email": profile.email, "role": profile.role},
        "label": profile.label,
        "expires_at": profile.expires_at,
        "saved_at": profile.saved_at,
    }
    if make_default or market.get("default_profile") not in market["profiles"]:
        market["default_profile"] = profile.name
    if make_default or document.get("default_market") not in document["markets"]:
        document["default_market"] = origin
    _write(path, document)
    return path


def forget_profile(origin: str, name: str) -> Profile | None:
    """Remove one profile kept for `origin`. Returns it, or None when there was none.

    Raises:
        CredentialsError: The file cannot be used or written.
    """
    path = credentials_path()
    document = _load(path)
    market = document["markets"].get(origin)
    if market is None or name not in market["profiles"]:
        return None
    removed = _profile(name, market["profiles"].pop(name))
    if not market["profiles"]:
        del document["markets"][origin]
    elif market.get("default_profile") == name:
        market["default_profile"] = min(market["profiles"])
    if document.get("default_market") not in document["markets"]:
        document["default_market"] = next(iter(sorted(document["markets"])), None)
    _write(path, document)
    return removed


def market_profiles(origin: str) -> list[Profile]:
    """Every profile kept for `origin`, by name.

    Raises:
        CredentialsError: The file cannot be used.
    """
    market = _load(credentials_path())["markets"].get(origin)
    if market is None:
        return []
    return [_profile(name, entry) for name, entry in sorted(market["profiles"].items())]


def list_profiles() -> dict[str, Any]:
    """Every market and profile kept, without the secrets, as `market profiles` shows them.

    Raises:
        CredentialsError: The file cannot be used.
    """
    path = credentials_path()
    return _listing(path, _load(path), mark_expired=False)


def read_profiles() -> dict[str, Any]:
    """`list_profiles`, read only: a CLI session that expired is listed, marked `expired`, and
    the file is never written, so a reader racing a command that writes it changes nothing.
    For the terminal UI, which offers to sign in again with an expired one.

    Raises:
        CredentialsError: The file cannot be used.
    """
    path = credentials_path()
    return _listing(path, _load(path, prune=False), mark_expired=True)


def _listing(path: Path, document: dict[str, Any], *, mark_expired: bool) -> dict[str, Any]:
    now = datetime.now(UTC)
    markets = []
    for origin, market in sorted(document["markets"].items()):
        default = market.get("default_profile")
        profiles = []
        for name, entry in sorted(market["profiles"].items()):
            shown = _profile(name, entry).public(default=name == default)
            if mark_expired:
                shown["expired"] = expired(entry.get("expires_at"), now)
            profiles.append(shown)
        markets.append({"origin": origin, "default_profile": default, "profiles": profiles})
    return {"file": str(path), "default_market": document.get("default_market"), "markets": markets}


def now_text() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _profile(name: str, entry: dict[str, Any]) -> Profile:
    account = entry.get("account") if isinstance(entry.get("account"), dict) else {}
    try:
        secret = parse_secret(entry["secret"])
    except ValueError as error:
        raise CredentialsError(f"the profile {name}: {error}; log in again") from None
    if secret.kind != entry["kind"]:
        raise CredentialsError(f"the profile {name} does not hold a {entry['kind']}; log in again")
    return Profile(
        name=name,
        kind=entry["kind"],
        secret=secret,
        account_id=_optional(account, "id"),
        email=_optional(account, "email"),
        role=_optional(account, "role"),
        label=_optional(entry, "label"),
        expires_at=_optional(entry, "expires_at"),
        saved_at=entry["saved_at"],
    )


def _optional(document: dict[str, Any], key: str) -> str | None:
    value = document.get(key)
    return value if isinstance(value, str) else None


def _empty() -> dict[str, Any]:
    return {"version": FILE_VERSION, "default_market": None, "markets": {}}


def _load(path: Path, *, replace_old: bool = False, prune: bool = True) -> dict[str, Any]:
    """Read the file as version 2, without the CLI sessions that expired (written back).

    `replace_old`: read a version 1 file as empty, for a command that writes the file anew.
    `prune`: False reads the file as it is, expired sessions and all, and never writes it.
    """
    raw = _read(path)
    if raw is None:
        return _empty()
    unusable = CredentialsError(
        f"{path} is not a credentials file of this tool; remove it and log in again"
    )
    if not isinstance(raw, dict):
        raise unusable
    if raw.get("version") != FILE_VERSION:
        if "version" not in raw and replace_old:
            return _empty()
        if "version" not in raw:
            raise SignInNeededError(
                f"{path} was written by an earlier epicstaff-plugin and is not read any more: "
                "log in again with `epicstaff-plugin market login`, which replaces it"
            )
        raise unusable
    if not _well_formed(raw):
        raise unusable
    if prune and _drop_expired_sessions(raw):
        _write(path, raw)
    return raw


def _well_formed(document: dict[str, Any]) -> bool:
    markets = document.get("markets")
    if not isinstance(markets, dict):
        return False
    for market in markets.values():
        if not isinstance(market, dict) or not isinstance(market.get("profiles"), dict):
            return False
        for name, entry in market["profiles"].items():
            if not PROFILE_NAME_PATTERN.match(name) or not isinstance(entry, dict):
                return False
            if not all(isinstance(entry.get(field), str) for field in _PROFILE_TEXT_FIELDS):
                return False
    return True


def _drop_expired_sessions(document: dict[str, Any]) -> bool:
    now = datetime.now(UTC)
    dropped = False
    for origin in list(document["markets"]):
        market = document["markets"][origin]
        for name in list(market["profiles"]):
            entry = market["profiles"][name]
            if entry["kind"] == CLI_SESSION and expired(entry.get("expires_at"), now):
                del market["profiles"][name]
                dropped = True
        if not market["profiles"]:
            del document["markets"][origin]
        elif market.get("default_profile") not in market["profiles"]:
            market["default_profile"] = min(market["profiles"])
    if dropped and document.get("default_market") not in document["markets"]:
        document["default_market"] = next(iter(sorted(document["markets"])), None)
    return dropped


def expired(expires_at: Any, now: datetime | None = None) -> bool:
    """Whether an `expires_at` has passed by `now` (default: this moment). A time without a
    timezone is UTC; one that is missing or cannot be read has not expired."""
    now = now or datetime.now(UTC)
    if not isinstance(expires_at, str):
        return False
    try:
        moment = datetime.fromisoformat(expires_at)
    except ValueError:
        return False
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment <= now


def _read(path: Path) -> Any:
    try:
        # O_NOFOLLOW: a symbolic link put in place of the file is refused, not followed.
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return None
    except OSError as error:
        raise CredentialsError(f"cannot read {path}: {error.strerror}") from None
    with os.fdopen(descriptor, "rb") as file:
        _check_private(os.fstat(file.fileno()), path)
        data = file.read(MAX_CREDENTIALS_FILE_BYTES + 1)
    unusable = CredentialsError(
        f"{path} is not a credentials file of this tool; remove it and log in again"
    )
    if len(data) > MAX_CREDENTIALS_FILE_BYTES:
        raise unusable
    try:
        return json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise unusable from None


def _check_private(status: os.stat_result, path: Path) -> None:
    if not stat.S_ISREG(status.st_mode):
        raise CredentialsError(f"{path} is not a regular file")
    if os.name == "nt":
        return
    if status.st_uid != os.getuid():
        raise CredentialsError(f"{path} belongs to another user; remove it and log in again")
    if status.st_mode & 0o077:
        raise CredentialsError(
            f"{path} is open to other users (mode {stat.S_IMODE(status.st_mode):04o}), so its "
            f"credentials are not used. Revoke its tokens and end its CLI sessions in each "
            f"market's console if someone else may have read them, then run `chmod 600 {path}` "
            "or remove it and log in again"
        )


def _write(path: Path, document: dict[str, Any]) -> None:
    if not document["markets"]:
        try:
            path.unlink(missing_ok=True)
        except OSError as error:
            raise CredentialsError(f"cannot remove {path}: {error.strerror}") from None
        return
    directory = path.parent
    temporary = directory / f".{path.name}.{secrets.token_hex(4)}.tmp"
    data = (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8")
    try:
        directory.mkdir(mode=_PRIVATE_DIRECTORY_MODE, parents=True, exist_ok=True)
        if os.name != "nt":
            os.chmod(directory, _PRIVATE_DIRECTORY_MODE)
        descriptor = os.open(
            temporary,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            _PRIVATE_FILE_MODE,
        )
        try:
            with os.fdopen(descriptor, "wb") as file:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, path)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    except OSError as error:
        raise CredentialsError(f"cannot write {path}: {error.strerror}") from None
