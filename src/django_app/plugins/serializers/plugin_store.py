"""The Store as every signed-in person sees it: the list, its filters and a plugin's page.

Text from the market (name, summary, Markdown fields, reasons) is passed as the index holds it:
the client shows plain fields as text and renders Markdown with its own sanitizer.
"""

from django.utils import timezone
from drf_spectacular.utils import extend_schema_field
from epicstaff_plugin.contracts.market import (
    BUILD_ORIGINS,
    CHANNELS,
    SLUG_PATTERN,
    SOURCE_VISIBILITIES,
)
from rest_framework import serializers

from plugins.access.organization_plugin_state import OrganizationStatus
from plugins.market.store_catalogue import StoreFilters, StorePluginPage, StoreRelease
from plugins.models import PluginState
from plugins.packages.package_provenance import InstallBlocker, InstallBlockerCode
from plugins.packages.review import access_warnings, action_label, resource_label
from plugins.serializers.common import (
    DeclaredSourceSerializer,
    StoreAccessSerializer,
    StoreOutboundHostSerializer,
    StoreWarningSerializer,
)
from plugins.serializers.organization_plugins import OrganizationPluginSerializer

MAX_STORE_QUERY_LENGTH = 100


def market_media_url(sha256: str) -> str:
    """Where EpicStaff serves a stored market image; the hash names its bytes, so it never
    changes."""
    return f"/api/plugin-store/media/{sha256}/"


class StoreQuerySerializer(serializers.Serializer):
    q = serializers.CharField(
        max_length=MAX_STORE_QUERY_LENGTH,
        required=False,
        allow_blank=True,
        default="",
        help_text="Matched in the name, summary, plugin id and publisher, in any case.",
    )
    source = serializers.IntegerField(min_value=1, required=False, default=None)
    category = serializers.RegexField(SLUG_PATTERN, required=False, default=None)
    installed = serializers.BooleanField(
        default=None,
        allow_null=True,
        help_text="true: installed here from the listing's source; false: the others.",
    )
    in_my_org = serializers.BooleanField(
        default=None,
        allow_null=True,
        help_text="true: in the active organization's Apps list (its grant is active or being "
        "upgraded, the plugin running or in maintenance), installed from the listing's source; "
        "false: the others. Needs X-Organization-Id.",
    )

    def validate_in_my_org(self, value: bool | None) -> bool | None:
        if value is not None and self.context.get("org_id") is None:
            raise serializers.ValidationError(
                "Needs an active organization: send X-Organization-Id."
            )
        return value

    def filters(self) -> StoreFilters:
        data = self.validated_data
        return StoreFilters(
            text=data["q"],
            source_id=data["source"],
            category=data["category"],
            installed=data["installed"],
            in_my_org=data["in_my_org"],
        )


class StoreSourceSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class StoreInstalledSerializer(serializers.Serializer):
    version = serializers.CharField(help_text="The installed (approved) version.")
    market_source_id = serializers.IntegerField(
        allow_null=True,
        help_text="The source the plugin is bound to; null when it was installed from an upload "
        "or its source was removed.",
    )
    market_source_name = serializers.CharField(
        allow_null=True,
        help_text="That source's name, as every listing of it shows it; null with no source.",
    )
    state = serializers.ChoiceField(
        choices=PluginState.choices,
        help_text="The plugin's state. `uninstalling`: uninstalled, its data kept until it is "
        "deleted; `purging`: being deleted. Either way the identifier is still taken, so it "
        "cannot be installed from the Store.",
    )


def _installed(listing) -> dict | None:
    if listing.installed_version is None:
        return None
    return {
        "version": listing.installed_version,
        "market_source_id": listing.installed_market_source_id,
        "market_source_name": listing.installed_market_source_name,
        "state": listing.installed_state,
    }


class InstallBlockerSerializer(serializers.Serializer):
    code = serializers.ChoiceField(choices=[code.value for code in InstallBlockerCode])
    source = StoreSourceSerializer(
        allow_null=True,
        help_text="The other source the plugin is installed from, or the package waiting for "
        "review came from; null for an upload or a removed source.",
    )
    source_url = serializers.CharField(
        allow_null=True,
        help_text="That source's address, kept after the source was removed; null for an upload.",
    )


def _install_blocker(blocker: InstallBlocker | None) -> dict | None:
    if blocker is None:
        return None
    return {
        "code": blocker.code.value,
        "source": (
            {"id": blocker.source_id, "name": blocker.source_name}
            if blocker.source_id is not None
            else None
        ),
        "source_url": blocker.source_url,
    }


ORGANIZATION_STATUS_CHOICES = serializers.ChoiceField(
    choices=[status.value for status in OrganizationStatus], allow_null=True
)
ORGANIZATION_STATUS_FIELD_HELP = (
    "The plugin in the active organization: `available` (running, not added), `added`, "
    "`update_pending` (being upgraded, or its source offers a newer version), `revoked` (its "
    "source revoked the version it runs), `suspended` (removed or suspended; its data is kept "
    "until deleted) or `unavailable` (not installed from this listing's source, or not "
    "running). A plugin id installs from one source only, so every other listing of it is "
    "`unavailable`. Computed for the active organization only; null without X-Organization-Id."
)
INSTALL_BLOCKER_FIELD_HELP = (
    "For a SuperAdmin, why this listing cannot install its plugin: its identifier is installed "
    "from another source, a removed source or an upload, or a package of it from elsewhere is "
    "waiting for review. Null when it can, and always for everyone else."
)
INSTALLED_FIELD_HELP = (
    "The plugin with this identifier as installed here, from any origin; null unless a version "
    "of it was approved."
)
STABLE_VERSION_FIELD_HELP = (
    "The highest stable version; null when the plugin has only beta versions (listed on a "
    "source opted in to beta versions)."
)
OFFERED_VERSION_FIELD_HELP = (
    "The version installing from here installs by default, on the channels the source offers "
    "(stable, plus beta on a source opted in to beta versions): the newest neither revoked by "
    "the source nor deprecated by the market, else the newest not revoked, else the newest. The "
    "same version as the plugin page's `release`."
)
OFFERED_CHANNEL_FIELD_HELP = "The channel of `offered_version`."
CHANNEL_FIELD_HELP = (
    "`beta`: a pre-release, shown only by a source a Superadmin opted in to beta versions."
)


def _channel_field(**kwargs) -> serializers.ChoiceField:
    return serializers.ChoiceField(choices=CHANNELS, help_text=CHANNEL_FIELD_HELP, **kwargs)


class StoreListingSerializer(serializers.Serializer):
    """A row of the Store: a plugin a source lists, at its highest offered version."""

    source = StoreSourceSerializer()
    plugin_identifier = serializers.CharField()
    name = serializers.CharField()
    summary = serializers.CharField()
    publisher_name = serializers.CharField()
    categories = serializers.ListField(child=serializers.CharField())
    version = serializers.CharField(
        source="latest_stable_version", allow_null=True, help_text=STABLE_VERSION_FIELD_HELP
    )
    offered_version = serializers.CharField(
        source="offered.version", help_text=OFFERED_VERSION_FIELD_HELP
    )
    offered_channel = serializers.ChoiceField(
        source="offered.channel", choices=CHANNELS, help_text=OFFERED_CHANNEL_FIELD_HELP
    )
    icon_url = serializers.SerializerMethodField()
    installed = serializers.SerializerMethodField(help_text=INSTALLED_FIELD_HELP)
    organization_status = serializers.SerializerMethodField(
        help_text=ORGANIZATION_STATUS_FIELD_HELP
    )
    install_blocker = serializers.SerializerMethodField(help_text=INSTALL_BLOCKER_FIELD_HELP)
    index_expired = serializers.SerializerMethodField(
        help_text="The listing's source's index has expired: the row may be out of date, and "
        "installing from it is refused until the source syncs a current one."
    )

    def get_index_expired(self, listing) -> bool:
        return listing.source.index_expired(timezone.now())

    def get_icon_url(self, listing) -> str | None:
        """Null until the icon is downloaded and checked, or when it was refused."""
        return market_media_url(listing.icon_sha256) if listing.icon_ready else None

    @extend_schema_field(StoreInstalledSerializer(allow_null=True))
    def get_installed(self, listing) -> dict | None:
        return _installed(listing)

    @extend_schema_field(ORGANIZATION_STATUS_CHOICES)
    def get_organization_status(self, listing) -> str | None:
        """Set on the page's rows by `StoreCatalogue.decorate_page`."""
        return listing.organization_status

    @extend_schema_field(InstallBlockerSerializer(allow_null=True))
    def get_install_blocker(self, listing) -> dict | None:
        return _install_blocker(listing.install_blocker)


class StoreFacetSourceSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    listing_count = serializers.IntegerField()


class StoreFacetCategorySerializer(serializers.Serializer):
    slug = serializers.CharField()
    listing_count = serializers.IntegerField()


class StoreFacetsSerializer(serializers.Serializer):
    sources = StoreFacetSourceSerializer(many=True)
    categories = StoreFacetCategorySerializer(many=True)


class StorePageSourceSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    homepage = serializers.CharField(allow_null=True)
    index_expired = serializers.SerializerMethodField(
        help_text="The source's last accepted index has expired: the page may be out of date, "
        "and installing from it is refused until the source syncs a current one."
    )
    index_expires_at = serializers.DateTimeField(allow_null=True)

    def get_index_expired(self, source) -> bool:
        return source.index_expired(timezone.now())


class StorePublisherSerializer(serializers.Serializer):
    name = serializers.CharField()
    url = serializers.CharField(allow_null=True)
    git_account = serializers.CharField(allow_null=True)


class StoreScreenshotSerializer(serializers.Serializer):
    url = serializers.CharField()
    caption = serializers.CharField(allow_null=True)


class StoreUserPermissionSerializer(serializers.Serializer):
    action = serializers.CharField()
    label = serializers.CharField(help_text="The permission's name in the permission matrix.")
    description = serializers.CharField()


class StoreChecksSerializer(serializers.Serializer):
    passed = serializers.BooleanField()


class StoreReviewSerializer(serializers.Serializer):
    mode = serializers.ChoiceField(choices=["automatic", "human"])
    reviewed_at = serializers.DateTimeField()


class StoreBuildSourceSerializer(serializers.Serializer):
    repository = serializers.CharField()
    commit = serializers.CharField()
    tag = serializers.CharField(allow_null=True)
    tag_signed_by = serializers.CharField(allow_null=True)
    visibility = serializers.ChoiceField(
        choices=SOURCE_VISIBILITIES,
        allow_null=True,
        help_text="What the Git host reported when the market built the version. `private`: the "
        "source link cannot be checked, the market's review is what is trusted. Null when the "
        "listing does not say.",
    )


class StoreBuildSerializer(serializers.Serializer):
    """Who built the release's package, as the market's signed index says."""

    by = serializers.ChoiceField(
        choices=BUILD_ORIGINS,
        help_text="`market`: the market built the package from `build_source`. `developer`: the "
        "developer built and uploaded it, and the market checked, reviewed and re-signed it; "
        "`build_source` is then null.",
    )
    declared_source = DeclaredSourceSerializer(
        allow_null=True,
        help_text="Only with `developer`: the repository and commit the developer says the "
        "package was built from. Declared by the developer, not verified. Null with a market "
        "build, and when the developer declares none.",
    )


class StoreRevocationSerializer(serializers.Serializer):
    reason = serializers.CharField()
    replacement_version = serializers.CharField(allow_null=True)


class StoreReleaseSerializer(serializers.Serializer):
    """The release the page offers: what installing it lets the plugin do."""

    version = serializers.CharField(source="entry.version")
    channel = _channel_field(source="entry.channel")
    released_at = serializers.DateTimeField(source="entry.released_at")
    user_permissions = serializers.SerializerMethodField()
    access = serializers.SerializerMethodField()
    outbound_hosts = StoreOutboundHostSerializer(source="entry.outbound_hosts", many=True)
    uses_database = serializers.SerializerMethodField()
    warnings = serializers.SerializerMethodField()
    checks = StoreChecksSerializer(source="entry.checks", allow_null=True)
    review = StoreReviewSerializer(source="entry.review", allow_null=True)
    build_source = StoreBuildSourceSerializer(source="entry.source", allow_null=True)
    build = StoreBuildSerializer(
        source="entry.build",
        allow_null=True,
        help_text="Who built the package. Null when the market's index does not say (a market "
        "built by hand may leave it out, and an older one does).",
    )
    deprecated = serializers.CharField(
        source="entry.deprecated.message",
        allow_null=True,
        help_text="Why the market says not to install it any more; null when it does not.",
    )
    revoked = serializers.BooleanField(help_text="The source revoked it: it cannot be installed.")

    @extend_schema_field(StoreUserPermissionSerializer(many=True))
    def get_user_permissions(self, release: StoreRelease) -> list[dict]:
        return [
            {
                "action": permission.action,
                "label": action_label(permission.action),
                "description": permission.description,
            }
            for permission in release.entry.user_permissions
        ]

    @extend_schema_field(StoreAccessSerializer(many=True))
    def get_access(self, release: StoreRelease) -> list[dict]:
        return [
            {
                "resource_type": declaration.resource_type,
                "resource_label": resource_label(declaration.resource_type),
                "actions": [
                    {"code": action, "label": action_label(action)}
                    for action in declaration.actions
                ],
                "reason": declaration.reason,
            }
            for declaration in release.entry.access
        ]

    def get_uses_database(self, release: StoreRelease) -> bool:
        return release.entry.database is not None

    @extend_schema_field(StoreWarningSerializer(many=True))
    def get_warnings(self, release: StoreRelease) -> list[dict]:
        return access_warnings(release.entry.access, release.entry.outbound_hosts)


class StoreVersionSerializer(serializers.Serializer):
    version = serializers.CharField(source="entry.version")
    channel = _channel_field(source="entry.channel")
    released_at = serializers.DateTimeField(source="entry.released_at")
    changelog = serializers.CharField(source="entry.changelog", allow_null=True)
    deprecated = serializers.CharField(source="entry.deprecated.message", allow_null=True)
    revoked = StoreRevocationSerializer(source="revocation", allow_null=True)


class StoreUpdateSerializer(serializers.Serializer):
    version = serializers.CharField()
    channel = _channel_field()
    index_expired = serializers.BooleanField(
        help_text="The source's index has expired: installing the update is refused until the "
        "source syncs a fresh one."
    )


class StorePluginPageSerializer(serializers.Serializer):
    """A plugin's page: the row's fields, the listing's details, the release it offers and its
    versions on the channels the source offers, newest first."""

    source = StorePageSourceSerializer(source="listing.source")
    plugin_identifier = serializers.CharField(source="listing.plugin_identifier")
    name = serializers.CharField(source="listing.name")
    summary = serializers.CharField(source="listing.summary")
    publisher_name = serializers.CharField(source="listing.publisher_name")
    categories = serializers.ListField(child=serializers.CharField(), source="plugin.categories")
    version = serializers.CharField(
        source="listing.latest_stable_version",
        allow_null=True,
        help_text=STABLE_VERSION_FIELD_HELP,
    )
    offered_version = serializers.CharField(
        source="release.entry.version", help_text=OFFERED_VERSION_FIELD_HELP
    )
    offered_channel = serializers.ChoiceField(
        source="release.entry.channel", choices=CHANNELS, help_text=OFFERED_CHANNEL_FIELD_HELP
    )
    icon_url = serializers.SerializerMethodField()
    installed = serializers.SerializerMethodField(help_text=INSTALLED_FIELD_HELP)
    organization_status = serializers.SerializerMethodField(
        help_text=ORGANIZATION_STATUS_FIELD_HELP
    )
    install_blocker = serializers.SerializerMethodField(help_text=INSTALL_BLOCKER_FIELD_HELP)
    organization = OrganizationPluginSerializer(
        allow_null=True,
        help_text="The plugin in the active organization and what the caller may do there; "
        "null without X-Organization-Id, and on every listing but the one of the source the "
        "plugin is installed from.",
    )
    description = serializers.CharField(
        source="plugin.description", allow_null=True, help_text="Markdown."
    )
    data_disclosure = serializers.CharField(
        source="plugin.data_disclosure", allow_null=True, help_text="Markdown."
    )
    publisher = StorePublisherSerializer(source="plugin.publisher")
    tags = serializers.ListField(child=serializers.CharField(), source="plugin.tags")
    homepage = serializers.CharField(source="plugin.homepage", allow_null=True)
    support_url = serializers.CharField(source="plugin.support_url", allow_null=True)
    privacy_policy_url = serializers.CharField(source="plugin.privacy_policy_url", allow_null=True)
    repository = serializers.CharField(source="plugin.repository", allow_null=True)
    screenshots = serializers.SerializerMethodField()
    synced_at = serializers.DateTimeField(source="listing.synced_at")
    installable_version = serializers.CharField(
        source="installable.entry.version",
        allow_null=True,
        help_text="The default install target: the newest version the source offers that it "
        "has not revoked and the market has not deprecated, else the newest not revoked (a "
        "deprecated version stays installable by choosing it in `versions`); null when the "
        "source revoked them all.",
    )
    release = StoreReleaseSerializer(
        help_text="The installable version; the newest offered one (revoked) when none is."
    )
    versions = StoreVersionSerializer(source="releases", many=True)
    update = StoreUpdateSerializer(
        allow_null=True,
        help_text="For a SuperAdmin, the newer version this source offers for the plugin "
        "installed from it; null otherwise, and for everyone else.",
    )

    def get_icon_url(self, page: StorePluginPage) -> str | None:
        return market_media_url(page.icon.sha256) if page.icon is not None else None

    @extend_schema_field(StoreInstalledSerializer(allow_null=True))
    def get_installed(self, page: StorePluginPage) -> dict | None:
        return _installed(page.listing)

    @extend_schema_field(ORGANIZATION_STATUS_CHOICES)
    def get_organization_status(self, page: StorePluginPage) -> str | None:
        return page.organization_status

    @extend_schema_field(InstallBlockerSerializer(allow_null=True))
    def get_install_blocker(self, page: StorePluginPage) -> dict | None:
        return _install_blocker(page.install_blocker)

    @extend_schema_field(StoreScreenshotSerializer(many=True))
    def get_screenshots(self, page: StorePluginPage) -> list[dict]:
        """The stored screenshots, in the market's order; one not stored is left out."""
        return [
            {"url": market_media_url(screenshot.sha256), "caption": screenshot.caption}
            for screenshot in page.screenshots
        ]
