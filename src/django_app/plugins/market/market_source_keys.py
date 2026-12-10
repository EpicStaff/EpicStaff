"""One market source's keys: which it trusts, which its market proposes, and their changes.

A market rotates its key by listing the new key next to the old one in a market.json the old
key signs. EpicStaff never trusts that new key by itself: it records it as `proposed`, and only
a Superadmin's confirmation pins it. Until then no file, package or check verifies with it.
Only a fully accepted sync takes trust or a proposal away: it marks the old key `retired` and
an unlisted proposal `withdrawn`. Neither is ever trusted again; both rows stay, so a replayed
file signed by a retired key is named as such, and a proposal that comes back is not emailed
about twice.
"""

from dataclasses import dataclass

from django.db import transaction
from django.utils import timezone
from epicstaff_plugin.contracts.market import MARKET_FILES, MarketDocument, MarketFileKind
from epicstaff_plugin.market_signing import MarketFileError
from epicstaff_plugin.signing import PublicKey

from plugins.audit import log_market_key_proposed
from plugins.exceptions import MarketError, source_not_found
from plugins.market.market_alerts import email_time
from plugins.market.market_check_child import MAX_PINNED_KEYS
from plugins.models import MarketFailureCode, MarketSource, MarketSourceKey, MarketSourceKeyStatus

# Appended to the refusal of a market.json signed by a key the source neither pins nor was
# proposed: what a Superadmin can do when a market finished a rotation this EpicStaff missed.
UNKNOWN_MARKET_KEY_HINT = (
    "If the market replaced its key and you never saw a 'New key' notice, ask its operator "
    "for the new fingerprint; you will have to remove and re-add the source."
)


@dataclass(frozen=True)
class KeyProposalChanges:
    """The keys `MarketSourceKeys.record_proposals` made proposed (new, withdrawn before or
    retired before), each with the pinned key that endorsed it."""

    proposed: tuple[tuple[PublicKey, PublicKey], ...] = ()

    def log(self, source_id: int) -> None:
        """Write the audit lines; call it once the changes are committed."""
        for key, endorsed_by in self.proposed:
            log_market_key_proposed(source_id=source_id, key=key, endorsed_by=endorsed_by)


class MarketSourceKeys:
    """The expert on one source's key set; deployment-wide, like the source.

    Trust is per source and ignores the status a market gives its keys: a file must verify
    with a key the source pins and the verified market.json lists (`trusted_keys`). Every
    change of the set locks the source row first, as the sync's record and the source's
    removal do, so a confirmation and a sync never interleave.
    """

    def trusted_keys(self, market: MarketDocument, pinned: list[PublicKey]) -> list[PublicKey]:
        """The pinned keys `market` lists, in any status, compared by public key.

        A pinned key the current market.json no longer lists verifies no market file, even
        before a sync retires it.
        """
        listed = _listed(market)
        return [key for key in pinned if key.to_text() in listed]

    def record_proposals(
        self, source_id: int, market: MarketDocument, endorsed_by: PublicKey
    ) -> KeyProposalChanges:
        """Propose every key `market` lists that the source neither pins nor proposes.

        Called as soon as `market` verified with a pinned key (`endorsed_by`), whether or not
        the rest of the sync is accepted, so a Superadmin learns of a new key even when the
        market already signs its index with it. Never withdraws anything: only an accepted
        sync does (`withdraw_unlisted`). A key proposed before keeps its row and its
        `proposed_at`. A withdrawn proposal listed again is proposed again with its
        `notified_at`, so it is not emailed about twice; a retired key listed again is a new
        proposal, emailed again. Bounded by the market's own cap on keys (`MAX_SIGNING_KEYS`).
        Runs in a transaction of its own, or in the caller's.

        Returns:
            The changes, for the caller to log once they are committed.

        Raises:
            MarketError: `market_source_not_found`.
        """
        listed = {
            key.parsed_public_key.to_text(): key.parsed_public_key for key in market.signing_keys
        }
        with transaction.atomic():
            _lock(source_id)
            rows = {
                row.public_key: row
                for row in MarketSourceKey.objects.filter(source_id=source_id).only(
                    "id", "public_key", "status"
                )
            }
            now = timezone.now()
            new = [key for text, key in listed.items() if text not in rows]
            MarketSourceKey.objects.bulk_create(
                MarketSourceKey(
                    source_id=source_id,
                    key_id=key.display_id,
                    public_key=key.to_text(),
                    status=MarketSourceKeyStatus.PROPOSED,
                    proposed_at=now,
                    endorsed_by_key_id=endorsed_by.display_id,
                )
                for key in new
            )
            returning = {
                text: row
                for text, row in rows.items()
                if text in listed
                and row.status in (MarketSourceKeyStatus.WITHDRAWN, MarketSourceKeyStatus.RETIRED)
            }
            # A withdrawn proposal keeps `notified_at`: its Superadmins were told already.
            MarketSourceKey.objects.filter(
                pk__in=[
                    row.pk
                    for row in returning.values()
                    if row.status == MarketSourceKeyStatus.WITHDRAWN
                ]
            ).update(
                status=MarketSourceKeyStatus.PROPOSED, endorsed_by_key_id=endorsed_by.display_id
            )
            MarketSourceKey.objects.filter(
                pk__in=[
                    row.pk
                    for row in returning.values()
                    if row.status == MarketSourceKeyStatus.RETIRED
                ]
            ).update(
                status=MarketSourceKeyStatus.PROPOSED,
                proposed_at=now,
                endorsed_by_key_id=endorsed_by.display_id,
                notified_at=None,
            )
        proposed = [*new, *(listed[text] for text in returning)]
        return KeyProposalChanges(proposed=tuple((key, endorsed_by) for key in proposed))

    def withdraw_unlisted(
        self, locked_source: MarketSource, market: MarketDocument
    ) -> list[PublicKey]:
        """Mark `withdrawn` the proposals `market` no longer lists.

        Call it inside the transaction that records a fully accepted sync, with the source row
        locked, so a market.json the host serves next to files that are refused withdraws
        nothing. The row keeps its `notified_at`.

        Returns:
            The withdrawn keys, for the caller to log once the sync is committed.
        """
        listed = _listed(market)
        withdrawn = [
            row
            for row in MarketSourceKey.objects.filter(
                source=locked_source, status=MarketSourceKeyStatus.PROPOSED
            ).only("id", "public_key")
            if row.public_key not in listed
        ]
        MarketSourceKey.objects.filter(pk__in=[row.pk for row in withdrawn]).update(
            status=MarketSourceKeyStatus.WITHDRAWN
        )
        return [PublicKey.from_text(row.public_key) for row in withdrawn]

    def retire_unlisted(
        self, locked_source: MarketSource, market: MarketDocument, signed_by: PublicKey
    ) -> list[PublicKey]:
        """Mark `retired` the pinned keys `market` does not list that were pinned before
        `signed_by`; a retired key verifies nothing from then on.

        Call it inside the transaction that records a fully accepted sync, with the source row
        locked. A newer key retires an older one (a market finishing its rotation), never the
        reverse: market.json carries no sequence, so a host replaying an older market.json the
        old key signed must not strip a key a Superadmin confirmed since. Pinned keys are
        ordered by `(pinned_at, id)`.

        Returns:
            The retired keys, for the caller to log once the sync is committed.

        Raises:
            ValueError: `signed_by` is not a key the source pins and `market` lists. The SDK's
                signer rule (market.json's signer must be listed in it) and the sync's
                verification with the pinned keys make that impossible; retiring anyway could
                leave the source with no key.
        """
        listed = _listed(market)
        pinned = list(
            MarketSourceKey.objects.filter(
                source=locked_source, status=MarketSourceKeyStatus.PINNED
            ).order_by("pinned_at", "id")
        )
        signer = next((row for row in pinned if row.public_key == signed_by.to_text()), None)
        if signer is None or signer.public_key not in listed:
            raise ValueError(
                f"market.json's signer {signed_by.display_id} must be a pinned key it lists"
            )
        retired = [
            row
            for row in pinned
            if row.public_key not in listed
            and (row.pinned_at, row.pk) < (signer.pinned_at, signer.pk)
        ]
        MarketSourceKey.objects.filter(pk__in=[row.pk for row in retired]).update(
            status=MarketSourceKeyStatus.RETIRED, retired_at=timezone.now()
        )
        return [PublicKey.from_text(row.public_key) for row in retired]

    def confirm(self, source_id: int, public_key: PublicKey, actor) -> MarketSourceKey:
        """Pin `public_key`, which the source's market proposes, for `actor`.

        Raises:
            MarketError: `market_source_not_found`; `market_key_changed` when the key is not
                proposed now (never proposed, withdrawn by a sync meanwhile, or already
                confirmed), or when the source already pins `MAX_PINNED_KEYS` keys, the most
                the market check reads.
        """
        with transaction.atomic():
            _lock(source_id)
            proposal = MarketSourceKey.objects.filter(
                source_id=source_id,
                status=MarketSourceKeyStatus.PROPOSED,
                public_key=public_key.to_text(),
            ).first()
            if proposal is None:
                raise MarketError(
                    MarketFailureCode.KEY_CHANGED,
                    f"The market does not propose key {public_key.display_id} any more; reload "
                    "the page and compare the fingerprint again.",
                )
            pinned = MarketSourceKey.objects.filter(
                source_id=source_id, status=MarketSourceKeyStatus.PINNED
            ).count()
            if pinned >= MAX_PINNED_KEYS:
                raise MarketError(
                    MarketFailureCode.KEY_CHANGED,
                    f"Key {public_key.display_id} was not confirmed: this source already pins "
                    f"{pinned} keys, the most EpicStaff checks a market with. Remove the source "
                    "and add it again.",
                )
            proposal.status = MarketSourceKeyStatus.PINNED
            proposal.pinned_at = timezone.now()
            proposal.pinned_by = actor
            proposal.save(update_fields=["status", "pinned_at", "pinned_by"])
        return proposal

    def explain_unknown_key(
        self, source_id: int, kind: MarketFileKind, error: MarketFileError
    ) -> MarketError:
        """Translate the SDK's refusal of one of the source's files during a sync.

        A file signed by a key the market proposed and no Superadmin confirmed yet is
        `market_key_unconfirmed`, naming the key. A file signed by a key the source retired is
        an outdated file the host still serves. Any other refusal is what
        `MarketError.from_market_file_error` makes of it, and a market.json signed by a key
        the source knows nothing of says what to do when the market replaced its key.
        """
        known = None
        if error.code == "unknown_key" and error.key_id is not None:
            known = (
                MarketSourceKey.objects.filter(
                    source_id=source_id,
                    status__in=[MarketSourceKeyStatus.PROPOSED, MarketSourceKeyStatus.RETIRED],
                    key_id=error.key_id,
                )
                .only("public_key", "status", "retired_at")
                .first()
            )
        file_name = MARKET_FILES[kind].name
        if known is not None and known.status == MarketSourceKeyStatus.PROPOSED:
            key = PublicKey.from_text(known.public_key)
            return MarketError(
                MarketFailureCode.KEY_UNCONFIRMED,
                f"{file_name} is signed with key {key.display_id} ({key.fingerprint}), the new "
                "key the market proposed, which no Superadmin has confirmed. Confirm it on the "
                "Sources page only if the market's operator gave you this fingerprint through "
                "another channel. The last good listing is kept.",
            )
        if known is not None:
            return MarketError(
                MarketFailureCode.SIGNATURE_INVALID,
                f"{file_name} is signed with key {error.key_id}, which this source retired on "
                f"{email_time(known.retired_at)}; the host is serving an outdated {file_name}. "
                "The last good listing is kept.",
            )
        failure = MarketError.from_market_file_error(error)
        if kind == "market" and error.code == "unknown_key":
            return MarketError(failure.failure_code, f"{failure.message} {UNKNOWN_MARKET_KEY_HINT}")
        return failure


def _listed(market: MarketDocument) -> set[str]:
    return {key.parsed_public_key.to_text() for key in market.signing_keys}


def _lock(source_id: int) -> None:
    if not list(MarketSource.objects.select_for_update().filter(pk=source_id).values_list("pk")):
        raise source_not_found()
