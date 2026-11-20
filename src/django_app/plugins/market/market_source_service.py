"""Adding and removing market sources: preview a market, then pin the key the SuperAdmin saw."""

from dataclasses import dataclass

from django.db import IntegrityError, transaction
from epicstaff_plugin.contracts.market import MARKET_FILES, MarketDocument
from epicstaff_plugin.market_signing import MarketFileError, read_market_self_signed
from epicstaff_plugin.signing import PublicKey
from utils.logger import logger

from plugins.audit import (
    log_market_source_added,
    log_market_source_previewed,
    log_market_source_removed,
    log_market_update_policy_changed,
)
from plugins.development.development_mode import development_mode_on
from plugins.exceptions import MarketError, source_not_found
from plugins.market.market_fetcher import MarketFetcher
from plugins.market.market_isolated_check import IsolatedMarketCheck
from plugins.market.market_media_service import MEDIA_REFRESH_ERRORS, MarketMediaService
from plugins.market.market_sync_schedule import MarketSyncSchedule
from plugins.market.market_sync_service import fetch_market_files, verify_market_files
from plugins.market.market_url import MarketUrl
from plugins.models import MarketFailureCode, MarketSource, MarketSourceKey, MarketUpdatePolicy
from plugins.models.plugin import MARKET_SOURCE_DETAIL_FIELDS


@dataclass(frozen=True)
class MarketPreview:
    """What a market's `market.json` says about it, and the key that signed it."""

    url: MarketUrl
    market: MarketDocument
    signing_key: PublicKey


class MarketSourceService:
    """Preview, add and remove market sources, and set their update policy. Deployment-wide; the
    caller is a SuperAdmin.

    Adding is two stateless steps: `preview` reads the market and shows its signing key,
    `add` reads it again and pins that key only if it still signs the market. Network reads
    happen before any transaction.

    Args:
        media: Deletes the images a removed source's listings alone named.
        check: Checks that reading index.json and revocations.json stays within hard limits
            before they are read here.
        schedule: Queues the first sync of an added source.
    """

    def __init__(
        self,
        media: MarketMediaService | None = None,
        check: IsolatedMarketCheck | None = None,
        schedule: MarketSyncSchedule | None = None,
    ):
        self._media = media or MarketMediaService()
        self._check = check or IsolatedMarketCheck()
        self._schedule = schedule or MarketSyncSchedule()

    def preview(self, url_text: str, actor) -> MarketPreview:
        """Read the market at `url_text` and say who it claims to be. Saves nothing.

        `market.json` only has to verify with an active key it lists itself: anyone can sign
        such a file, so the SuperAdmin compares the key with what the market's operator gave.

        Raises:
            MarketError: The address is refused, or the market cannot be read or verified.
        """
        url = MarketUrl.parse(url_text, allow_http=development_mode_on())
        with MarketFetcher() as fetcher:
            preview = self._read_market(fetcher, url)
        log_market_source_previewed(actor, url=url.base, key=preview.signing_key)
        return preview

    def add(self, url_text: str, public_key: PublicKey, actor) -> MarketSource:
        """Add the market at `url_text`, pinning `public_key`, the key its preview showed.

        index.json and revocations.json are verified with that key too, as a sync verifies them
        (after the same check under hard limits in a child process), and their sequences are
        stored as the baseline no later sync may go below; their listings and revocations are
        not stored until the first sync, which is queued at once. Without that baseline the
        first sync would accept whatever older, still validly signed files the market's host
        served it.

        Raises:
            MarketError: `market_source_exists` for an address already added (after
                normalization); `market_private_unsupported` for a market only its read
                token's holders may read; `market_key_changed` when `public_key` no longer
                signs the market's `market.json`; any reading failure `preview` raises; and
                any refusal of index.json or revocations.json a sync records
                (`verify_market_files`, and `market_over_limit` or `market_sync_error` from
                the check), `market_rolled_back` included. Nothing is saved on any of them.
        """
        url = MarketUrl.parse(url_text, allow_http=development_mode_on())
        if MarketSource.objects.filter(base_url=url.base).exists():
            raise _source_exists(url)
        # One fetcher, so the six files share one operation's time.
        with MarketFetcher() as fetcher:
            preview = self._read_market(fetcher, url)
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
                    f"({public_key.fingerprint}) you confirmed. Nothing was saved: preview the "
                    "market again and compare its key with what its operator gave you.",
                )
            files = fetch_market_files(fetcher, url, ("index", "revocations"))
        # market.json verified with the confirmed key: the key now pinned.
        self._check.check(files, [public_key])
        accepted = verify_market_files(files, preview.market, [public_key])
        try:
            with transaction.atomic():
                source = MarketSource.objects.create(
                    base_url=url.base,
                    name=preview.market.name,
                    market_document=preview.market.model_dump(mode="json"),
                    index_sequence=accepted.index.sequence,
                    revocations_sequence=accepted.revocations.sequence,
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
        self._schedule.request(source.pk, actor)
        return source

    def remove(self, source_id: int, actor) -> None:
        """Delete a source with its pinned keys and listings.

        Plugins installed from it keep running: they lose the link to the source and keep its
        URL, so they still show where they came from and stay bound to that market. Their
        revocation warnings stay too: each `PluginRevocationNotice` keeps a copy of the source's
        name and URL. A package from it waiting for review keeps the URL too, and can no longer
        be approved. Once the
        removal is committed, the images no other source's listing names are deleted.

        Raises:
            MarketError: `market_source_not_found`.
        """
        with transaction.atomic():
            # The source row first, as an install and an approval take it: deleting the source
            # then updates its plugins' and packages' rows (SET_NULL), and an install or
            # approval waiting on this lock finds the source gone once this commits.
            source = (
                MarketSource.objects.select_for_update()
                .defer(*MARKET_SOURCE_DETAIL_FIELDS)
                .filter(pk=source_id)
                .first()
            )
            if source is None:
                raise source_not_found()
            keys = [PublicKey.from_text(key.public_key) for key in source.keys.all()]
            name, url = source.name, source.base_url
            bound_plugins = source.installed_plugins.count()
            source.delete()
        log_market_source_removed(
            actor, source_id=source_id, name=name, url=url, keys=keys, bound_plugins=bound_plugins
        )
        # The source is gone whatever happens to its images: a bucket or database failure must
        # not answer the removal with an error. A row is deleted only once its file is, so the
        # next sync or removal collects whatever is left.
        try:
            self._media.collect_unreferenced()
        except MEDIA_REFRESH_ERRORS:
            logger.exception("Deleting the images of removed market source {} failed", source_id)

    def set_update_policy(self, source_id: int, policy: MarketUpdatePolicy, actor) -> None:
        """Set whether the source's newer releases wait for review (`manual`) or install by
        themselves when they bring nothing new to approve (`automatic`).

        Applies from the next sync on: an automatic upgrade already started goes on. Logged
        with the previous policy, also when it does not change.

        Raises:
            MarketError: `market_source_not_found`.
        """
        with transaction.atomic():
            source = (
                MarketSource.objects.select_for_update()
                .only("id", "update_policy")
                .filter(pk=source_id)
                .first()
            )
            if source is None:
                raise source_not_found()
            previous = source.update_policy
            source.update_policy = policy
            source.save(update_fields=["update_policy"])
        log_market_update_policy_changed(
            actor, source_id=source_id, policy=policy, previous=previous
        )

    def _read_market(self, fetcher: MarketFetcher, url: MarketUrl) -> MarketPreview:
        fetched = fetcher.fetch_market_file(url, MARKET_FILES["market"])
        try:
            verified = read_market_self_signed(fetched.raw, fetched.signature)
        except MarketFileError as error:
            raise MarketError.from_market_file_error(error) from None
        return MarketPreview(url=url, market=verified.document, signing_key=verified.signed_by)


def _source_exists(url: MarketUrl) -> MarketError:
    return MarketError(MarketFailureCode.SOURCE_EXISTS, f"{url.base} is already a market source.")
