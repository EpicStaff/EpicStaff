"""Adding and removing market sources: preview a market, then pin the key the SuperAdmin saw."""

from dataclasses import dataclass

from django.db import IntegrityError, transaction
from epicstaff_plugin.contracts.market import MARKET_FILES, MarketDocument
from epicstaff_plugin.market_signing import MarketFileError, read_market_self_signed
from epicstaff_plugin.signing import PublicKey

from plugins.audit import (
    log_market_source_added,
    log_market_source_previewed,
    log_market_source_removed,
)
from plugins.development.development_mode import development_mode_on
from plugins.exceptions import MarketError
from plugins.market.market_fetcher import MarketFetcher
from plugins.market.market_url import MarketUrl
from plugins.models import MarketFailureCode, MarketSource, MarketSourceKey


@dataclass(frozen=True)
class MarketPreview:
    """What a market's `market.json` says about it, and the key that signed it."""

    url: MarketUrl
    market: MarketDocument
    signing_key: PublicKey


def source_not_found() -> MarketError:
    return MarketError(MarketFailureCode.SOURCE_NOT_FOUND, "Market source not found.")


class MarketSourceService:
    """Preview, add and remove market sources. Deployment-wide; the caller is a SuperAdmin.

    Adding is two stateless steps: `preview` reads the market and shows its signing key,
    `add` reads it again and pins that key only if it still signs the market. Network reads
    happen before any transaction.
    """

    def preview(self, url_text: str, actor) -> MarketPreview:
        """Read the market at `url_text` and say who it claims to be. Saves nothing.

        `market.json` only has to verify with an active key it lists itself: anyone can sign
        such a file, so the SuperAdmin compares the key with what the market's operator gave.

        Raises:
            MarketError: The address is refused, or the market cannot be read or verified.
        """
        url = MarketUrl.parse(url_text, allow_http=development_mode_on())
        preview = self._read_market(url)
        log_market_source_previewed(actor, url=url.base, key=preview.signing_key)
        return preview

    def add(self, url_text: str, public_key: PublicKey, actor) -> MarketSource:
        """Add the market at `url_text`, pinning `public_key`, the key its preview showed.

        Raises:
            MarketError: `market_source_exists` for an address already added (after
                normalization); `market_private_unsupported` for a market only its read
                token's holders may read; `market_key_changed` when `public_key` no longer
                signs the market's `market.json`; any reading failure `preview` raises.
        """
        url = MarketUrl.parse(url_text, allow_http=development_mode_on())
        if MarketSource.objects.filter(base_url=url.base).exists():
            raise _source_exists(url)
        preview = self._read_market(url)
        if preview.market.access == "token":
            raise MarketError(
                MarketFailureCode.PRIVATE_UNSUPPORTED,
                "This market is private: only holders of its read token may read it. "
                "EpicStaff can't read private markets yet.",
            )
        if preview.signing_key != public_key:
            raise MarketError(
                MarketFailureCode.KEY_CHANGED,
                f"The market is now signed with key {preview.signing_key.display_id} "
                f"({preview.signing_key.fingerprint}), not with key {public_key.display_id} "
                f"({public_key.fingerprint}) you confirmed. Nothing was saved: preview the market "
                "again and compare its key with what its operator gave you.",
            )
        try:
            with transaction.atomic():
                source = MarketSource.objects.create(
                    base_url=url.base,
                    name=preview.market.name,
                    market_document=preview.market.model_dump(mode="json"),
                    created_by=actor,
                )
                MarketSourceKey.objects.create(
                    source=source,
                    key_id=public_key.display_id,
                    public_key=public_key.to_text(),
                    pinned_by=actor,
                )
        except IntegrityError:
            # Another SuperAdmin added the same address while this one read the market.
            raise _source_exists(url) from None
        log_market_source_added(
            actor, source_id=source.pk, name=source.name, url=source.base_url, key=public_key
        )
        return source

    def remove(self, source_id: int, actor) -> None:
        """Delete a source with its pinned keys and listings. Installed plugins are untouched.

        Raises:
            MarketError: `market_source_not_found`.
        """
        source = MarketSource.objects.prefetch_related("keys").filter(pk=source_id).first()
        if source is None:
            raise source_not_found()
        keys = [PublicKey.from_text(key.public_key) for key in source.keys.all()]
        name, url = source.name, source.base_url
        source.delete()
        log_market_source_removed(actor, source_id=source_id, name=name, url=url, keys=keys)

    def _read_market(self, url: MarketUrl) -> MarketPreview:
        with MarketFetcher() as fetcher:
            raw, signature = fetcher.fetch_market_file(url, MARKET_FILES["market"])
        try:
            verified = read_market_self_signed(raw, signature)
        except MarketFileError as error:
            raise MarketError.from_market_file_error(error) from None
        return MarketPreview(url=url, market=verified.document, signing_key=verified.signed_by)


def _source_exists(url: MarketUrl) -> MarketError:
    return MarketError(MarketFailureCode.SOURCE_EXISTS, f"{url.base} is already a market source.")
