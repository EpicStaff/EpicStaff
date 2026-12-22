"""Fetching a market's files: public addresses only, no redirects, no proxy, capped and timed; a
private market's read token only under its base URL.

A source on the internal network is the one exception: `MarketNetworkAccess` gives each
fetcher its source's address rule (`market_address_rule.AddressRule`) and the certificates it
trusts, the public roots plus that source's own CA certificates. Every fetch of market files,
packages and images goes through `market_transport` with it.

The address check runs when the connection is made, on the address connected to. A check of
the host name before the request (`shared/tools/web_fetch_tool`'s) leaves the resolver free to
answer differently a moment later, when the connection resolves the name again; here the name
is resolved once, every address it resolves to is checked, and the socket connects to a
checked address. TLS still runs on the host name: httpcore takes both the SNI name and the name
the certificate must match from the URL, never from the address the socket connected to.

Time is bounded at the socket, not in a loop around the body: every resolution, connect, TLS
handshake, read and write gets at most what is left of a `FetchBudget`, so a market that drips
its handshake or headers, or floods `102 Processing` answers, is cut off like a slow body.
"""

import io
import ipaddress
import socket
import ssl
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from dataclasses import dataclass
from typing import BinaryIO, Self

import httpcore
import httpx
from epicstaff_plugin.contracts.market import MAX_MARKET_SIGNATURE_BYTES, MarketFile, MarketFileKind

from plugins.development.development_mode import development_mode_on
from plugins.exceptions import MarketError
from plugins.market.market_address_rule import Address, AddressRule
from plugins.market.market_network_access import PUBLIC_MARKET_ACCESS, MarketNetworkAccess
from plugins.market.market_read_token import MarketReadCredential
from plugins.market.market_url import MarketUrl
from plugins.models.enums import MarketFailureCode

RESOLVE_TIMEOUT_SECONDS = 5.0
CONNECT_TIMEOUT_SECONDS = 5.0
READ_TIMEOUT_SECONDS = 10.0
# The most one file may take, from resolving the host to the body's last byte.
FILE_DEADLINE_SECONDS = 20.0
# The most one fetcher (a preview, a sync) may take for all its files: well under the 60
# seconds nginx waits for an answer by default, so the SuperAdmin always gets one.
OPERATION_DEADLINE_SECONDS = 45.0
# The most one package download may take, from resolving the host to its last byte: a package
# may be PLUGINS_MAX_PACKAGE_MB (300 MB by default). nginx waits 300 seconds for the install
# request (plugins-main-true.snippet), so the SuperAdmin still gets the answer.
PACKAGE_DOWNLOAD_DEADLINE_SECONDS = 240.0
USER_AGENT = "EpicStaff market client"
# A redirect's target is the market's text: shown and stored cut to this length.
MAX_REDIRECT_TARGET_LENGTH = 300

Resolver = Callable[..., list[tuple]]

# `getaddrinfo` takes no timeout, so it runs here and is waited for at most the time left. A
# resolution that hangs keeps its worker until the system resolver gives up; the pool's size
# caps how many can, and a fetch waiting behind them still stops at its own deadline.
_resolver_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="market-resolve")


@dataclass(frozen=True)
class FetchedMarketFile:
    """One of a market's JSON files and its signature, as downloaded: not verified yet."""

    raw: bytes
    signature: bytes


# The files a sync or an addition downloaded, by kind, in the order they were downloaded.
FetchedMarketFiles = dict[MarketFileKind, FetchedMarketFile]


class FetchBudget:
    """The time a fetcher has left: for the file it is reading, and for all its files.

    Shared by the fetcher and its network backend: `start_file` sets the current file's
    deadline, and every socket operation of that file, on a new or a pooled connection, gets
    at most what is left of it.

    Args:
        operation_seconds: All the files' time; `OPERATION_DEADLINE_SECONDS` by default.
        file_seconds: One file's time, cut to what is left of the operation's;
            `FILE_DEADLINE_SECONDS` by default. Equal to `operation_seconds`, the budget is
            for one file (a package download), and running out is reported as that file's.
    """

    def __init__(
        self,
        operation_seconds: float | None = None,
        file_seconds: float | None = None,
        clock=time.monotonic,
    ):
        self._clock = clock
        seconds = OPERATION_DEADLINE_SECONDS if operation_seconds is None else operation_seconds
        self.operation_seconds = seconds
        self.file_seconds = FILE_DEADLINE_SECONDS if file_seconds is None else file_seconds
        self._operation_expires_at = clock() + seconds
        self._file_expires_at = self._operation_expires_at

    def start_file(self) -> None:
        self._file_expires_at = min(self._clock() + self.file_seconds, self._operation_expires_at)

    @property
    def single_file(self) -> bool:
        return self.file_seconds == self.operation_seconds

    def remaining(self) -> float:
        return self._file_expires_at - self._clock()

    @property
    def operation_exhausted(self) -> bool:
        return self._clock() >= self._operation_expires_at

    def limit(self, timeout: float | None, timeout_error: type[Exception]) -> float:
        """`timeout` cut to the time left; `timeout_error` when none is.

        Raises:
            timeout_error: The file's or the operation's deadline has passed.
        """
        remaining = self.remaining()
        if remaining <= 0:
            raise timeout_error("the time to read the market ran out")
        return remaining if timeout is None else min(timeout, remaining)


class BudgetedStream(httpcore.NetworkStream):
    """A connection whose every read, write and TLS handshake ends by the budget's deadline.

    A socket timeout bounds one operation; checking the budget before each one bounds them all,
    however slowly the market answers each. CPython bounds a whole TLS handshake by the socket
    timeout set before it, so the handshake cannot outlast the budget either.
    """

    def __init__(self, stream: httpcore.NetworkStream, budget: FetchBudget):
        self._stream = stream
        self._budget = budget

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return self._stream.read(max_bytes, self._budget.limit(timeout, httpcore.ReadTimeout))

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self._stream.write(buffer, self._budget.limit(timeout, httpcore.WriteTimeout))

    def close(self) -> None:
        self._stream.close()

    def start_tls(self, ssl_context, server_hostname=None, timeout=None) -> "BudgetedStream":
        timeout = self._budget.limit(timeout, httpcore.ConnectTimeout)
        return BudgetedStream(
            self._stream.start_tls(ssl_context, server_hostname, timeout), self._budget
        )

    def get_extra_info(self, info: str):
        return self._stream.get_extra_info(info)


class AddressRefusedError(httpcore.ConnectError):
    """The host resolves to an address its source may not be reached at."""


class PublicAddressNetworkBackend(httpcore.NetworkBackend):
    """Connects only to addresses `address_rule` allows, unless told to allow any.

    Args:
        budget: The fetcher's time budget; resolving, each connect attempt and every
            operation on the connection get at most what is left of it.
        allow_private_addresses: Connect to any address; only plugin development mode does.
        address_rule: The addresses the source may be at: public ones only by default.
        resolver: `socket.getaddrinfo` when None, looked up when the backend is made.
        connector: The backend that opens the socket to the checked address.
    """

    def __init__(
        self,
        *,
        budget: FetchBudget,
        allow_private_addresses: bool,
        address_rule: AddressRule | None = None,
        resolver: Resolver | None = None,
        connector: httpcore.NetworkBackend | None = None,
    ):
        self._budget = budget
        self._allow_private_addresses = allow_private_addresses
        self._address_rule = address_rule or AddressRule()
        self._resolver = resolver or socket.getaddrinfo
        self._connector = connector or httpcore.SyncBackend()

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable | None = None,
    ) -> httpcore.NetworkStream:
        addresses = self._resolve(host, port)
        if not self._allow_private_addresses:
            # Every address must pass: a name that also resolves to a forbidden address is
            # refused whole, so which of its addresses is tried first never matters.
            refused = next(
                (address for address in addresses if not self._address_rule.allows(address)),
                None,
            )
            if refused is not None:
                raise AddressRefusedError(self._address_rule.refusal(host, refused, addresses))
        last_error: httpcore.ConnectError | httpcore.ConnectTimeout | None = None
        for address in addresses:
            attempt_timeout = self._budget.limit(timeout, httpcore.ConnectTimeout)
            try:
                stream = self._connector.connect_tcp(
                    str(address), port, attempt_timeout, local_address, socket_options
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as error:
                last_error = error
                continue
            return BudgetedStream(stream, self._budget)
        raise last_error

    def _resolve(self, host: str, port: int) -> list[Address]:
        wait = self._budget.limit(RESOLVE_TIMEOUT_SECONDS, httpcore.ConnectTimeout)
        resolution = _resolver_pool.submit(self._resolver, host, port, type=socket.SOCK_STREAM)
        try:
            results = resolution.result(timeout=wait)
        except (socket.gaierror, UnicodeError):
            raise httpcore.ConnectError(f"{host} does not resolve to an address") from None
        except FutureTimeoutError:
            raise httpcore.ConnectTimeout(
                f"{host} did not resolve within {wait:.3g} seconds"
            ) from None
        addresses = []
        for _family, _type, _protocol, _canonical_name, socket_address in results:
            address = ipaddress.ip_address(socket_address[0])
            if address not in addresses:
                addresses.append(address)
        if not addresses:
            raise httpcore.ConnectError(f"{host} does not resolve to an address")
        return addresses


class PublicAddressTransport(httpx.HTTPTransport):
    """httpx's transport over `PublicAddressNetworkBackend`, reading no proxy or certificate
    setting from the environment.

    Args:
        ssl_context: The certificates to trust; the public roots httpx ships when None.
    """

    def __init__(
        self,
        network_backend: PublicAddressNetworkBackend,
        ssl_context: ssl.SSLContext | None = None,
    ):
        super().__init__(trust_env=False)
        # httpx.HTTPTransport takes no network backend, so its pool is replaced by one with
        # the checking backend. test_market_fetcher proves the check runs through httpx.
        self._pool = httpcore.ConnectionPool(
            ssl_context=ssl_context or httpx.create_ssl_context(trust_env=False),
            max_connections=4,
            max_keepalive_connections=4,
            http1=True,
            http2=False,
            retries=0,
            network_backend=network_backend,
        )


def market_transport(
    budget: FetchBudget, access: MarketNetworkAccess = PUBLIC_MARKET_ACCESS
) -> httpx.BaseTransport:
    """The transport one source is fetched with: the addresses and certificates `access`
    allows, any address in development mode. The server's settings are read now."""
    return PublicAddressTransport(
        PublicAddressNetworkBackend(
            budget=budget,
            allow_private_addresses=development_mode_on(),
            address_rule=access.address_rule(),
        ),
        access.ssl_context(),
    )


class MarketFetcher:
    """Downloads market files, one GET each, refusing what the market protocol does not allow.

    Use it as a context manager: the connections close on exit. All its fetches share one
    `FetchBudget`: each file has its `file_seconds` (`FILE_DEADLINE_SECONDS`), cut to what is
    left of its `operation_seconds` (`OPERATION_DEADLINE_SECONDS`), counted from the budget's
    creation. A refusal is a
    `MarketError`: `market_access_denied` for an answer of 401 or 403; `market_unreachable` for a
    connection that failed or ran out of time, any other answer than 200, a redirect (named,
    never followed) or a compressed body; `market_file_too_large` for a body over its cap, by
    `Content-Length` or while it streams.

    With a `credential`, each request for a URL under the credential's base carries
    `Authorization: Bearer <token>`, set per request and never as a default header of the
    client. A URL outside the base is a bug (`MarketUrl` builds every URL under it), refused
    before any request. No redirect is followed, so the token never reaches another address.

    Args:
        transport: Instead of `market_transport(budget, access)`; it should enforce `budget`
            itself.
        credential: A private market's read token, bound to the market's base URL.
        access: The source's network access: public addresses and the public roots by default.
    """

    def __init__(
        self,
        transport: httpx.BaseTransport | None = None,
        budget: FetchBudget | None = None,
        credential: MarketReadCredential | None = None,
        access: MarketNetworkAccess = PUBLIC_MARKET_ACCESS,
    ):
        self._budget = budget or FetchBudget()
        self._credential = credential
        self._client = httpx.Client(
            transport=transport or market_transport(self._budget, access),
            timeout=httpx.Timeout(
                connect=CONNECT_TIMEOUT_SECONDS,
                read=READ_TIMEOUT_SECONDS,
                write=READ_TIMEOUT_SECONDS,
                pool=CONNECT_TIMEOUT_SECONDS,
            ),
            follow_redirects=False,
            trust_env=False,
            headers={"Accept-Encoding": "identity", "User-Agent": USER_AGENT},
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info) -> None:
        self._client.close()

    def fetch_market_file(
        self, market_url: MarketUrl, market_file: MarketFile
    ) -> FetchedMarketFile:
        """Return one of the market's JSON files and its signature, each within its cap.

        Raises:
            MarketError: `market_unreachable` or `market_file_too_large`.
        """
        raw = self.fetch(market_url.file_url(market_file), market_file.max_bytes)
        signature = self.fetch(market_url.signature_url(market_file), MAX_MARKET_SIGNATURE_BYTES)
        return FetchedMarketFile(raw=raw, signature=signature)

    def fetch(self, url: str, max_bytes: int) -> bytes:
        """Return the body of `url`, at most `max_bytes` long.

        Raises:
            MarketError: `market_unreachable` or `market_file_too_large`.
        """
        body = io.BytesIO()
        self.fetch_into(url, body, max_bytes)
        return body.getvalue()

    def fetch_into(self, url: str, destination: BinaryIO, max_bytes: int) -> int:
        """Write the body of `url` into `destination` as it streams; return its length.

        The body is never held in memory whole, so a package of hundreds of megabytes goes
        straight to a temporary file. A refused body may have been written in part: the caller
        discards `destination` on any error.

        Raises:
            MarketError: `market_access_denied`, `market_unreachable`, or
                `market_file_too_large` for a body over `max_bytes`, by its `Content-Length`
                (before any of it is read) or while it streams (before the chunk that passes
                the cap is written).
            ValueError: The fetcher has a credential and `url` is not under its base.
        """
        headers = self._authorization(url)
        self._budget.start_file()
        if self._budget.remaining() <= 0:
            raise self._out_of_time(url)
        try:
            with self._client.stream("GET", url, headers=headers) as response:
                _check_response(url, response, max_bytes, token_sent=bool(headers))
                received = 0
                # `_check_response` refused any Content-Encoding, so these are the bytes as
                # served: nothing is decompressed, and the cap counts what came over the wire.
                for chunk in response.iter_bytes():
                    received += len(chunk)
                    if received > max_bytes:
                        raise _too_large(url, max_bytes)
                    destination.write(chunk)
                return received
        except httpx.TimeoutException as error:
            if self._budget.remaining() <= 0:
                raise self._out_of_time(url) from None
            raise _unreachable(f"{url} did not answer in time ({_reason(error)}).") from None
        except httpx.HTTPError as error:
            raise _unreachable(f"EpicStaff could not read {url}: {_reason(error)}.") from None

    def _authorization(self, url: str) -> dict[str, str]:
        if self._credential is None:
            return {}
        if not self._credential.covers(url):
            raise ValueError("a market URL outside the source's base URL would carry its token")
        return {"Authorization": f"Bearer {self._credential.token.reveal()}"}

    def _out_of_time(self, url: str) -> MarketError:
        if self._budget.operation_exhausted and not self._budget.single_file:
            return _unreachable(
                f"Reading the market took longer than {self._budget.operation_seconds:g} seconds "
                f"in all; EpicStaff stopped at {url}."
            )
        return _unreachable(
            f"{url} took longer than {self._budget.file_seconds:g} seconds to download."
        )


def _reason(error: Exception) -> str:
    return str(error).rstrip(".") or type(error).__name__


def _check_response(url: str, response: httpx.Response, max_bytes: int, token_sent: bool) -> None:
    if response.is_redirect:
        target = _printable(response.headers.get("location", ""))[:MAX_REDIRECT_TARGET_LENGTH]
        raise _unreachable(
            f"{url} redirects to {target or 'another address'}. EpicStaff follows no redirects: "
            "if the market moved, add its new address instead."
        )
    if response.status_code in (httpx.codes.UNAUTHORIZED, httpx.codes.FORBIDDEN):
        if token_sent:
            reason = "the market refused EpicStaff's read token; replace it."
        elif response.status_code == httpx.codes.UNAUTHORIZED:
            reason = "this market is private and needs a read token."
        else:
            # S3 and similar hosts answer 403 for a file they do not have.
            reason = (
                "this market is private and needs a read token, or the host does not serve "
                "this file (some hosts answer 403 for a missing file)."
            )
        raise MarketError(
            MarketFailureCode.ACCESS_DENIED, f"{url} answered HTTP {response.status_code}: {reason}"
        )
    if response.status_code != httpx.codes.OK:
        raise _unreachable(f"{url} answered HTTP {response.status_code} instead of 200.")
    encoding = response.headers.get("content-encoding", "identity").strip().lower()
    if encoding != "identity":
        raise _unreachable(
            f"{url} answered compressed ({_printable(encoding)[:40]}), although EpicStaff asks "
            "for the file as it is."
        )
    content_length = response.headers.get("content-length", "")
    if content_length.isdigit() and int(content_length) > max_bytes:
        raise _too_large(url, max_bytes)


def _printable(text: str) -> str:
    return "".join(character for character in text if character.isprintable())


def _unreachable(message: str) -> MarketError:
    return MarketError(MarketFailureCode.UNREACHABLE, message)


def _too_large(url: str, max_bytes: int) -> MarketError:
    return MarketError(
        MarketFailureCode.FILE_TOO_LARGE,
        f"{url} is larger than {max_bytes} bytes, the most EpicStaff reads for this file.",
    )
