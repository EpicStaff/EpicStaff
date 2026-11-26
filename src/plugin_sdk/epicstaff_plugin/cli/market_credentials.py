"""Developer API tokens for a plugin market, and the market origins they are bound to.

A market's console issues a developer API token (`esm_dt_...`) that may upload packages and
nothing else. `epicstaff-plugin market login` stores it on this machine for the market's
origin, and the upload commands send it only to that exact origin.

Where the token comes from, first match wins:

1. `EPICSTAFF_MARKET_TOKEN`, for CI. It is never written anywhere.
2. The credentials file, `{"<origin>": {"token": "...", "saved_at": "..."}}`:
   `$XDG_CONFIG_HOME/epicstaff-plugin/market-credentials.json` (default `~/.config/...`), or
   `%APPDATA%\\epicstaff-plugin\\market-credentials.json` on Windows. Its directory is made
   `0700` and the file is written `0600`, through a temporary file renamed over it. On Linux and
   macOS a file another user may read or write, or that is not yours, is refused, as ssh refuses
   such a key.

There is no OS keyring: its back ends are unreliable on headless Linux and in CI.

A token is held in a `MarketToken`, whose `repr` and `str` hide it, and no message of this module
includes it.
"""

import json
import os
import re
import secrets
import stat
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

TOKEN_ENVIRONMENT_VARIABLE = "EPICSTAFF_MARKET_TOKEN"
TOKEN_PREFIX = "esm_dt_"
# The market issues `esm_dt_` and 43 base64url characters (256 bits); a little room either way
# keeps a later length readable.
TOKEN_PATTERN = re.compile(rf"^{TOKEN_PREFIX}[A-Za-z0-9_-]{{32,128}}$")
CREDENTIALS_DIRECTORY_NAME = "epicstaff-plugin"
CREDENTIALS_FILE_NAME = "market-credentials.json"
MAX_CREDENTIALS_FILE_BYTES = 1024 * 1024
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1"})
_DEFAULT_PORTS = {"https": 443, "http": 80}
_HOST_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?$")
_PRIVATE_DIRECTORY_MODE = 0o700
_PRIVATE_FILE_MODE = 0o600


class CredentialsError(Exception):
    """The stored credentials cannot be used: unreadable, open to others, or not this tool's."""


class MarketToken:
    """A developer API token. Its `repr` and `str` never show it; `reveal` does, for the header."""

    __slots__ = ("_value",)

    def __init__(self, value: str):
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "MarketToken(<redacted>)"

    __str__ = __repr__


def market_origin(url: str, *, allow_http: bool = False) -> str:
    """Return the origin a market URL names, as tokens are stored under it.

    The scheme and host are lower-cased and a default port is dropped:
    `HTTPS://Market.Example.com:443/` is `https://market.example.com`. Only `https://` is
    accepted, and `http://` for `localhost` or `127.0.0.1` with `allow_http`, for a market run
    on this machine.

    Raises:
        ValueError: The URL is not a market origin in that form.
    """
    if any(character.isspace() for character in url):
        raise ValueError("the market address must not contain spaces")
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
    if not _HOST_PATTERN.match(host):
        raise ValueError(
            "the market address needs a host name of ASCII letters, digits, '.' and '-'"
        )
    if scheme == "http":
        if not allow_http:
            raise ValueError(
                "plain http:// is refused; use https://, or --allow-http for a market on "
                "localhost or 127.0.0.1"
            )
        if host not in LOCAL_HOSTS:
            raise ValueError("http:// is allowed only for localhost and 127.0.0.1")
    shown_port = "" if port is None or port == _DEFAULT_PORTS[scheme] else f":{port}"
    return f"{scheme}://{host}{shown_port}"


def parse_token(text: str) -> MarketToken:
    """Read a developer API token as pasted, spaces around it ignored.

    Raises:
        ValueError: It is not a developer API token. The message does not repeat it.
    """
    value = text.strip()
    if not TOKEN_PATTERN.match(value):
        raise ValueError(
            f"this is not a market developer API token: those start with {TOKEN_PREFIX} "
            "(create one in the market's console, under your tokens)"
        )
    return MarketToken(value)


def credentials_path(environment: Mapping[str, str] | None = None) -> Path:
    """Return where the credentials file is, for this user."""
    environment = os.environ if environment is None else environment
    if os.name == "nt":
        base = environment.get("APPDATA")
        if not base:
            raise CredentialsError("APPDATA is not set, so there is nowhere to keep the token")
        return Path(base) / CREDENTIALS_DIRECTORY_NAME / CREDENTIALS_FILE_NAME
    configured = environment.get("XDG_CONFIG_HOME", "")
    # The XDG specification ignores a relative path.
    base_path = Path(configured) if os.path.isabs(configured) else Path.home() / ".config"
    return base_path / CREDENTIALS_DIRECTORY_NAME / CREDENTIALS_FILE_NAME


def find_token(origin: str) -> MarketToken | None:
    """Return the token to send to `origin`: `EPICSTAFF_MARKET_TOKEN`, else the stored one.

    Raises:
        CredentialsError: The environment variable or the stored entry holds no token, or the
            file cannot be used.
    """
    from_environment = os.environ.get(TOKEN_ENVIRONMENT_VARIABLE, "")
    if from_environment:
        try:
            return parse_token(from_environment)
        except ValueError as error:
            raise CredentialsError(f"{TOKEN_ENVIRONMENT_VARIABLE}: {error}") from None
    path = credentials_path()
    entry = _read_credentials(path).get(origin)
    if entry is None:
        return None
    try:
        return parse_token(entry["token"])
    except ValueError as error:
        raise CredentialsError(f"{path}: the entry for {origin}: {error}; log in again") from None


def store_token(origin: str, token: MarketToken) -> Path:
    """Keep `token` for `origin`, replacing the one stored for it. Returns the file's path.

    Raises:
        CredentialsError: The file or its directory cannot be used or written.
    """
    path = credentials_path()
    credentials = _read_credentials(path)
    credentials[origin] = {
        "token": token.reveal(),
        "saved_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    _write_credentials(path, credentials)
    return path


def forget_token(origin: str) -> bool:
    """Remove the token stored for `origin`. Returns whether there was one.

    Raises:
        CredentialsError: The file cannot be used or written.
    """
    path = credentials_path()
    credentials = _read_credentials(path)
    if credentials.pop(origin, None) is None:
        return False
    if credentials:
        _write_credentials(path, credentials)
    else:
        try:
            path.unlink()
        except OSError as error:
            raise CredentialsError(f"cannot remove {path}: {error.strerror}") from None
    return True


def _read_credentials(path: Path) -> dict[str, dict[str, str]]:
    try:
        # O_NOFOLLOW: a symbolic link put in place of the file is refused, not followed.
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return {}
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
        document: Any = json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise unusable from None
    if not isinstance(document, dict) or not all(
        isinstance(entry, dict) and isinstance(entry.get("token"), str)
        for entry in document.values()
    ):
        raise unusable
    return document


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
            f"tokens are not used. Revoke them in each market's console if someone else may have "
            f"read them, then run `chmod 600 {path}` or remove it and log in again"
        )


def _write_credentials(path: Path, credentials: dict[str, dict[str, str]]) -> None:
    directory = path.parent
    temporary = directory / f".{path.name}.{secrets.token_hex(4)}.tmp"
    data = (json.dumps(credentials, indent=2, sort_keys=True) + "\n").encode("utf-8")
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
