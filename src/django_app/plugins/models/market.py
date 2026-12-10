"""Plugin market sources: the markets a deployment reads plugin listings from, the listings
themselves and the images they show.

Deployment-wide, not organization-owned, like `Plugin`: only SuperAdmins change them. Every
signed-in person may browse the listings (the Store); what one organization has added is
computed per request (`MarketListingQuerySet.with_organization_status`), never stored here.
"""

import re
from collections.abc import Sequence
from datetime import datetime

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models import Count, Exists, OuterRef, Prefetch, Q, Subquery
from django.db.models.functions import Lower
from epicstaff_plugin.contracts.manifest import SEMVER_PATTERN
from epicstaff_plugin.contracts.market import (
    ALL_VERSIONS,
    MEDIA_KINDS,
    MarketIndex,
    RevocationList,
    SkippedIndexEntry,
    format_timestamp,
)
from epicstaff_plugin.contracts.versions import version_key
from epicstaff_plugin.market_signing import MAX_DETAILED_SKIPPED_ENTRIES, MAX_PROBLEMS_PER_ENTRY

from plugins.models.enums import (
    MarketFailureCode,
    MarketSourceKeyStatus,
    MarketSyncActivity,
    MarketSyncStatus,
    MarketUpdatePolicy,
)
from plugins.models.grant import PluginGrant
from plugins.models.plugin import Plugin

# One upsert statement per this many listings: an index may list thousands of plugins.
LISTING_UPSERT_BATCH_SIZE = 500
# What the sync stores about a failure; longer messages are cut.
MAX_SYNC_ERROR_MESSAGE_LENGTH = 2000
# What the sync stores about the index entries it left out; `skipped_entry_count` counts them all.
# The SDK already limits what it reports to these; the row is capped again so that it stays
# bounded whatever the SDK hands over. The text comes from the market, so each piece is cut too.
MAX_STORED_SKIPPED_ENTRIES = MAX_DETAILED_SKIPPED_ENTRIES
# The SDK's problems, plus the `and <n> more` problem it adds after them to count the rest.
MAX_STORED_PROBLEMS_PER_SKIPPED_ENTRY = MAX_PROBLEMS_PER_ENTRY + 1
MAX_SKIPPED_PROBLEM_MESSAGE_LENGTH = 500
# A plugin id, a version and a problem's location.
MAX_SKIPPED_ENTRY_LABEL_LENGTH = 200


# The channels a source offers when a Superadmin has not opted it in to beta versions, and the
# only channel an automatic update ever installs.
STABLE_CHANNEL_ONLY = ("stable",)
STABLE_AND_BETA_CHANNELS = ("stable", "beta")


_SEMVER = re.compile(SEMVER_PATTERN)


def may_install_automatically(version: str, channel: str) -> bool:
    """Whether an automatic update may install `version`: published on the stable channel and a
    SemVer release, whatever the channel says. A market built by hand can label `1.2.0-rc.1`
    `stable`; a pre-release is always a person's choice."""
    match = _SEMVER.fullmatch(version)
    # The fourth group is the pre-release part (`epicstaff_plugin.contracts.versions`).
    return channel == "stable" and match is not None and match.group(4) is None


def bound_listing_filter(prefix: str = "") -> Q:
    """What makes a listing offer a version of its plugin: a stable version, or a beta one on a
    source opted in to beta versions (`MarketSource.include_beta`).

    Listed or not: the update offer of a plugin installed from the source reads it, so a plugin
    its market unlisted keeps receiving updates. `prefix` is the path from the queried model to
    the listing (`"listings__"` from a source).
    """
    return Q(**{f"{prefix}latest_stable_version__isnull": False}) | Q(
        **{
            f"{prefix}source__include_beta": True,
            f"{prefix}latest_beta_version__isnull": False,
        }
    )


def store_listing_filter(prefix: str = "") -> Q:
    """What makes a listing show in the store, install and have its images fetched: listed, and
    offering a version (`bound_listing_filter`)."""
    return Q(**{f"{prefix}listed": True}) & bound_listing_filter(prefix)


class MarketSourceQuerySet(models.QuerySet):
    def with_admin_details(self) -> "MarketSourceQuerySet":
        """Load what the SuperAdmin's source list shows, in four queries for any number of sources.

        Adds `pinned_key_list` (the pinned keys, oldest first), `proposed_key_list` (the keys
        waiting for confirmation, oldest first) and `listing_count` (the source's listings the
        store shows).
        """
        return (
            self.select_related("created_by")
            # The list never needs the read token itself: `read_token_configured` reads its date.
            .defer("revocations", "read_token_encrypted")
            .annotate(listing_count=Count("listings", filter=store_listing_filter("listings__")))
            .prefetch_related(
                Prefetch(
                    "keys",
                    queryset=MarketSourceKey.objects.filter(
                        status=MarketSourceKeyStatus.PINNED
                    ).order_by("pinned_at", "id"),
                    to_attr="pinned_key_list",
                ),
                Prefetch(
                    "keys",
                    queryset=MarketSourceKey.objects.filter(
                        status=MarketSourceKeyStatus.PROPOSED
                    ).order_by("proposed_at", "id"),
                    to_attr="proposed_key_list",
                ),
            )
        )


class MarketSource(models.Model):
    """A market the deployment reads plugin listings from, by its normalized base URL.

    `market_document` is the `market.json` of the last good sync (or of the addition), as the
    SDK's `MarketDocument` validated it. The `index_*`, `skipped_*`, `revocations_sequence` and
    `revocations` columns describe the files the last good sync accepted, except that the
    addition already sets `index_sequence` and `revocations_sequence` (the files it verified)
    as the baseline; the `sync_*` columns the last attempt.

    The background sync keeps one sync per source with `sync_queued_at` (set while a sync waits
    for a worker) and `sync_started_at` (set while a worker syncs it), each changed only by a
    conditional update (`MarketSyncSchedule`, `MarketSyncJob`); `sync_rerun_requested_at`
    asks for one more sync once the running one is released. `next_sync_at` is when the
    schedule syncs it next, null for now. `stale_alert_expires_at` is the `index_expires_at`
    the stale email last went out for, so it goes out once per expiry.

    `update_policy` says whether a newer release of a plugin installed from the source waits for
    a Superadmin's review (`manual`) or is installed by the sync when it brings nothing new to
    approve (`automatic`); a change applies from the next sync on.

    `include_beta` is a Superadmin's opt-in to the source's beta versions: the Store lists and
    installs them, and the update offer considers them. Automatic updates still install stable
    versions only. Turning it off changes nothing installed: a beta keeps running, and a later
    stable version is offered as its update.

    `read_token_encrypted` is a private market's read token, encrypted under
    SECRETS_ENCRYPTION_KEY (`market_read_token.seal_read_token`), with its last 4 characters in
    `read_token_tail` and when it was set in `read_token_set_at`: all three set, or none. Every
    request to the market carries the token (`market_read_token.read_credential_for`); no API
    answers it or its ciphertext.
    """

    base_url = models.CharField(max_length=2048, unique=True)
    name = models.CharField(max_length=64)
    market_document = models.JSONField()
    sync_status = models.CharField(
        max_length=16, choices=MarketSyncStatus.choices, default=MarketSyncStatus.NEVER_SYNCED
    )
    last_sync_attempt_at = models.DateTimeField(null=True, blank=True)
    last_sync_success_at = models.DateTimeField(null=True, blank=True)
    # Set exactly while `sync_status` is failing.
    sync_error_code = models.CharField(
        max_length=64, choices=MarketFailureCode.choices, null=True, blank=True
    )
    sync_error_message = models.TextField(null=True, blank=True)
    index_sequence = models.BigIntegerField(null=True, blank=True)
    index_generated_at = models.DateTimeField(null=True, blank=True)
    index_expires_at = models.DateTimeField(null=True, blank=True)
    # The sequence of the last revocations.json accepted, by a sync or at the addition; not the
    # one an index names (`MarketIndex.revocations_sequence`). With `index_sequence`, the
    # baseline a later sync may not go below.
    revocations_sequence = models.BigIntegerField(null=True, blank=True)
    # The index entries the last good sync left out because this EpicStaff cannot read them:
    # all of them counted, the first few kept as `remember_skipped_entries` stores them.
    skipped_entry_count = models.PositiveIntegerField(default=0)
    skipped_entries = models.JSONField(default=list)
    # The versions the last good revocations.json withdrew, as `remember_revocations` stores
    # them; bounded by the SDK's caps on that file (MAX_REVOCATIONS, MAX_REVOKED_VERSIONS and
    # its 1 MiB size).
    revocations = models.JSONField(default=list)
    sync_queued_at = models.DateTimeField(null=True, blank=True)
    sync_started_at = models.DateTimeField(null=True, blank=True)
    # Set when a change the running sync did not see (a confirmed key, a new read token) asks
    # for a sync while one runs; the job queues it as it releases the claim.
    sync_rerun_requested_at = models.DateTimeField(null=True, blank=True)
    sync_rerun_requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    next_sync_at = models.DateTimeField(null=True, blank=True)
    stale_alert_expires_at = models.DateTimeField(null=True, blank=True)
    update_policy = models.CharField(
        max_length=16, choices=MarketUpdatePolicy.choices, default=MarketUpdatePolicy.MANUAL
    )
    include_beta = models.BooleanField(default=False)
    read_token_encrypted = models.TextField(null=True, blank=True)
    read_token_tail = models.CharField(max_length=4, null=True, blank=True)
    read_token_set_at = models.DateTimeField(null=True, blank=True)
    # Set by a SuperAdmin while the server allows it (PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED):
    # the market may then be at an internal network address (market_address_rule).
    internal_network = models.BooleanField(default=False)
    # PEM CA certificates trusted, on top of the public roots, for this source alone; only with
    # `internal_network`. Checked by market_internal_ca before it is stored.
    internal_ca_certificates = models.TextField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    objects = MarketSourceQuerySet.as_manager()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    read_token_encrypted__isnull=True,
                    read_token_tail__isnull=True,
                    read_token_set_at__isnull=True,
                )
                | Q(
                    read_token_encrypted__isnull=False,
                    read_token_tail__isnull=False,
                    read_token_set_at__isnull=False,
                ),
                name="plugins_market_source_read_token_whole",
            ),
        ]

    def __str__(self) -> str:
        return self.base_url

    @property
    def read_token_configured(self) -> bool:
        # The date, not the ciphertext: the source list defers the ciphertext, and the
        # constraint sets the three together.
        return self.read_token_set_at is not None

    @property
    def access(self) -> str:
        """`public` or `token`, as the stored market.json says."""
        return self.market_document.get("access", "public")

    @property
    def description(self) -> str | None:
        return self.market_document.get("description")

    def offered_channels(self) -> tuple[str, ...]:
        """The channels whose versions the source offers in the Store, the install and the
        update offer."""
        return STABLE_AND_BETA_CHANNELS if self.include_beta else STABLE_CHANNEL_ONLY

    def index_expired(self, now: datetime) -> bool:
        """Whether the last accepted index.json has expired at `now`: the source is stale.

        Its plugins stay listed; installs and updates from it are refused until a sync brings
        a current index. The one rule for it: the install, the update offer, the source page,
        the plugin page and the stale email all ask here.
        """
        return self.index_expires_at is not None and self.index_expires_at <= now

    @property
    def sync_activity(self) -> MarketSyncActivity:
        if self.sync_started_at is not None:
            return MarketSyncActivity.RUNNING
        if self.sync_queued_at is not None:
            return MarketSyncActivity.QUEUED
        return MarketSyncActivity.IDLE

    @property
    def homepage(self) -> str | None:
        return self.market_document.get("homepage")

    def listed_key_status(self, public_key_text: str) -> str | None:
        """The status (`active` or `retiring`) the stored market.json gives the key, or None
        when it does not list the key. Compared by the key's one-line form, as stored."""
        return next(
            (
                key["status"]
                for key in self.market_document.get("signing_keys", [])
                if key["public_key"] == public_key_text
            ),
            None,
        )

    def remember_skipped_entries(self, count: int, skipped: Sequence[SkippedIndexEntry]) -> None:
        """Set `skipped_entry_count` and `skipped_entries` from an index's `Verified`; not saved.

        Args:
            count: How many entries were skipped in all (`Verified.skipped_entry_count`); the
                SDK details only the first ones, so this is not `len(skipped)`.
            skipped: The detailed entries. Only the first `MAX_STORED_SKIPPED_ENTRIES` are kept,
                each with its first `MAX_STORED_PROBLEMS_PER_SKIPPED_ENTRY` problems and every
                text cut, so a market cannot grow the row without bound.
        """
        self.skipped_entry_count = count
        self.skipped_entries = [
            {
                "plugin_id": _cut(entry.plugin_id, MAX_SKIPPED_ENTRY_LABEL_LENGTH),
                "version": _cut(entry.version, MAX_SKIPPED_ENTRY_LABEL_LENGTH),
                "whole_plugin": entry.whole_plugin,
                "problems": [
                    {
                        "loc": _cut(problem.loc, MAX_SKIPPED_ENTRY_LABEL_LENGTH),
                        "message": _cut(problem.message, MAX_SKIPPED_PROBLEM_MESSAGE_LENGTH),
                    }
                    for problem in entry.problems[:MAX_STORED_PROBLEMS_PER_SKIPPED_ENTRY]
                ],
            }
            for entry in skipped[:MAX_STORED_SKIPPED_ENTRIES]
        ]

    def remember_revocations(self, revocations: RevocationList) -> None:
        """Set `revocations` to the entries of a verified revocations.json, replacing the last
        set; not saved. Each is `{plugin_id, versions, reason, revoked_at,
        replacement_version}`, `versions` a list of versions or `"*"` for every version."""
        self.revocations = [_revocation_row(revocation) for revocation in revocations.revocations]

    def revocation_of(self, plugin_identifier: str, version: str) -> dict | None:
        """The stored revocation that withdrew `version` of the plugin, if any.

        Versions that differ only in build metadata are the same version, as in the index.
        """
        wanted = version_key(version)
        return next(
            (
                revocation
                for revocation in self.revocations
                if revocation["plugin_id"] == plugin_identifier
                and (
                    revocation["versions"] == ALL_VERSIONS
                    or any(version_key(revoked) == wanted for revoked in revocation["versions"])
                )
            ),
            None,
        )


class MarketSourceKey(models.Model):
    """A minisign public key a market source pins, or one its market proposes.

    A table of its own, not a column, so a market's key rotation adds rows instead of
    migrating data. The fingerprint is never stored: it is computed from `public_key`.

    A `proposed` row is a key a verified market.json lists that the source has not pinned
    (`MarketSourceKeys`): `proposed_at` is when a sync or the addition first saw it,
    `endorsed_by_key_id` the pinned key that signed that market.json, and `notified_at` when
    the Superadmins were emailed about it. Confirming it makes it `pinned`, setting `pinned_at`
    and `pinned_by`. An accepted sync whose market.json no longer lists a proposal makes it
    `withdrawn` (keeping `notified_at`, so it is not emailed about again if it comes back), and
    one whose newer key's market.json no longer lists a pinned key makes it `retired`, setting
    `retired_at`. Only `pinned` rows are ever trusted.
    """

    source = models.ForeignKey(MarketSource, on_delete=models.CASCADE, related_name="keys")
    key_id = models.CharField(max_length=16)
    public_key = models.CharField(max_length=56)
    status = models.CharField(
        max_length=16, choices=MarketSourceKeyStatus.choices, default=MarketSourceKeyStatus.PINNED
    )
    # Set explicitly when the key is pinned: `(pinned_at, id)` orders the pinned keys, and only a
    # key pinned later than another may retire it.
    pinned_at = models.DateTimeField(null=True, blank=True)
    pinned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    proposed_at = models.DateTimeField(null=True, blank=True)
    endorsed_by_key_id = models.CharField(max_length=16, null=True, blank=True)
    notified_at = models.DateTimeField(null=True, blank=True)
    retired_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["source", "public_key"], name="plugins_market_key_source_key_uniq"
            ),
            models.CheckConstraint(
                condition=~Q(status=MarketSourceKeyStatus.PINNED) | Q(pinned_at__isnull=False),
                name="plugins_market_key_pinned_has_pinned_at",
            ),
            models.CheckConstraint(
                condition=~Q(status=MarketSourceKeyStatus.PROPOSED) | Q(proposed_at__isnull=False),
                name="plugins_market_key_proposed_has_proposed_at",
            ),
            models.CheckConstraint(
                condition=~Q(status=MarketSourceKeyStatus.RETIRED) | Q(retired_at__isnull=False),
                name="plugins_market_key_retired_has_retired_at",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.source_id}:{self.key_id}"


class MarketListingQuerySet(models.QuerySet):
    def replace_for_source(
        self, source: MarketSource, index: MarketIndex, synced_at: datetime
    ) -> None:
        """Make the source's listings exactly the plugins of `index`.

        Upserts one row per plugin and deletes the rows of plugins the index no longer lists.
        Call it inside the transaction that records the sync, so a reader never sees half of it.
        """
        listings = [
            MarketListing(
                source=source,
                plugin_identifier=plugin.id,
                name=plugin.name,
                summary=plugin.summary,
                listed=plugin.listed,
                latest_stable_version=(
                    latest.version if (latest := plugin.latest_version("stable")) else None
                ),
                latest_beta_version=(
                    beta.version if (beta := plugin.latest_version("beta")) else None
                ),
                categories=list(plugin.categories),
                publisher_name=plugin.publisher.name,
                icon_sha256=plugin.icon.sha256 if plugin.icon is not None else None,
                screenshot_sha256s=[screenshot.sha256 for screenshot in plugin.screenshots],
                entry=plugin.model_dump(mode="json"),
                synced_at=synced_at,
            )
            for plugin in index.plugins
        ]
        self.bulk_create(
            listings,
            batch_size=LISTING_UPSERT_BATCH_SIZE,
            update_conflicts=True,
            unique_fields=["source", "plugin_identifier"],
            update_fields=[
                "name",
                "summary",
                "listed",
                "latest_stable_version",
                "latest_beta_version",
                "categories",
                "publisher_name",
                "icon_sha256",
                "screenshot_sha256s",
                "entry",
                "synced_at",
            ],
        )
        self.filter(source=source).exclude(
            plugin_identifier__in=[plugin.id for plugin in index.plugins]
        ).delete()

    def store_listings(self) -> "MarketListingQuerySet":
        """The listings the store shows (`store_listing_filter`), by name.

        Adds `installed_version`, `installed_market_source_id`, `installed_market_source_name`
        and `installed_state`: the version of the plugin with the listing's identifier that is
        installed here, the source it is bound to (its id and name) and its state (an uninstalled plugin keeps its version until it is
        deleted), all None unless a version of it was approved (a package only waiting for
        review is not installed). In the same query, so the store's query count does not grow
        with it. The source comes with its `index_expires_at`, for `MarketSource.index_expired`.
        """
        installed = Plugin.objects.filter(
            identifier=OuterRef("plugin_identifier"), current_package__isnull=False
        )
        return (
            self.filter(store_listing_filter())
            .annotate(
                installed_version=Subquery(installed.values("current_package__version")[:1]),
                installed_market_source_id=Subquery(installed.values("market_source_id")[:1]),
                installed_market_source_name=Subquery(installed.values("market_source__name")[:1]),
                installed_state=Subquery(installed.values("state")[:1]),
            )
            .select_related("source")
            .only(
                "id",
                "plugin_identifier",
                "name",
                "summary",
                "publisher_name",
                "categories",
                "icon_sha256",
                "latest_stable_version",
                "latest_beta_version",
                "source__id",
                "source__name",
                "source__index_expires_at",
                "source__include_beta",
            )
            .order_by(Lower("name"), "plugin_identifier", "source_id")
        )

    def matching(self, text: str) -> "MarketListingQuerySet":
        """Listings whose name, summary, plugin id or publisher contains `text`, in any case.

        A substring match (`UPPER(...) LIKE`), with `%` and `_` in `text` taken literally.
        """
        return self.filter(
            Q(name__icontains=text)
            | Q(summary__icontains=text)
            | Q(plugin_identifier__icontains=text)
            | Q(publisher_name__icontains=text)
        )

    def in_category(self, slug: str) -> "MarketListingQuerySet":
        return self.filter(categories__contains=[slug])

    def from_source(self, source_id: int) -> "MarketListingQuerySet":
        return self.filter(source_id=source_id)

    def bound_installed(self, installed: bool = True) -> "MarketListingQuerySet":
        """Listings whose plugin is installed here from this listing's source (`installed`), or
        the others.

        Installed means a version was approved; a plugin installed from an upload, or from
        another source, is bound to no listing of this source and so never counts.
        """
        bound = Exists(
            Plugin.objects.filter(
                identifier=OuterRef("plugin_identifier"),
                current_package__isnull=False,
                market_source_id=OuterRef("source_id"),
            )
        )
        return self.filter(bound) if installed else self.exclude(bound)

    def with_organization_status(self, org_id: int) -> "MarketListingQuerySet":
        """Add `in_organization`: whether organization `org_id` has this listing's plugin in its
        Apps list, installed from this listing's source.

        The grant must be one `PluginGrant.listed()` counts: active or upgrading, of a plugin
        running or in maintenance. Only `org_id`'s grants are read, so no other organization's
        grant can show through.
        """
        return self.annotate(
            in_organization=Exists(
                PluginGrant.objects.listed().filter(
                    org_id=org_id,
                    plugin__identifier=OuterRef("plugin_identifier"),
                    plugin__market_source_id=OuterRef("source_id"),
                )
            )
        )

    def with_icon_ready(self) -> "MarketListingQuerySet":
        """Add `icon_ready`: whether the listing's icon was downloaded, checked and stored, in a
        format an icon may be. The same bytes may have been stored for another listing that
        names them as a screenshot, checked under that kind's rules."""
        return self.annotate(
            icon_ready=Exists(
                MarketMedia.objects.filter(
                    sha256=OuterRef("icon_sha256"),
                    media_type__in=list(MEDIA_KINDS["icon"].media_types.values()),
                )
            )
        )


class MarketListing(models.Model):
    """A plugin a market source lists, as the source's last good sync stored it.

    `entry` is the whole validated index entry; the other columns are copied out of it for
    the store's queries. `latest_stable_version` and `latest_beta_version` are the highest
    version of each channel in SemVer order, None when the channel has none. `icon_sha256` and
    `screenshot_sha256s` name the entry's images, which `MarketMedia` holds once downloaded.
    """

    source = models.ForeignKey(MarketSource, on_delete=models.CASCADE, related_name="listings")
    plugin_identifier = models.CharField(max_length=32)
    name = models.CharField(max_length=64)
    summary = models.CharField(max_length=160)
    listed = models.BooleanField(default=True)
    latest_stable_version = models.CharField(max_length=64, null=True, blank=True)
    latest_beta_version = models.CharField(max_length=64, null=True, blank=True)
    categories = ArrayField(models.CharField(max_length=32), default=list, blank=True)
    publisher_name = models.CharField(max_length=64)
    icon_sha256 = models.CharField(max_length=64, null=True, blank=True)
    screenshot_sha256s = ArrayField(models.CharField(max_length=64), default=list, blank=True)
    entry = models.JSONField()
    synced_at = models.DateTimeField()

    objects = MarketListingQuerySet.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["source", "plugin_identifier"],
                name="plugins_market_listing_source_plugin_uniq",
            ),
        ]
        indexes = [
            models.Index(fields=["plugin_identifier"], name="plugins_market_listing_plugin"),
        ]

    def __str__(self) -> str:
        return f"{self.source_id}:{self.plugin_identifier}"


# What a refusal stores of why the image was refused; the text names the market's URL.
MAX_MEDIA_REFUSAL_REASON_LENGTH = 500


class MarketMedia(models.Model):
    """A stored image a listing names, by its SHA-256: downloaded once, whichever sources name
    it.

    The bytes passed the SDK's image rules and are in the package bucket under
    `market-media/<sha256>`; `media_type` was checked against them. Content-addressed, so no
    source's refusal of the same hash ever touches it (`MarketMediaRefusal`). A row no listing
    names any more is deleted with its file.
    """

    sha256 = models.CharField(max_length=64, primary_key=True)
    media_type = models.CharField(max_length=32)
    size = models.PositiveIntegerField()
    stored_at = models.DateTimeField()

    def __str__(self) -> str:
        return self.sha256


class MarketMediaRefusal(models.Model):
    """A source's last download of an image that failed or broke a rule.

    Per source: a market can only hold back its own downloads, never another market's image of
    the same hash. That source asks for it again a day after `attempted_at`. Deleted with the
    source, and once the source's listings no longer name the hash.
    """

    source = models.ForeignKey(
        MarketSource, on_delete=models.CASCADE, related_name="media_refusals"
    )
    sha256 = models.CharField(max_length=64)
    reason = models.CharField(max_length=MAX_MEDIA_REFUSAL_REASON_LENGTH)
    attempted_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["source", "sha256"], name="plugins_market_media_refusal_source_sha_uniq"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.source_id}:{self.sha256}"


def _revocation_row(revocation) -> dict:
    return {
        "plugin_id": revocation.plugin_id,
        "versions": revocation.versions,
        "reason": revocation.reason,
        "revoked_at": format_timestamp(revocation.revoked_at),
        "replacement_version": revocation.replacement_version,
    }


def _cut(text: str | None, length: int) -> str | None:
    return None if text is None else text[:length]
