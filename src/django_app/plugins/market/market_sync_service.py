"""Syncing a market source: download its three files, check that reading them stays within hard
limits (in a child process), verify them with the pinned keys, store; then download the images
the listings name that are not stored yet. Runs in the background worker (`MarketSyncJob`)."""

from collections.abc import Iterable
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
from utils.logger import logger

from plugins.audit import log_market_sync
from plugins.development.development_mode import development_mode_on
from plugins.exceptions import MarketError, source_not_found
from plugins.market.market_fetcher import FetchedMarketFile, FetchedMarketFiles, MarketFetcher
from plugins.market.market_isolated_check import IsolatedMarketCheck
from plugins.market.market_media_service import (
    MAX_MEDIA_SECONDS_PER_RUN,
    MEDIA_REFRESH_ERRORS,
    MarketMediaService,
)
from plugins.market.market_url import MarketUrl
from plugins.models import (
    MarketFailureCode,
    MarketListing,
    MarketSource,
    MarketSourceKeyStatus,
    MarketSyncStatus,
)
from plugins.models.market import MAX_SYNC_ERROR_MESSAGE_LENGTH

# What started a sync, as the log line says: the schedule, or a SuperAdmin's Sync now (or the
# addition of the source).
SYNC_TRIGGER_SCHEDULED = "scheduled"
SYNC_TRIGGER_REQUESTED = "requested"


@dataclass(frozen=True)
class AcceptedMarket:
    """A market's three files, each verified with a pinned key and consistent with each other.

    `index` holds only the entries this EpicStaff can read; `skipped_entry_count` counts the ones
    left out, and `skipped_entries` details the first of them. `dropped_image_count` counts the
    icon and screenshot references left out of plugins that are listed without them.
    """

    market: MarketDocument
    index: MarketIndex
    skipped_entry_count: int
    skipped_entries: tuple[SkippedIndexEntry, ...]
    revocations: RevocationList
    dropped_image_count: int = 0


class MarketSyncService:
    """Replace a source's listings with what its market publishes now, if it all verifies.

    Takes no request: the background job (`MarketSyncJob`) runs it, for the schedule and for a
    SuperAdmin's Sync now alike.

    Args:
        media: Downloads the listings' images after a good sync.
        check: Checks that reading the files stays within hard limits before they are read here.
    """

    def __init__(
        self, media: MarketMediaService | None = None, check: IsolatedMarketCheck | None = None
    ):
        self._media = media or MarketMediaService()
        self._check = check or IsolatedMarketCheck()

    def sync(self, source: MarketSource, actor, trigger: str = SYNC_TRIGGER_SCHEDULED) -> bool:
        """Sync `source` and record the outcome on it; whether the market's files were accepted.

        Every file must verify with a pinned key (a key `market.json` lists but the source has
        not pinned counts for nothing), its trusted comment must name it, and `index.json` must
        name the market `market.json` names. An index entry this EpicStaff cannot read is left
        out and recorded on the source rather than failing the sync. Then the listings are
        replaced in one transaction.
        An index.json or revocations.json whose `sequence` is lower than the one last accepted
        (at the last good sync, or when the source was added), and a revocations.json older
        than the one the index names, are refused (`market_rolled_back`): whoever controls the
        market's host could otherwise serve an older, still validly signed file that brings
        back a version the market withdrew since. The same sequence is accepted: the same file
        served again.
        Before any file is read here, the same reading runs in a child process with hard CPU,
        memory and time limits (`IsolatedMarketCheck`); a file over a limit is refused
        (`market_over_limit`) without ever being parsed in this process.
        Any failure is recorded as the source's `failing` status and code, its listings and
        last good files untouched; it is not raised, and the sync answers False. The network
        reads happen before any transaction, so a slow market holds no lock.
        After a good sync, the images the listings name that are not stored yet are downloaded,
        for at most `MAX_MEDIA_SECONDS_PER_RUN` (`MarketMediaService.fetch_missing`), and the
        images no listing names any more are deleted. An image that fails never fails the sync.

        Args:
            actor: Who to log; None (the system) for the background job.
            trigger: `scheduled` or `requested`, for the log.

        Raises:
            MarketError: `market_source_not_found`: the source was removed during the sync.
        """
        attempted_at = timezone.now()
        try:
            accepted = self._fetch_and_verify(source)
        except MarketError as failure:
            self.record_failure(source.pk, failure, attempted_at, actor, trigger)
            return False
        try:
            self._record_success(source, accepted, attempted_at, actor, trigger)
        except MarketError as failure:
            # Only a rollback is a refused sync; a source removed meanwhile is raised.
            if failure.failure_code != MarketFailureCode.ROLLED_BACK:
                raise
            self.record_failure(source.pk, failure, attempted_at, actor, trigger)
            return False
        self._refresh_media(source)
        return True

    def _refresh_media(self, source: MarketSource) -> None:
        # The listings are committed and the sync is recorded as good: an image is extra, so a
        # failure of the bucket, the database or the source's address must not fail the sync.
        # What was not downloaded is tried again by the next sync; cleanup runs whether the
        # downloads failed or not.
        try:
            run = self._media.fetch_missing(source, MAX_MEDIA_SECONDS_PER_RUN)
        except MEDIA_REFRESH_ERRORS:
            logger.exception("Market source {}: downloading the listings' images failed", source.pk)
        else:
            if run.stored or run.refused or run.left:
                logger.info(
                    "Market source {}: {} images stored, {} refused, {} left for the next sync",
                    source.pk,
                    run.stored,
                    run.refused,
                    run.left,
                )
        try:
            self._media.collect_unreferenced()
        except MEDIA_REFRESH_ERRORS:
            logger.exception("Market source {}: deleting unused images failed", source.pk)

    def _fetch_and_verify(self, source: MarketSource) -> AcceptedMarket:
        # Parsed again rather than trusted as stored: a plain http source stops syncing once
        # development mode is off.
        url = MarketUrl.parse(source.base_url, allow_http=development_mode_on())
        pinned_keys = [
            PublicKey.from_text(key.public_key)
            for key in source.keys.filter(status=MarketSourceKeyStatus.PINNED)
        ]
        with MarketFetcher() as fetcher:
            files = fetch_market_files(fetcher, url, ("market", "index", "revocations"))
        self._check.check(files, pinned_keys)
        market = _verified(files["market"], "market", pinned_keys).document
        return verify_market_files(files, market, pinned_keys)

    def _record_success(
        self, source: MarketSource, accepted: AcceptedMarket, attempted_at, actor, trigger: str
    ):
        with transaction.atomic():
            locked = MarketSource.objects.select_for_update().filter(pk=source.pk).first()
            if locked is None:
                raise source_not_found()
            # Compared under the lock, so two syncs cannot each pass against the same old value.
            # `locked.revocations_sequence` is the last list accepted, not the one the index
            # names (`MarketIndex.revocations_sequence`, checked by verify_market_files).
            _assert_not_rolled_back("index.json", accepted.index.sequence, locked.index_sequence)
            _assert_not_rolled_back(
                "revocations.json", accepted.revocations.sequence, locked.revocations_sequence
            )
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
            locked.remember_revocations(accepted.revocations)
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
                    "revocations",
                ]
            )
        log_market_sync(
            actor,
            source_id=source.pk,
            trigger=trigger,
            index_sequence=accepted.index.sequence,
            listings=len(accepted.index.plugins),
            skipped_entry_count=accepted.skipped_entry_count,
            previous_name=previous_name,
            name=accepted.market.name,
        )
        if accepted.dropped_image_count:
            logger.warning(
                "Market source {} ({}): {} image references left out, as this EpicStaff cannot "
                "use them; their plugins are listed without them",
                source.pk,
                accepted.market.name,
                accepted.dropped_image_count,
            )

    def record_failure(
        self,
        source_id: int,
        failure: MarketError,
        attempted_at,
        actor,
        trigger: str = SYNC_TRIGGER_SCHEDULED,
    ) -> None:
        """Record `failure` as the outcome of the sync attempted at `attempted_at`: `failing`,
        with its code and message; the listings and the last good files stay.

        Raises:
            MarketError: `market_source_not_found`: the source is gone.
        """
        message = failure.describe()[:MAX_SYNC_ERROR_MESSAGE_LENGTH]
        updated = MarketSource.objects.filter(pk=source_id).update(
            sync_status=MarketSyncStatus.FAILING,
            last_sync_attempt_at=attempted_at,
            sync_error_code=failure.failure_code,
            sync_error_message=message,
        )
        if not updated:
            raise source_not_found()
        log_market_sync(
            actor,
            source_id=source_id,
            trigger=trigger,
            failure_code=failure.failure_code,
            failure_message=message,
        )


def fetch_market_files(
    fetcher: MarketFetcher, url: MarketUrl, kinds: Iterable[MarketFileKind]
) -> FetchedMarketFiles:
    """Download the market's files of `kinds` and their signatures, in that order; nothing is
    verified or parsed.

    Raises:
        MarketError: `market_unreachable` or `market_file_too_large`.
    """
    return {kind: fetcher.fetch_market_file(url, MARKET_FILES[kind]) for kind in kinds}


def verify_market_files(
    files: FetchedMarketFiles, market: MarketDocument, pinned_keys: list[PublicKey]
) -> AcceptedMarket:
    """Verify the fetched index.json and revocations.json with `pinned_keys`, and check them
    against `market` (already verified) and against each other.

    A sync and the addition of a source verify these two files alike, each after
    `IsolatedMarketCheck` showed reading them stays within its limits. An index entry this
    EpicStaff cannot read is left out (`AcceptedMarket.skipped_entries`), not refused.

    Raises:
        MarketError: `market_invalid` (also either file naming another market than `market`),
            `market_signature_invalid`, `market_protocol_unsupported`, or `market_rolled_back`:
            the revocations.json served is older than the one the index names
            (`MarketIndex.revocations_sequence`), an old list served next to a current index.
    """
    verified_index = _verified(files["index"], "index", pinned_keys)
    revocations = _verified(files["revocations"], "revocations", pinned_keys).document
    index = verified_index.document
    for file_name, kind, named in (
        ("index.json", "index", index.market),
        ("revocations.json", "revocations", revocations.market),
    ):
        if named != market.name:
            raise MarketError(
                MarketFailureCode.INVALID,
                f"{file_name} names the market {named!r}, but market.json names it "
                f"{market.name!r}.",
                [Problem(f"{kind}.market", f"is {named!r}, but the market is {market.name!r}")],
            )
    if revocations.rolled_back_for(index):
        raise MarketError(
            MarketFailureCode.ROLLED_BACK,
            f"revocations.json sequence {revocations.sequence} is older than the "
            f"{index.revocations_sequence} the index names: an old list served next to the "
            "current index would bring back versions the market revoked since.",
        )
    return AcceptedMarket(
        market=market,
        index=index,
        skipped_entry_count=verified_index.skipped_entry_count,
        skipped_entries=verified_index.skipped_entries,
        revocations=revocations,
        dropped_image_count=verified_index.dropped_image_count,
    )


def _assert_not_rolled_back(file_name: str, sequence: int, accepted_sequence: int | None) -> None:
    if accepted_sequence is not None and sequence < accepted_sequence:
        raise MarketError(
            MarketFailureCode.ROLLED_BACK,
            f"The market served {file_name} with sequence {sequence}, lower than {accepted_sequence}, "
            f"the sequence of the last {file_name} EpicStaff accepted from it. A market never "
            "lowers it; an older file may be served to bring back versions the market withdrew. "
            "The last good listing is kept.",
        )


def _verified(
    fetched: FetchedMarketFile, kind: MarketFileKind, pinned_keys: list[PublicKey]
) -> Verified:
    try:
        return read_market_file(kind, fetched.raw, fetched.signature, pinned_keys)
    except MarketFileError as error:
        raise MarketError.from_market_file_error(error) from None
