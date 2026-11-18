"""Syncing a market source: read its three files, verify them with the pinned keys, store."""

from dataclasses import dataclass

from django.db import transaction
from django.utils import timezone
from epicstaff_plugin.contracts.market import (
    MARKET_FILES,
    MarketDocument,
    MarketFileKind,
    MarketIndex,
    RevocationList,
    SkippedIndexEntry,
)
from epicstaff_plugin.market_signing import MarketFileError, Verified, read_market_file
from epicstaff_plugin.problems import Problem
from epicstaff_plugin.signing import PublicKey

from plugins.audit import log_market_sync
from plugins.development.development_mode import development_mode_on
from plugins.exceptions import MarketError
from plugins.market.market_fetcher import MarketFetcher
from plugins.market.market_source_service import source_not_found
from plugins.market.market_url import MarketUrl
from plugins.models import (
    MarketFailureCode,
    MarketListing,
    MarketSource,
    MarketSourceKeyStatus,
    MarketSyncStatus,
)
from plugins.models.market import MAX_SYNC_ERROR_MESSAGE_LENGTH


@dataclass(frozen=True)
class AcceptedMarket:
    """A market's three files, each verified with a pinned key and consistent with each other.

    `index` holds only the entries this EpicStaff can read; `skipped_entry_count` counts the ones
    left out, and `skipped_entries` details the first of them.
    """

    market: MarketDocument
    index: MarketIndex
    skipped_entry_count: int
    skipped_entries: tuple[SkippedIndexEntry, ...]
    revocations: RevocationList


class MarketSyncService:
    """Replace a source's listings with what its market publishes now, if it all verifies.

    Takes no request, so a periodic job can run it as well as the SuperAdmin's Sync now.
    """

    def sync(self, source: MarketSource, actor) -> None:
        """Sync `source` and record the outcome on it.

        Every file must verify with a pinned key (a key `market.json` lists but the source has
        not pinned counts for nothing), its trusted comment must name it, and `index.json` must
        name the market `market.json` names. An index entry this EpicStaff cannot read is left
        out and recorded on the source rather than failing the sync. Then the listings are
        replaced in one transaction.
        Any failure is recorded as the source's `failing` status and code, its listings and
        last good files untouched; it is not raised. The network reads happen before any
        transaction, so a slow market holds no lock.

        Raises:
            MarketError: `market_source_not_found`: the source was removed during the sync.
        """
        attempted_at = timezone.now()
        try:
            accepted = self._fetch_and_verify(source)
        except MarketError as failure:
            self._record_failure(source, failure, attempted_at, actor)
            return
        self._record_success(source, accepted, attempted_at, actor)

    def _fetch_and_verify(self, source: MarketSource) -> AcceptedMarket:
        # Parsed again rather than trusted as stored: a plain http source stops syncing once
        # development mode is off.
        url = MarketUrl.parse(source.base_url, allow_http=development_mode_on())
        pinned_keys = [
            PublicKey.from_text(key.public_key)
            for key in source.keys.filter(status=MarketSourceKeyStatus.PINNED)
        ]
        with MarketFetcher() as fetcher:
            market = _verified(fetcher, url, "market", pinned_keys).document
            verified_index = _verified(fetcher, url, "index", pinned_keys)
            revocations = _verified(fetcher, url, "revocations", pinned_keys).document
        index = verified_index.document
        if index.market != market.name:
            raise MarketError(
                MarketFailureCode.INVALID,
                f"index.json names the market {index.market!r}, but market.json names it "
                f"{market.name!r}.",
                [
                    Problem(
                        "index.market", f"is {index.market!r}, but the market is {market.name!r}"
                    )
                ],
            )
        if revocations.market != market.name:
            raise MarketError(
                MarketFailureCode.INVALID,
                f"revocations.json names the market {revocations.market!r}, but market.json names "
                f"it {market.name!r}.",
                [
                    Problem(
                        "revocations.market",
                        f"is {revocations.market!r}, but the market is {market.name!r}",
                    )
                ],
            )
        return AcceptedMarket(
            market=market,
            index=index,
            skipped_entry_count=verified_index.skipped_entry_count,
            skipped_entries=verified_index.skipped_entries,
            revocations=revocations,
        )

    def _record_success(self, source: MarketSource, accepted: AcceptedMarket, attempted_at, actor):
        with transaction.atomic():
            locked = MarketSource.objects.select_for_update().filter(pk=source.pk).first()
            if locked is None:
                raise source_not_found()
            MarketListing.objects.replace_for_source(locked, accepted.index, attempted_at)
            previous_name = locked.name
            locked.name = accepted.market.name
            locked.market_document = accepted.market.model_dump(mode="json")
            locked.sync_status = MarketSyncStatus.OK
            locked.last_sync_attempt_at = attempted_at
            locked.last_sync_success_at = timezone.now()
            locked.sync_error_code = None
            locked.sync_error_message = None
            locked.index_sequence = accepted.index.sequence
            locked.index_generated_at = accepted.index.generated_at
            locked.index_expires_at = accepted.index.expires_at
            locked.revocations_sequence = accepted.revocations.sequence
            locked.remember_skipped_entries(accepted.skipped_entry_count, accepted.skipped_entries)
            locked.save(
                update_fields=[
                    "name",
                    "market_document",
                    "sync_status",
                    "last_sync_attempt_at",
                    "last_sync_success_at",
                    "sync_error_code",
                    "sync_error_message",
                    "index_sequence",
                    "index_generated_at",
                    "index_expires_at",
                    "revocations_sequence",
                    "skipped_entry_count",
                    "skipped_entries",
                ]
            )
        log_market_sync(
            actor,
            source_id=source.pk,
            index_sequence=accepted.index.sequence,
            listings=len(accepted.index.plugins),
            skipped_entry_count=accepted.skipped_entry_count,
            previous_name=previous_name,
            name=accepted.market.name,
        )

    def _record_failure(self, source: MarketSource, failure: MarketError, attempted_at, actor):
        message = failure.describe()[:MAX_SYNC_ERROR_MESSAGE_LENGTH]
        updated = MarketSource.objects.filter(pk=source.pk).update(
            sync_status=MarketSyncStatus.FAILING,
            last_sync_attempt_at=attempted_at,
            sync_error_code=failure.failure_code,
            sync_error_message=message,
        )
        if not updated:
            raise source_not_found()
        log_market_sync(
            actor, source_id=source.pk, failure_code=failure.failure_code, failure_message=message
        )


def _verified(
    fetcher: MarketFetcher, url: MarketUrl, kind: MarketFileKind, pinned_keys: list[PublicKey]
) -> Verified:
    raw, signature = fetcher.fetch_market_file(url, MARKET_FILES[kind])
    try:
        return read_market_file(kind, raw, signature, pinned_keys)
    except MarketFileError as error:
        raise MarketError.from_market_file_error(error) from None
