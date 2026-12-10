"""The market's views (`GET /api/cli/views/...`): one read per screen of the terminal UI, kept
for `VIEW_SECONDS` in this process.

A view is `{"view": <name>, "generated_at": <time>, ...parts}`, each part the whole body of an
existing CLI read (`PARTS`). A part the credential may not read is left out; the first part is
the view's subject, and its refusal is the view's.

- **One cache per process** (`CACHE`), keyed by (market origin, profile, path). An entry is kept
  `VIEW_SECONDS` from when it was read; requests for the same key at the same time share one
  request. A read still in flight when its key is expired or replaced does not keep its answer. Reads other than views that a caller asks to keep (a build's findings, its log) are
  kept the same way, under their own path.
- **Support** is found per market and process by `/views/account`: a market older than views
  answers it `404 not_found`. A market believed to serve views that answers `not_found` on a view
  without an id (account, keys, plugins, review) is taken as older from then on; a 404 of a view
  with an id is that id's (an unknown plugin), never a sign of an older market. On an older
  market the same view is composed here from the parts' own endpoints, several reads kept as one
  entry, and `/views/account` is asked again when a composed view is read, at most once each
  `RECHECK_SECONDS`, so an upgraded market is noticed. A failure other than `not_found` (a server
  error, a 401) never changes what is known.
- **A write** (`written`) expires the views of what it changed (`_FAMILIES`), then, when it
  answered with the view it was asked for (`return_view`), keeps that view as fresh. A write that
  answered without one (`view: null`, no `view` key, a market older than views) leaves it
  expired: it is read again when next shown.
"""

import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from epicstaff_store.cli.market_service.client import MarketClient, MarketError

VIEW_SECONDS = 15.0
RECHECK_SECONDS = 60.0
"""How often a market found older than views is asked again whether it serves them."""
ACCOUNT = "/views/account"
KEYS = "/views/keys"
PLUGINS = "/views/plugins"
REVIEW = "/views/review"
RETURN_VIEW = "return_view"
_VIEW_PATH = re.compile(r"^/views/(account|keys|plugins|review)(?:/([A-Za-z0-9._-]{1,128}))?$")
_NAMES = {
    ("account", False): "account",
    ("keys", False): "keys",
    ("plugins", False): "plugins",
    ("plugins", True): "plugin",
    ("review", False): "review",
    ("review", True): "release",
}
_UNREADABLE = frozenset({401, 403, 404})

Key = tuple[str, str | None, str]
"""(market origin, profile, path); the profile is None for `EPICSTAFF_MARKET_TOKEN`'s."""


def plugin_view(plugin: str) -> str:
    return f"{PLUGINS}/{plugin}"


def release_view(release: str) -> str:
    return f"{REVIEW}/{release}"


# --- the cache ------------------------------------------------------------------------------


@dataclass
class _Entry:
    body: Any
    read_at: float


@dataclass
class _InFlight:
    done: threading.Event = field(default_factory=threading.Event)
    body: Any = None
    error: BaseException | None = None


class ViewCache:
    """What was read, by `Key`, for `VIEW_SECONDS`. Thread-safe: the terminal UI peeks at it from
    its screen while a command reads in a worker."""

    def __init__(self, seconds: float = VIEW_SECONDS, clock: Callable[[], float] | None = None):
        self._seconds = seconds
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._entries: dict[Key, _Entry] = {}
        self._in_flight: dict[Key, _InFlight] = {}
        # Moved on each expiry or replacement of a key: a read begun before keeps nothing.
        self._generations: dict[Key, int] = {}

    def peek(self, key: Key) -> Any:
        """The kept body when it is still fresh; None otherwise. Never reads."""
        with self._lock:
            entry = self._fresh(key)
            return entry.body if entry is not None else None

    def read(self, key: Key, fetch: Callable[[], Any], *, fresh: bool = False) -> Any:
        """The kept body while fresh (unless `fresh`), else `fetch()`'s, kept from now. A read of
        a key already being read waits for that one and shares its answer or its error."""
        with self._lock:
            entry = None if fresh else self._fresh(key)
            if entry is not None:
                return entry.body
            waiting = self._in_flight.get(key)
            if waiting is None:
                mine = self._in_flight[key] = _InFlight()
                generation = self._generations.get(key, 0)
        if waiting is not None:
            waiting.done.wait()
            if waiting.error is not None:
                raise waiting.error
            return waiting.body
        try:
            mine.body = fetch()
        except BaseException as error:
            mine.error = error
            raise
        else:
            with self._lock:
                if self._generations.get(key, 0) == generation:
                    self._entries[key] = _Entry(mine.body, self._clock())
            return mine.body
        finally:
            with self._lock:
                self._in_flight.pop(key, None)
            mine.done.set()

    def put(self, key: Key, body: Any) -> None:
        """Keep `body` as read now."""
        with self._lock:
            self._moved_on(key)
            self._entries[key] = _Entry(body, self._clock())

    def expire(self, origin: str, profile: str | None, prefixes: tuple[str, ...] | None) -> None:
        """Expire the entries of one credential at one market whose path is a prefix in
        `prefixes`, or is below one; all of them for None."""
        with self._lock:
            for key in {*self._entries, *self._in_flight}:
                if key[:2] != (origin, profile):
                    continue
                path = key[2]
                if prefixes is None or any(_under(path, prefix) for prefix in prefixes):
                    self._entries.pop(key, None)
                    self._moved_on(key)

    def clear(self) -> None:
        with self._lock:
            for key in self._in_flight:
                self._moved_on(key)
            self._entries.clear()

    def _moved_on(self, key: Key) -> None:
        self._generations[key] = self._generations.get(key, 0) + 1

    def _fresh(self, key: Key) -> _Entry | None:
        entry = self._entries.get(key)
        if entry is not None and self._clock() - entry.read_at >= self._seconds:
            del self._entries[key]
            return None
        return entry


def _under(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + "/")


CACHE = ViewCache()


class _Support:
    """Whether each market serves views, as found this process (`supports`), and when that was
    last asked."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._known: dict[str, tuple[bool, float]] = {}

    def get(self, origin: str) -> bool | None:
        with self._lock:
            known = self._known.get(origin)
            return known[0] if known is not None else None

    def set(self, origin: str, supported: bool) -> None:
        with self._lock:
            self._known[origin] = (supported, time.monotonic())

    def recheck_due(self, origin: str) -> bool:
        """Whether a market found older than views is due to be asked again."""
        with self._lock:
            known = self._known.get(origin)
            if known is None or known[0]:
                return False
            return time.monotonic() - known[1] >= RECHECK_SECONDS

    def clear(self) -> None:
        with self._lock:
            self._known.clear()


_SUPPORT = _Support()


def reset() -> None:
    """Forget every kept read and what is known of each market (a test starts afresh)."""
    CACHE.clear()
    _SUPPORT.clear()


def forget(origin: str, profile: str | None) -> None:
    """Forget everything read with `profile` at `origin`: the profile now holds another account,
    or none (`market login`, `market logout`)."""
    CACHE.expire(origin, profile, None)


# --- reading a view -----------------------------------------------------------------------------


def read(client: MarketClient, profile: str | None, path: str, *, fresh: bool = False) -> Any:
    """The view at `path` (`/views/...`) for this credential: kept, or read now.

    Raises:
        MarketError: The view's subject was refused, or the market could not be read.
    """
    key = (client.origin, profile, path)
    return CACHE.read(key, lambda: _fetch(client, profile, path), fresh=fresh)


def supports(origin: str) -> bool | None:
    """Whether the market at `origin` serves views, as found this process; None before."""
    return _SUPPORT.get(origin)


def _fetch(client: MarketClient, profile: str | None, path: str) -> Any:
    origin = client.origin
    supported = _SUPPORT.get(origin)
    if supported is None or (supported is False and _SUPPORT.recheck_due(origin)):
        account = _probe(client, rechecking=supported is False)
        if account is None:
            return _compose(client, path)
        if path == ACCOUNT:
            return account
        CACHE.put((origin, profile, ACCOUNT), account)
    elif not supported:
        return _compose(client, path)
    try:
        return client.request_json("GET", path).data
    except MarketError as error:
        if _subject(path) is not None or not _missing(error):
            raise
    # Served views before, not now (rolled back to an older market): composed from now on.
    _SUPPORT.set(origin, False)
    return _compose(client, path)


def _probe(client: MarketClient, *, rechecking: bool) -> Any:
    """`/views/account`, which also says whether the market serves views: its body, or None for
    a market older than views (`404 not_found`). Another failure says nothing of it: raised the
    first time; when `rechecking` a market found older, it stays so and is asked again later."""
    try:
        answer = client.request_json("GET", ACCOUNT)
    except MarketError as error:
        if _missing(error) or rechecking:
            _SUPPORT.set(client.origin, False)
            return None
        raise
    _SUPPORT.set(client.origin, True)
    return answer.data


def _missing(error: MarketError) -> bool:
    return error.status == 404 and error.code == "not_found"


def _subject(path: str) -> str | None:
    match = _VIEW_PATH.match(path)
    return match.group(2) if match is not None else None


# --- an older market: the view composed here -------------------------------------------------------


@dataclass(frozen=True)
class _Part:
    name: str
    path: str
    params: dict[str, str] | None = None


_TOKENS = "tokens"
"""The account's token list: the developer's or the administrator's, by the profile's role."""


def _parts(path: str) -> list[_Part]:
    match = _VIEW_PATH.match(path)
    if match is None:
        raise ValueError(f"not a view: {path}")
    kind, subject = match.group(1), match.group(2)
    if kind == "account":
        return [
            _Part("profile", "/whoami"),
            _Part("two_factor", "/account/two-factor"),
            _Part("sessions", "/account/cli-sessions"),
            _Part("pending_actions", "/account/pending-actions"),
            _Part(_TOKENS, "/developer/tokens"),
        ]
    if kind == "keys":
        return [_Part("keys", "/developer/keys")]
    if kind == "plugins" and subject is None:
        return [
            _Part("plugins", "/developer/plugins"),
            _Part("plugin_ids", "/developer/plugin-ids"),
        ]
    if kind == "plugins":
        base = f"/developer/plugins/{subject}"
        return [
            _Part("plugin", base),
            _Part("builds", f"{base}/builds"),
            _Part("listing", f"{base}/listing"),
        ]
    if subject is None:
        return [
            _Part("releases", "/releases", {"state": "awaiting_review"}),
            _Part("page_reviews", "/page-reviews"),
        ]
    return [_Part("release", f"/releases/{subject}")]


def _view_name(path: str) -> str:
    match = _VIEW_PATH.match(path)
    if match is None:
        raise ValueError(f"not a view: {path}")
    return _NAMES[(match.group(1), match.group(2) is not None)]


def _compose(client: MarketClient, path: str) -> dict[str, Any]:
    """The view at `path` from the endpoints its parts come from, as a market with views
    composes it: the subject's refusal is raised, another part's 401, 403 or 404 leaves it out,
    any other failure is raised."""
    body: dict[str, Any] = {
        "view": _view_name(path),
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    for index, part in enumerate(_parts(path)):
        where = part.path
        if part.name == _TOKENS and _role(body.get("profile")) == "admin":
            where = "/admin-tokens"
        try:
            body[part.name] = client.request_json("GET", where, params=part.params).data
        except MarketError as error:
            if index == 0 or error.status not in _UNREADABLE:
                raise
    return body


def _role(profile: Any) -> Any:
    account = profile.get("account") if isinstance(profile, dict) else None
    return account.get("kind") if isinstance(account, dict) else None


# --- after a write ---------------------------------------------------------------------------------

_FAMILIES: tuple[tuple[str, tuple[str, ...] | None], ...] = (
    # Approving runs the action held for approval, which may change anything.
    ("/pending-actions/", None),
    ("/account/", (ACCOUNT,)),
    ("/developer/tokens", (ACCOUNT,)),
    ("/admin-tokens", (ACCOUNT,)),
    # A revoked key makes the builds it signed unpublishable.
    ("/developer/keys", (KEYS, PLUGINS)),
    ("/developer/plugin-ids", (PLUGINS,)),
    ("/developer/plugins", (PLUGINS,)),
    ("/developer/releases", (PLUGINS,)),
    ("/uploads", (PLUGINS,)),
    ("/releases", (REVIEW,)),
    ("/page-reviews", (REVIEW,)),
)
"""The views a write to a path changes, by the path's start; a path not named here may change
any (None)."""


def _changed_views(write_path: str) -> tuple[str, ...] | None:
    """The views (and what is below them) a write to `write_path` changes; None for all."""
    for start, views in _FAMILIES:
        if write_path.startswith(start):
            return views
    return None


def written(
    origin: str,
    profile: str | None,
    write_path: str,
    asked: str | None,
    answer: Any,
) -> None:
    """Keep the cache true after a write to `write_path`, whatever it answered: the views it
    changed expire (all of this credential's at this market for a path `_FAMILIES` does not name),
    `asked` (its `return_view`) with them; then the `view` the answer carries, a dict only, is
    kept as `asked`'s fresh copy."""
    changed = _changed_views(write_path)
    prefixes = None if changed is None else (*changed, *((asked,) if asked else ()))
    CACHE.expire(origin, profile, prefixes)
    view = answer.get("view") if isinstance(answer, dict) else None
    if asked and isinstance(view, dict):
        CACHE.put((origin, profile, asked), view)
