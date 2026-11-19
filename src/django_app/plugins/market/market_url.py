"""A market's base URL, as a SuperAdmin may add it and as EpicStaff stores and fetches it."""

import ipaddress
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import idna
from epicstaff_plugin.contracts.market import (
    MARKET_PATH_PROBLEM,
    SIGNATURE_SUFFIX,
    MarketFile,
    MarketPath,
)
from epicstaff_plugin.problems import Problem
from pydantic import TypeAdapter, ValidationError

from plugins.exceptions import MarketError
from plugins.models.enums import MarketFailureCode

MAX_MARKET_URL_LENGTH = 2048
HTTPS = "https"
HTTP = "http"
_DEFAULT_PORTS = {HTTPS: 443, HTTP: 80}
# The path characters RFC 3986 allows, percent escapes as they are.
_PATH = re.compile(r"[A-Za-z0-9\-._~!$&'()*+,;=:@%/]*")
_MARKET_PATH = TypeAdapter(MarketPath)
# A refused package or image path is the market's text: shown cut to this length.
MAX_SHOWN_PATH_LENGTH = 200


@dataclass(frozen=True)
class MarketUrl:
    """A normalized market base URL: `https://<host>[:port]/<path>/`.

    Two spellings of one market normalize to the same `base`: the host lower-case and in its
    IDNA (punycode) form, the scheme's default port dropped, the path ending in `/`. File URLs
    are joined from the protocol's fixed file names, and package URLs only from a path the
    protocol's `MarketPath` rule accepts, so no URL built here leaves the market's base.
    """

    base: str

    @classmethod
    def parse(cls, text: str, *, allow_http: bool) -> "MarketUrl":
        """Read the address a SuperAdmin entered.

        Args:
            allow_http: Accept plain `http://`, which only plugin development mode allows.

        Raises:
            MarketError: `market_url_refused`, saying which rule the address breaks.
        """
        text = text.strip()
        if len(text) > MAX_MARKET_URL_LENGTH:
            raise _refused(f"The market address is longer than {MAX_MARKET_URL_LENGTH} characters.")
        if any(character.isspace() or not character.isprintable() for character in text):
            raise _refused("The market address must not contain spaces or control characters.")
        try:
            parts = urlsplit(text)
            port = parts.port
        except ValueError:
            raise _refused("The market address is not a valid URL.") from None
        allowed_schemes = (HTTPS, HTTP) if allow_http else (HTTPS,)
        scheme = parts.scheme.lower()
        if scheme not in allowed_schemes:
            raise _refused(
                "The market address must start with https:// or http:// (plugin development mode)."
                if allow_http
                else "The market address must start with https://."
            )
        if "@" in parts.netloc:
            raise _refused("The market address must not contain a user name or password.")
        if "?" in text or "#" in text:
            raise _refused("The market address must not have a query (?) or a fragment (#).")
        host = _normalized_host(parts.hostname)
        path = parts.path or "/"
        if not _PATH.fullmatch(path) or any(segment in (".", "..") for segment in path.split("/")):
            raise _refused(
                "The market address path may hold only URL path characters, without '.' or '..' "
                "segments."
            )
        if not path.endswith("/"):
            path += "/"
        netloc = host if port in (None, _DEFAULT_PORTS[scheme]) else f"{host}:{port}"
        base = f"{scheme}://{netloc}{path}"
        if len(base) > MAX_MARKET_URL_LENGTH:
            raise _refused(f"The market address is longer than {MAX_MARKET_URL_LENGTH} characters.")
        return cls(base=base)

    def file_url(self, market_file: MarketFile) -> str:
        return self.base + market_file.name

    def signature_url(self, market_file: MarketFile) -> str:
        return self.base + market_file.name + SIGNATURE_SUFFIX

    def package_url(self, path: str) -> str:
        """The URL of a package at `path`, relative to the base, as `index.json` names it.

        The listing was validated when it was synced; the rule is applied again here, where the
        market's text becomes a URL to fetch, so that no path stored any other way can leave
        the base.

        Raises:
            MarketError: `market_invalid`: `path` breaks the `MarketPath` rule (a `..` or empty
                segment, a leading `/`, or a character outside the path's alphabet).
        """
        return self._path_url(path, "package", "index.package.path")

    def media_url(self, path: str) -> str:
        """The URL of a listing's image at `path`, relative to the base; `package_url`'s rule.

        Raises:
            MarketError: `market_invalid`: `path` breaks the `MarketPath` rule.
        """
        return self._path_url(path, "image", "index.media.path")

    def _path_url(self, path: str, what: str, loc: str) -> str:
        try:
            _MARKET_PATH.validate_python(path)
        except ValidationError:
            raise MarketError(
                MarketFailureCode.INVALID,
                f"The market lists the {what} at {path[:MAX_SHOWN_PATH_LENGTH]!r}, which is not a "
                "path under the market's address. Nothing was downloaded.",
                [Problem(loc, MARKET_PATH_PROBLEM)],
            ) from None
        return self.base + path


def _normalized_host(hostname: str | None) -> str:
    if not hostname:
        raise _refused("The market address has no host name.")
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        return f"[{address.compressed}]" if address.version == 6 else address.compressed
    try:
        return idna.encode(hostname.rstrip("."), uts46=True).decode("ascii")
    except idna.IDNAError:
        raise _refused(f"The market address host name {hostname!r} is not valid.") from None


def _refused(message: str) -> MarketError:
    return MarketError(MarketFailureCode.URL_REFUSED, message)
