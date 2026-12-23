"""A private market's read token: what a valid one is, how it is kept, and where it may go.

A market whose `market.json` says `access: token` answers only requests carrying
`Authorization: Bearer <token>`. EpicStaff keeps one token per source, encrypted at rest under
SECRETS_ENCRYPTION_KEY like every other secret, and sends it only to URLs under that source's
base URL. The value is never logged, never answered by the API and never shown by `repr`: it
leaves a `ReadToken` only through `reveal()`.
"""

import re
from dataclasses import dataclass

import httpx
from tables.services.secrets import secret_encryption
from tables.services.secrets.encryption import SealedValue
from tables.services.secrets.exceptions import SecretDecryptionError

from plugins.exceptions import MarketError
from plugins.market.market_url import MarketUrl
from plugins.models import MarketFailureCode, MarketSource

# RFC 6750's `b64token`: what a bearer token may hold.
READ_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9\-._~+/]+=*")
MIN_READ_TOKEN_LENGTH = 16
MAX_READ_TOKEN_LENGTH = 1024
# Says what a token must be without repeating what was given: a refusal never echoes the input.
READ_TOKEN_RULE = (
    f"A read token is {MIN_READ_TOKEN_LENGTH} to {MAX_READ_TOKEN_LENGTH} characters: letters, "
    "digits and - . _ ~ + /, optionally ending in =."
)
_MASK = "ReadToken(****)"


class ReadToken:
    """A market read token, checked against `READ_TOKEN_PATTERN` and the length limits.

    Its text is reachable only through `reveal()`; `repr` and `str` show a mask, so a token in
    a log line, a traceback's locals or an f-string shows nothing of itself.

    Raises:
        ValueError: The text is not a valid read token, with `READ_TOKEN_RULE` as the message.
    """

    __slots__ = ("_text",)

    def __init__(self, text: str):
        text = text.strip()
        if not (
            MIN_READ_TOKEN_LENGTH <= len(text) <= MAX_READ_TOKEN_LENGTH
            and READ_TOKEN_PATTERN.fullmatch(text)
        ):
            raise ValueError(READ_TOKEN_RULE)
        self._text = text

    def reveal(self) -> str:
        """The token's text, for the one place it is needed: the request header, or sealing."""
        return self._text

    def __repr__(self) -> str:
        return _MASK

    __str__ = __repr__


@dataclass(frozen=True, repr=False)
class MarketReadCredential:
    """A source's read token, bound to the source's base URL: `MarketFetcher` sends it only to
    URLs under `base`, its scheme, host, port and path prefix included."""

    base: MarketUrl
    token: ReadToken

    def covers(self, url: str) -> bool:
        # The URL as httpx sends it, dot segments resolved: `<base>../other/` is not under it.
        # Nothing EpicStaff fetches has a percent escape after the base (`MarketPath` allows
        # none), and a host may decode `%2e%2e` into `..` after this check.
        sent = str(httpx.URL(url))
        return sent.startswith(self.base.base) and "%" not in sent[len(self.base.base) :]

    def __repr__(self) -> str:
        return f"MarketReadCredential(base={self.base.base!r}, token={_MASK})"


def seal_read_token(token: ReadToken) -> SealedValue:
    """The token encrypted for `MarketSource.read_token_encrypted`, with its last 4 characters
    for `read_token_tail`."""
    return secret_encryption.encrypt(text=token.reveal())


def read_credential_for(source: MarketSource, url: MarketUrl) -> MarketReadCredential | None:
    """The source's read token bound to `url` (its parsed base URL); None without a token.

    Raises:
        MarketError: `market_access_denied`: the stored token can no longer be decrypted (the
            secrets key changed); a Superadmin enters it again.
    """
    if source.read_token_encrypted is None:
        return None
    try:
        text = secret_encryption.decrypt(encryptedtext=source.read_token_encrypted)
    except SecretDecryptionError:
        raise MarketError(
            MarketFailureCode.ACCESS_DENIED,
            "EpicStaff can no longer decrypt this source's read token (the secrets key "
            "changed); enter it again.",
        ) from None
    return MarketReadCredential(base=url, token=ReadToken(text))
