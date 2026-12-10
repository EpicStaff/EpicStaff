"""Adding and removing market sources: preview a market, then pin the key the SuperAdmin saw;
later, confirm a new key the market proposes, and set or remove a private market's read
token."""

from dataclasses import dataclass

from django.db import IntegrityError, transaction
from django.utils import timezone
from epicstaff_plugin.contracts.market import MARKET_FILES, MarketDocument
from epicstaff_plugin.market_signing import MarketFileError, read_market_self_signed
from epicstaff_plugin.signing import PublicKey
from utils.logger import logger

from plugins.audit import (
    log_market_beta_changed,
    log_market_internal_ca_changed,
    log_market_internal_network_changed,
    log_market_key_confirmed,
    log_market_read_token_changed,
    log_market_source_added,
    log_market_source_previewed,
    log_market_source_removed,
    log_market_update_policy_changed,
)
from plugins.configuration.market_internal_networks import internal_networks_enabled
from plugins.development.development_mode import development_mode_on
from plugins.exceptions import MarketError, source_not_found
from plugins.market.market_fetcher import MarketFetcher
from plugins.market.market_internal_ca import ca_certificate_facts
from plugins.market.market_isolated_check import IsolatedMarketCheck
from plugins.market.market_media_service import MEDIA_REFRESH_ERRORS, MarketMediaService
from plugins.market.market_network_access import (
    MarketNetworkAccess,
    checked_ca_certificates,
    internal_ca_refused,
    internal_network_disabled,
    requested_network_access,
)
from plugins.market.market_read_token import (
    MarketReadCredential,
    ReadToken,
    seal_read_token,
)
from plugins.market.market_source_keys import MarketSourceKeys
from plugins.market.market_sync_schedule import MarketSyncSchedule
from plugins.market.market_sync_service import fetch_market_files, verify_market_files
from plugins.market.market_url import MarketUrl
from plugins.models import (
    MarketFailureCode,
    MarketSource,
    MarketSourceKey,
    MarketSourceKeyStatus,
    MarketUpdatePolicy,
)
from plugins.models.plugin import MARKET_SOURCE_DETAIL_FIELDS


class Unchanged:
    """Passed, as the class itself, for a field a request leaves as it is."""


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
        schedule: Queues the first sync of an added source, and a sync after a change.
        keys: Records the keys the market proposes, and pins one a SuperAdmin confirms.
    """

    def __init__(
        self,
        media: MarketMediaService | None = None,
        check: IsolatedMarketCheck | None = None,
        schedule: MarketSyncSchedule | None = None,
        keys: MarketSourceKeys | None = None,
    ):
        self._media = media or MarketMediaService()
        self._check = check or IsolatedMarketCheck()
        self._schedule = schedule or MarketSyncSchedule()
        self._keys = keys or MarketSourceKeys()

    def preview(
        self,
        url_text: str,
        actor,
        read_token: ReadToken | None = None,
        internal_network: bool = False,
        ca_certificates: str | None = None,
    ) -> MarketPreview:
        """Read the market at `url_text` and say who it claims to be. Saves nothing, the read
        token included: it is only sent with the request.

        `market.json` only has to verify with a key it lists itself, active or retiring (a
        market in the middle of a key rotation signs with the key it is replacing): anyone can
        sign such a file, so the SuperAdmin compares the key with what the market's operator
        gave.

        With `internal_network`, the market may be at an internal network address and its
        certificate signed by one of `ca_certificates` (PEM, checked by the serializer).

        Raises:
            MarketError: The address is refused, or the market cannot be read or verified;
                `market_access_denied` when it answers 401 or 403 (a private market, without
                a read token or refusing the one given); `market_internal_network_disabled`
                for `internal_network` while the server does not allow it.
        """
        url = MarketUrl.parse(url_text, allow_http=development_mode_on())
        access = requested_network_access(internal_network, ca_certificates)
        with MarketFetcher(credential=_credential(url, read_token), access=access) as fetcher:
            preview = self._read_market(fetcher, url)
        log_market_source_previewed(
            actor,
            url=url.base,
            key=preview.signing_key,
            read_token=read_token is not None,
            internal_network=access.internal_network,
            ca_certificates=len(_fingerprints(access.ca_certificates)),
        )
        return preview

    def add(
        self,
        url_text: str,
        public_key: PublicKey,
        actor,
        read_token: ReadToken | None = None,
        internal_network: bool = False,
        ca_certificates: str | None = None,
    ) -> MarketSource:
        """Add the market at `url_text`, pinning `public_key`, the key its preview showed.

        index.json and revocations.json are verified with that key too, as a sync verifies them
        (after the same check under hard limits in a child process), and their sequences are
        stored as the baseline no later sync may go below; their listings and revocations are
        not stored until the first sync, which is queued at once. Without that baseline the
        first sync would accept whatever older, still validly signed files the market's host
        served it. Only `public_key` is pinned: any other key market.json lists (a market in
        the middle of a key rotation lists the new one) is recorded as proposed, for a
        SuperAdmin to confirm later. A `read_token` goes with every request and is stored,
        encrypted, with the source; it is kept whatever market.json's `access` says.

        Raises:
            MarketError: `market_source_exists` for an address already added (after
                normalization); `market_access_denied` when the market answers 401 or 403;
                `market_key_changed` when `public_key` no longer
                signs the market's `market.json`; any reading failure `preview` raises; and
                any refusal of index.json or revocations.json a sync records
                (`verify_market_files`, and `market_over_limit` or `market_sync_error` from
                the check), `market_rolled_back` included. Nothing is saved on any of them.
        """
        url = MarketUrl.parse(url_text, allow_http=development_mode_on())
        access = requested_network_access(internal_network, ca_certificates)
        if MarketSource.objects.filter(base_url=url.base).exists():
            raise _source_exists(url)
        # One fetcher, so the six files share one operation's time.
        with MarketFetcher(credential=_credential(url, read_token), access=access) as fetcher:
            preview = self._read_market(fetcher, url)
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
        accepted = verify_market_files(files, preview.market, [public_key], signed_by=public_key)
        token_columns = {}
        if read_token is not None:
            sealed = seal_read_token(read_token)
            token_columns = {
                "read_token_encrypted": sealed.encryptedtext,
                "read_token_tail": sealed.tail,
                "read_token_set_at": timezone.now(),
            }
        try:
            with transaction.atomic():
                source = MarketSource.objects.create(
                    base_url=url.base,
                    name=preview.market.name,
                    market_document=preview.market.model_dump(mode="json"),
                    index_sequence=accepted.index.sequence,
                    revocations_sequence=accepted.revocations.sequence,
                    created_by=actor,
                    internal_network=access.internal_network,
                    internal_ca_certificates=access.ca_certificates,
                    **token_columns,
                )
                MarketSourceKey.objects.create(
                    source=source,
                    key_id=public_key.display_id,
                    public_key=public_key.to_text(),
                    pinned_at=timezone.now(),
                    pinned_by=actor,
                )
                proposals = self._keys.record_proposals(source.pk, preview.market, public_key)
        except IntegrityError:
            # Another SuperAdmin added the same address while this one read the market.
            raise _source_exists(url) from None
        log_market_source_added(
            actor,
            source_id=source.pk,
            name=source.name,
            url=source.base_url,
            key=public_key,
            read_token=read_token is not None,
        )
        proposals.log(source.pk)
        self._log_internal_network_change(actor, source, MarketNetworkAccess())
        self._schedule.request(source.pk, actor)
        return source

    def set_internal_network(
        self,
        source_id: int,
        actor,
        internal_network: bool | None = None,
        ca_certificates: str | type[Unchanged] | None = Unchanged,
    ) -> None:
        """Mark the source as on the internal network or not, and set or remove its CA
        certificates; then, when anything changed, log who changed what and queue a sync.

        Clearing `internal_network` removes the CA certificates too: they are trusted only for
        a source on the internal network. Marking a source, or giving it certificates, needs
        the server's switch on; clearing either never does, so a SuperAdmin can always take
        access away.

        Args:
            internal_network: The new flag; None keeps it.
            ca_certificates: PEM text, checked here (`checked_ca_certificates`), None to remove
                them, or `Unchanged`.

        Raises:
            MarketError: `market_source_not_found`; `market_internal_network_disabled` for
                marking a source or giving it certificates while the server does not allow it.
                `market_internal_ca_refused` for certificates for a source that is not, or is no
                longer, on the internal network; `market_internal_ca_invalid` for certificates
                `parse_ca_certificates` refuses.
        """
        if ca_certificates not in (Unchanged, None):
            ca_certificates = checked_ca_certificates(ca_certificates)
        with transaction.atomic():
            source = (
                MarketSource.objects.select_for_update()
                .only("id", "base_url", *_INTERNAL_NETWORK_FIELDS)
                .filter(pk=source_id)
                .first()
            )
            if source is None:
                raise source_not_found()
            before = MarketNetworkAccess(source.internal_network, source.internal_ca_certificates)
            flag = source.internal_network if internal_network is None else internal_network
            certificates = (
                source.internal_ca_certificates if ca_certificates is Unchanged else ca_certificates
            )
            if not flag:
                if ca_certificates not in (Unchanged, None):
                    raise internal_ca_refused()
                certificates = None
            widened = (flag and not before.internal_network) or (
                ca_certificates not in (Unchanged, None)
            )
            if widened and not internal_networks_enabled():
                raise internal_network_disabled()
            source.internal_network = flag
            source.internal_ca_certificates = certificates
            source.save(update_fields=_INTERNAL_NETWORK_FIELDS)
        if self._log_internal_network_change(actor, source, before):
            self._schedule.request(source_id, actor, rerun_if_running=True)

    @staticmethod
    def _log_internal_network_change(
        actor, source: MarketSource, before: MarketNetworkAccess
    ) -> bool:
        """Log what changed from `before`; whether anything did."""
        changed = False
        if source.internal_network != before.internal_network:
            log_market_internal_network_changed(
                actor,
                source_id=source.pk,
                internal_network=source.internal_network,
                previous=before.internal_network,
                url=source.base_url,
            )
            changed = True
        if source.internal_ca_certificates != before.ca_certificates:
            log_market_internal_ca_changed(
                actor,
                source_id=source.pk,
                fingerprints=_fingerprints(source.internal_ca_certificates),
                previous=_fingerprints(before.ca_certificates),
            )
            changed = True
        return changed

    def confirm_key(self, source_id: int, public_key: PublicKey, actor) -> None:
        """Pin `public_key`, a key the source's market proposes, then queue a sync.

        The market announced it in a market.json its pinned key signed; that endorsement is
        all EpicStaff can check, so the SuperAdmin confirms only a fingerprint the market's
        operator gave through another channel. From then on the source's files and packages
        may be signed with it. A sync running meanwhile read the market without the key, so
        another is queued once it ends.

        Raises:
            MarketError: `market_source_not_found`; `market_key_changed` when the market does
                not propose the key now, or the source pins too many keys.
        """
        self._keys.confirm(source_id, public_key, actor)
        log_market_key_confirmed(actor, source_id=source_id, key=public_key)
        self._schedule.request(source_id, actor, rerun_if_running=True)

    def set_read_token(self, source_id: int, token: ReadToken, actor) -> None:
        """Store `token` as the source's read token, replacing any, then queue a sync.

        A market that refused the old token (`market_access_denied`) syncs again with the new
        one; the source need not be added again. A sync running meanwhile used the old token,
        so another is queued once it ends. Logged as `set` or `replaced`, never with the token
        or any part of it.

        Raises:
            MarketError: `market_source_not_found`.
        """
        sealed = seal_read_token(token)
        with transaction.atomic():
            source = self._locked_token_row(source_id)
            change = "set" if source.read_token_encrypted is None else "replaced"
            source.read_token_encrypted = sealed.encryptedtext
            source.read_token_tail = sealed.tail
            source.read_token_set_at = timezone.now()
            source.save(update_fields=_READ_TOKEN_FIELDS)
        log_market_read_token_changed(actor, source_id=source_id, change=change)
        self._schedule.request(source_id, actor, rerun_if_running=True)

    def remove_read_token(self, source_id: int, actor) -> None:
        """Forget the source's read token, if it has one, then queue a sync: a market that
        still asks for one fails it with `market_access_denied`.

        Raises:
            MarketError: `market_source_not_found`.
        """
        with transaction.atomic():
            source = self._locked_token_row(source_id)
            had_token = source.read_token_encrypted is not None
            source.read_token_encrypted = None
            source.read_token_tail = None
            source.read_token_set_at = None
            source.save(update_fields=_READ_TOKEN_FIELDS)
        if had_token:
            log_market_read_token_changed(actor, source_id=source_id, change="removed")
        self._schedule.request(source_id, actor, rerun_if_running=True)

    @staticmethod
    def _locked_token_row(source_id: int) -> MarketSource:
        source = (
            MarketSource.objects.select_for_update()
            .only("id", *_READ_TOKEN_FIELDS)
            .filter(pk=source_id)
            .first()
        )
        if source is None:
            raise source_not_found()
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
            # The keys the source trusted; proposed, withdrawn and retired ones never were.
            keys = [
                PublicKey.from_text(key.public_key)
                for key in source.keys.filter(status=MarketSourceKeyStatus.PINNED)
            ]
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

    def set_include_beta(self, source_id: int, include: bool, actor) -> None:
        """Opt the source in to its beta versions, or out.

        In, the Store lists and installs them and the update offer considers them; automatic
        updates still install stable versions only. Out changes nothing installed: a beta keeps
        running and a later stable version is offered as its update.

        Applies at once to the listings the last sync stored. Turning it on also queues a sync
        (or a rerun of the running one): listings stored before a source recorded its beta
        versions, and the images of plugins with only beta versions, arrive with it. Turning it
        off needs none. Logged with the previous setting, also when it does not change.

        Raises:
            MarketError: `market_source_not_found`.
        """
        with transaction.atomic():
            source = (
                MarketSource.objects.select_for_update()
                .only("id", "include_beta")
                .filter(pk=source_id)
                .first()
            )
            if source is None:
                raise source_not_found()
            previous = source.include_beta
            source.include_beta = include
            source.save(update_fields=["include_beta"])
        log_market_beta_changed(actor, source_id=source_id, include=include, previous=previous)
        if include and not previous:
            self._schedule.request(source_id, actor, rerun_if_running=True)

    def _read_market(self, fetcher: MarketFetcher, url: MarketUrl) -> MarketPreview:
        fetched = fetcher.fetch_market_file(url, MARKET_FILES["market"])
        try:
            verified = read_market_self_signed(fetched.raw, fetched.signature)
        except MarketFileError as error:
            raise MarketError.from_market_file_error(error) from None
        return MarketPreview(url=url, market=verified.document, signing_key=verified.signed_by)


_READ_TOKEN_FIELDS = ["read_token_encrypted", "read_token_tail", "read_token_set_at"]
_INTERNAL_NETWORK_FIELDS = ["internal_network", "internal_ca_certificates"]


def _fingerprints(certificates: str | None) -> list[str]:
    return [facts.fingerprint_sha256 for facts in ca_certificate_facts(certificates)]


def _credential(url: MarketUrl, read_token: ReadToken | None) -> MarketReadCredential | None:
    return None if read_token is None else MarketReadCredential(base=url, token=read_token)


def _source_exists(url: MarketUrl) -> MarketError:
    return MarketError(MarketFailureCode.SOURCE_EXISTS, f"{url.base} is already a market source.")
