"""The market service's CLI API (`/api/cli/*`) at one origin, called with one credential or none.

Every path a command gives is below `/api/cli`. How the credential is kept to its market:

- only `https://` is spoken, or `http://` to `localhost`, `127.0.0.1` or `[::1]`;
- every request goes to that origin, and the bearer is attached only when the request's origin
  is that origin;
- an `https://` address whose server answers plain http is a wrong address (`market_not_https`,
  exit 2), not a market to try again later;
- a redirect is never followed: it is reported as a refusal;
- cookies are neither kept nor sent, since the market refuses a CLI request that carries one;
- the credential is never printed, and `httpx` and `httpcore` log records have every market
  bearer (`esm_cs_`, `esm_dt_`, `esm_at_`, `esm_rt_`) masked.

Answers are read up to `MAX_ANSWER_BYTES`; a download up to `MAX_DOWNLOAD_BYTES`, into a
temporary file beside the one asked for, renamed over it only at the end. A download never takes
the server's file name, is never unpacked, and is never run.

What this process has asked of each market is counted in `NETWORK`: the requests in flight (the
terminal UI's spinner), and the wait a market asked for with a 429. Until that wait has passed,
a read (`GET`) of that market is refused here, with the 429 and the seconds still to wait, and
never sent; it is not retried either. A write is still sent: a person asked for it.
"""

import contextlib
import email.utils
import json
import logging
import math
import os
import re
import secrets
import ssl
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from http.cookiejar import CookieJar, DefaultCookiePolicy
from pathlib import Path
from typing import Any, BinaryIO, Self
from urllib.parse import quote, urlsplit

import httpx

from epicstaff_store.cli.market_service import tls
from epicstaff_store.cli.market_service.profiles import LOCAL_HOSTS, Secret
from epicstaff_store.cli.market_service.render import MARKET_NOT_HTTPS, exit_code_for, shown
from epicstaff_store.cli.output import EXIT_INVALID, EXIT_TRY_LATER, EXIT_USAGE, CommandError

API_ROOT = "/api/cli"
MAX_ANSWER_BYTES = 4 * 1024 * 1024
MAX_DOWNLOAD_BYTES = 512 * 1024 * 1024
MAX_PAGES = 1000
_TIMEOUT = httpx.Timeout(30.0, read=300.0, write=300.0)
_BEARER_TEXT = re.compile(r"esm_(?:cs|dt|at|rt)_[A-Za-z0-9_-]+")
_HTTP_LOGGERS = ("httpx", "httpcore", "httpcore.connection", "httpcore.http11", "httpcore.http2")
_RETRY_AFTER_SECONDS = re.compile(r"^[0-9]{1,9}$")
TOO_MANY_REQUESTS = "too_many_requests"
DEFAULT_HOLD_SECONDS = 60
"""How long reads wait after a 429 without a usable `Retry-After` (the market's own answer
names 60)."""
MAX_HOLD_SECONDS = 3600


def retry_after_seconds(value: Any) -> int | None:
    """A `Retry-After` (or a `retry_after` of a command's error) as whole seconds: a number of
    seconds, as text or a number; None for a date, nothing, or anything else."""
    if isinstance(value, str):
        return int(value) if _RETRY_AFTER_SECONDS.match(value) else None
    if isinstance(value, int | float) and not isinstance(value, bool) and value >= 0:
        return math.ceil(value)
    return None


class MarketError(CommandError):
    """The market refused a request, or could not be reached or understood."""

    def __init__(
        self,
        message: str,
        *,
        code: str,
        status: int | None = None,
        retry_after: str | None = None,
        details: Any = None,
        unreachable: bool = False,
        document: dict[str, Any] | None = None,
    ):
        self.unreachable = unreachable
        self.document = document or {}
        """The refusal's JSON object as the market sent it (a 409 to a write that named
        `return_view` carries the fresh `view`); empty when it was not one."""
        super().__init__(
            message,
            code=code,
            exit_code=exit_code_for(code, status, unreachable=unreachable),
            status=status,
            retry_after=retry_after,
            details=details,
        )

    @property
    def transient(self) -> bool:
        """Whether asking again later may succeed: no answer, or a server error."""
        return self.unreachable or (self.status is not None and self.status >= 500)

    @property
    def retry_after_seconds(self) -> int | None:
        """`Retry-After` when it is a number of seconds; None for a date or nothing."""
        return retry_after_seconds(self.retry_after)


class Network:
    """What this process asks of the markets now: the requests in flight, and the markets that
    asked to be left alone for a while (429). Shared by every client in the process: the terminal
    UI runs its commands here, one client each."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._in_flight = 0
        self._held_until: dict[str, float] = {}

    @property
    def in_flight(self) -> int:
        return self._in_flight

    @contextlib.contextmanager
    def request(self) -> Iterator[None]:
        with self._lock:
            self._in_flight += 1
        try:
            yield
        finally:
            with self._lock:
                self._in_flight -= 1

    def hold(self, origin: str, retry_after: Any) -> None:
        """Hold reads of `origin` for its `Retry-After`: a number of seconds, or until an HTTP
        date; `DEFAULT_HOLD_SECONDS` without either; never past `MAX_HOLD_SECONDS`."""
        seconds = retry_after_seconds(retry_after)
        if seconds is None:
            seconds = _seconds_until(retry_after)
        seconds = DEFAULT_HOLD_SECONDS if seconds is None else min(seconds, MAX_HOLD_SECONDS)
        if seconds <= 0:
            return
        with self._lock:
            until = time.monotonic() + seconds
            self._held_until[origin] = max(until, self._held_until.get(origin, 0.0))

    def held_seconds(self, origin: str) -> int:
        """Whole seconds still to wait before reading `origin`; 0 when nothing is held."""
        with self._lock:
            until = self._held_until.get(origin)
            if until is None:
                return 0
            left = until - time.monotonic()
            if left <= 0:
                del self._held_until[origin]
                return 0
            return math.ceil(left)

    def reset(self) -> None:
        """Forget every hold (tests start from a quiet network)."""
        with self._lock:
            self._held_until.clear()


def _seconds_until(value: Any) -> int | None:
    """Whole seconds from now to an HTTP date (`Retry-After`), 0 once past; None for no date."""
    if not isinstance(value, str):
        return None
    try:
        moment = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        return None
    return max(0, math.ceil((moment - datetime.now(UTC)).total_seconds()))


NETWORK = Network()


@dataclass(frozen=True)
class Answer:
    status: int
    data: Any
    """The JSON the market answered with; None for an empty answer (204)."""


class _BearerMask(logging.Filter):
    """Masks any market bearer in a log record of the HTTP libraries."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if _BEARER_TEXT.search(message):
            record.msg = _BEARER_TEXT.sub("esm_<redacted>", message)
            record.args = None
        return True


_BEARER_MASK = _BearerMask()


def _mask_bearers_in_http_logs() -> None:
    for name in _HTTP_LOGGERS:
        logger = logging.getLogger(name)
        if _BEARER_MASK not in logger.filters:
            logger.addFilter(_BEARER_MASK)


class _OriginBoundBearer(httpx.Auth):
    """Sends the credential as a bearer token, and only to the origin it was kept for."""

    def __init__(self, origin: str, secret: Secret):
        self._origin = origin
        self._secret = secret

    def auth_flow(self, request: httpx.Request) -> Iterator[httpx.Request]:
        # httpx leaves a scheme's default port out of `port`, as the stored origin does.
        url = request.url
        port = "" if url.port is None else f":{url.port}"
        if f"{url.scheme}://{url.host}{port}" != self._origin:
            raise MarketError(
                f"refusing to send the credential anywhere but {self._origin}",
                code="wrong_origin",
            )
        request.headers["Authorization"] = f"Bearer {self._secret.reveal()}"
        yield request


def _create_transport() -> httpx.BaseTransport | None:
    """The transport requests go through; None is httpx's own. Tests put a fake market here."""
    return None


def segment(value: str) -> str:
    """One path segment from a value a person typed: every reserved character escaped."""
    return quote(value, safe="")


class MarketClient:
    """The market's CLI API at one origin, called with one credential, or none (`secret=None`)."""

    def __init__(self, origin: str, secret: Secret | None):
        _mask_bearers_in_http_logs()
        self._origin = origin
        self._client = httpx.Client(
            auth=_OriginBoundBearer(origin, secret) if secret is not None else None,
            follow_redirects=False,
            timeout=_TIMEOUT,
            transport=_create_transport(),
            # Off only for a run that asked (`tls`): a market behind a private CA.
            verify=tls.verify(origin),
            # No cookie is ever stored, so none is sent back.
            cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=[])),
            headers={"Accept": "application/json", "User-Agent": "epicstaff-store"},
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exception: object) -> None:
        self._client.close()

    @property
    def origin(self) -> str:
        return self._origin

    def url(self, path: str) -> str:
        return f"{self._origin}{API_ROOT}{path}"

    def request_json(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        params: dict[str, str] | None = None,
    ) -> Answer:
        """Send a request with an optional JSON body; the answer's JSON, or the refusal raised."""
        options: dict[str, Any] = {"params": _params(params)}
        if json_body is not None:
            options["json"] = json_body
        return self._exchange(method, path, options)

    def upload_multipart(self, path: str, parts: list[tuple[str, Any]]) -> Answer:
        """POST a multipart body; a file part is streamed from disk."""
        return self._exchange("POST", path, {"files": parts})

    def upload_raw(
        self, path: str, file: BinaryIO, content_type: str, params: dict[str, str]
    ) -> Answer:
        """POST a file as the whole body, streamed from disk, with its media type."""
        return self._exchange(
            "POST",
            path,
            {"content": file, "headers": {"Content-Type": content_type}, "params": params},
        )

    def paged(self, path: str, params: dict[str, str] | None, *, every_page: bool) -> Any:
        """GET a list. `every_page`: follow `page=2, 3, ...` until the `count` (or `total`) is
        reached or a page comes back empty, and answer one `{"count", "results"}`."""
        first = self.request_json("GET", path, params=params).data
        if not every_page or not isinstance(first, dict):
            return first
        results = first.get("results")
        if not isinstance(results, list):
            return first
        total = first.get("count", first.get("total"))
        collected = list(results)
        page = 1
        while results and page < MAX_PAGES:
            if isinstance(total, int) and len(collected) >= total:
                break
            page += 1
            answer = self.request_json("GET", path, params={**(params or {}), "page": str(page)})
            results = answer.data.get("results") if isinstance(answer.data, dict) else None
            if not isinstance(results, list):
                break
            collected.extend(results)
        return {"count": len(collected), "results": collected}

    def download(
        self, path: str, out: Path, *, force: bool, params: dict[str, str] | None = None
    ) -> int:
        """Save an answer's body to `out`, and nothing else. Returns the number of bytes.

        `out` must not exist unless `force`; it is written to a temporary file beside it, then
        renamed over it (without `force`, a file that appeared meanwhile is not replaced).
        """
        _check_download_target(out, force=force)
        self._refuse_while_held("GET")
        temporary = out.parent / f".{out.name}.{secrets.token_hex(4)}.part"
        written = 0
        try:
            with (
                NETWORK.request(),
                self._client.stream("GET", self.url(path), params=_params(params)) as response,
            ):
                if not response.is_success or 300 <= response.status_code < 400:
                    body = _read_capped(response, MAX_ANSWER_BYTES)
                    raise self._refusal(response, body)
                descriptor = os.open(
                    temporary,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                    0o600,
                )
                with os.fdopen(descriptor, "wb") as file:
                    for chunk in response.iter_bytes():
                        written += len(chunk)
                        if written > MAX_DOWNLOAD_BYTES:
                            raise MarketError(
                                "the download is larger than this tool accepts",
                                code="download_too_large",
                                status=response.status_code,
                            )
                        file.write(chunk)
            _place(temporary, out, force=force)
        except httpx.HTTPError as error:
            raise _unreachable(self._origin, error) from None
        except OSError as error:
            raise CommandError(
                f"cannot write {out}: {error.strerror}", code="cannot_write", exit_code=EXIT_USAGE
            ) from None
        finally:
            temporary.unlink(missing_ok=True)
        return written

    def _exchange(self, method: str, path: str, options: dict[str, Any]) -> Answer:
        self._refuse_while_held(method)
        try:
            with (
                NETWORK.request(),
                self._client.stream(method, self.url(path), **options) as response,
            ):
                body = _read_capped(response, MAX_ANSWER_BYTES)
        except httpx.HTTPError as error:
            raise _unreachable(self._origin, error) from None
        if 300 <= response.status_code < 400 or not response.is_success:
            raise self._refusal(response, body)
        if not body.strip():
            return Answer(response.status_code, None)
        try:
            document = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise MarketError(
                "the market's answer is not JSON",
                code="answer_not_json",
                status=response.status_code,
            ) from None
        return Answer(response.status_code, document)

    def _refuse_while_held(self, method: str) -> None:
        """A read of a market that asked to wait is refused here, never sent."""
        if method != "GET":
            return
        seconds = NETWORK.held_seconds(self._origin)
        if seconds:
            raise MarketError(
                f"the market asked to wait; reading again is possible in {seconds}s",
                code=TOO_MANY_REQUESTS,
                status=429,
                retry_after=str(seconds),
                details={"held": True},
            )

    def _refusal(self, response: httpx.Response, body: bytes) -> MarketError:
        if response.status_code == 429:
            NETWORK.hold(self._origin, response.headers.get("retry-after"))
        if 300 <= response.status_code < 400:
            location = shown(response.headers.get("location", ""))
            error = MarketError(
                f"the market answered with a redirect{f' to {location}' if location else ''}; "
                "redirects are not followed, so give the market's own address",
                code="redirect",
                status=response.status_code,
            )
            error.exit_code = EXIT_INVALID
            return error
        try:
            document = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            document = None
        document = document if isinstance(document, dict) else {}
        code = document.get("code")
        message = document.get("message")
        details = document.get("details")
        return MarketError(
            shown(message)
            if isinstance(message, str) and message
            else f"HTTP {response.status_code}",
            code=shown(code) if isinstance(code, str) and code else f"http_{response.status_code}",
            status=response.status_code,
            retry_after=shown(response.headers.get("retry-after", "")) or None,
            details=details if isinstance(details, dict | list) else None,
            document=document,
        )


def _params(params: dict[str, str] | None) -> dict[str, str] | None:
    if not params:
        return None
    return {key: value for key, value in params.items() if value is not None}


def _unreachable(origin: str, error: httpx.HTTPError) -> CommandError:
    if origin.startswith("https://") and _answers_plain_http(error):
        return _not_https(origin)
    return MarketError(
        f"cannot reach the market at {origin}: {shown(str(error)) or type(error).__name__}",
        code="unreachable",
        unreachable=True,
    )


_PLAIN_HTTP_REASON = "WRONG_VERSION_NUMBER"


def _answers_plain_http(error: BaseException) -> bool:
    """Whether the TLS handshake failed because the server answered plain http: OpenSSL reads
    an http answer as a record of an unknown TLS version (`WRONG_VERSION_NUMBER`)."""
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, ssl.SSLError) and current.reason == _PLAIN_HTTP_REASON:
            return True
        if _PLAIN_HTTP_REASON in str(current):
            return True
        current = current.__cause__ or current.__context__
    return False


def _not_https(origin: str) -> CommandError:
    """An https:// market address whose server speaks plain http: asking again never helps."""
    parts = urlsplit(origin)
    address = parts.netloc
    if (parts.hostname or "") in LOCAL_HOSTS:
        hint = f"use http://{address}"
    else:
        hint = "the server does not speak https: check the market's address"
    return CommandError(
        f"{address} answers plain http, not https; {hint}",
        code=MARKET_NOT_HTTPS.name,
        exit_code=MARKET_NOT_HTTPS.exit_code,
    )


def _read_capped(response: httpx.Response, cap: int) -> bytes:
    body = bytearray()
    for chunk in response.iter_bytes():
        body.extend(chunk)
        if len(body) > cap:
            raise MarketError(
                "the market's answer is too large",
                code="answer_too_large",
                status=response.status_code,
            )
    return bytes(body)


def _check_download_target(out: Path, *, force: bool) -> None:
    if out.is_dir():
        raise CommandError(
            f"{out} is a directory: give a file name", code="usage", exit_code=EXIT_USAGE
        )
    if out.exists() and not force:
        raise CommandError(
            f"{out} exists; give another --out, or --force to replace it",
            code="usage",
            exit_code=EXIT_USAGE,
        )
    if not out.parent.is_dir():
        raise CommandError(f"{out.parent} is not a directory", code="usage", exit_code=EXIT_USAGE)


def _place(temporary: Path, out: Path, *, force: bool) -> None:
    if force:
        os.replace(temporary, out)
        return
    if os.name == "nt":
        # Windows' rename never replaces an existing file.
        os.rename(temporary, out)
        return
    # A hard link fails when `out` appeared meanwhile, where a rename would replace it.
    try:
        os.link(temporary, out)
    except FileExistsError:
        raise CommandError(
            f"{out} appeared while downloading; give --force to replace it",
            code="usage",
            exit_code=EXIT_USAGE,
        ) from None


@contextlib.contextmanager
def opened(origin: str, secret: Secret | None) -> Iterator[MarketClient]:
    with MarketClient(origin, secret) as client:
        yield client


def try_later(message: str) -> CommandError:
    return CommandError(message, code="try_later", exit_code=EXIT_TRY_LATER)
