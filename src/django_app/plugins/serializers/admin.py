import base64

from django.db.models import Count
from drf_spectacular.utils import extend_schema_field
from epicstaff_plugin.contracts.manifest import PluginManifest
from epicstaff_plugin.contracts.market import BUILD_ORIGINS, CHANNELS, SOURCE_VISIBILITIES
from epicstaff_plugin.contracts.versions import is_newer
from epicstaff_plugin.package_layout import NAVIGATION_ICONS_DIRECTORY
from rest_framework import serializers

from plugins.development.development_mode import development_mode_on
from plugins.development.development_targets import routed_ports
from plugins.gateway.host_verifier import PluginHostVerifier
from plugins.lifecycle.grant_actions import GrantAction, allowed_grant_actions
from plugins.lifecycle.open_upgrades import open_upgrade_of
from plugins.lifecycle.plugin_actions import (
    PluginActionFacts,
    PluginLifecycleAction,
    allowed_plugin_actions,
)
from plugins.lifecycle.plugin_purge_service import purge_progress
from plugins.market.market_deprecation_notices import (
    BoundListingNotice,
    bound_listing_notices_for,
)
from plugins.market.market_revocation_notices import revocation_notices_for
from plugins.market.market_updates import MarketUpdate, market_update_of
from plugins.models import (
    AutomaticUpdateOutcome,
    GrantState,
    MarketUpdatePolicy,
    Plugin,
    PluginDatabase,
    PluginGrant,
    PluginPackage,
    PluginRevocationNotice,
    PluginState,
    PluginUpgrade,
    ReviewState,
    SignatureStatus,
    SuspensionCause,
    Trust,
)
from plugins.models.plugin import MARKET_SOURCE_DETAIL_FIELDS
from plugins.models.upgrade import OPEN_UPGRADE_STAGES
from plugins.origins import PluginOrigins
from plugins.packages.review import (
    action_label,
    host_warnings,
    resource_label,
    review_warnings,
)
from plugins.packages.upgrade_review import (
    AUTOMATIC_UPDATE_BLOCKERS,
    PackageUpgradeReview,
    review_upgrade,
)
from plugins.serializers.common import (
    DeclaredSourceSerializer,
    MarketSourceRefSerializer,
    UserRefSerializer,
    market_source_ref,
)
from plugins.serializers.development import PluginDevelopmentPortsSerializer
from plugins.serializers.purge import OrgRemovedJobSerializer, PluginPurgeProgressSerializer
from plugins.serializers.upgrade import (
    AccessGrowthSerializer,
    PluginUpgradeSerializer,
    UpgradeReviewSerializer,
    UpgradeSummarySerializer,
)


def icon_url(plugin: Plugin) -> str | None:
    """Public URL of a plugin's approved icon; the version busts browser caches on upgrade."""
    if plugin.current_package is None:
        return None
    return f"/api/plugin-public/{plugin.identifier}/icon/?v={plugin.current_package.version}"


def navigation_icon_url(plugin: Plugin, path: str) -> str:
    """Public URL of an app menu icon (`icons/<file>`) of a plugin's approved package; the
    version busts browser caches on upgrade."""
    file_name = path.removeprefix(NAVIGATION_ICONS_DIRECTORY)
    return (
        f"/api/plugin-public/{plugin.identifier}/icons/{file_name}/"
        f"?v={plugin.current_package.version}"
    )


def _data_url(media_type: str, data: bytes) -> str:
    return f"data:{media_type};base64,{base64.b64encode(data).decode('ascii')}"


def declared_access_rows(manifest: PluginManifest) -> list[dict]:
    """The manifest's `access`, as the review and the organization's service-account list show it."""
    return [
        {
            "resource_type": declaration.resource_type,
            "resource_label": resource_label(declaration.resource_type),
            "actions": list(declaration.actions),
            "reason": declaration.reason,
        }
        for declaration in manifest.access
    ]


def open_upgrade_from_summary(plugin: Plugin) -> PluginUpgrade | None:
    """The plugin's open upgrade, from `with_summary()`'s prefetch when it is there."""
    prefetched = getattr(plugin, "open_upgrades", None)
    if prefetched is None:
        return open_upgrade_of(plugin)
    return prefetched[0] if prefetched else None


def datetime_text(value) -> str | None:
    """A datetime as the API writes it, or None."""
    return serializers.DateTimeField().to_representation(value) if value is not None else None


class PackageUploadSerializer(serializers.Serializer):
    file = serializers.FileField(allow_empty_file=False)


class GrantCreateSerializer(serializers.Serializer):
    organization_id = serializers.IntegerField(min_value=1)


class UpgradeHookSerializer(serializers.Serializer):
    state = serializers.CharField()
    attempt = serializers.IntegerField()
    from_version = serializers.CharField(allow_null=True)
    next_attempt_at = serializers.DateTimeField(allow_null=True)
    started_at = serializers.DateTimeField(allow_null=True)
    finished_at = serializers.DateTimeField(allow_null=True)
    error = serializers.CharField(allow_null=True)


class PackageReviewSerializer(serializers.ModelSerializer):
    """Everything a SuperAdmin reviews before approving a package; for a newer package of an
    installed plugin, also the upgrade review (`plugins.packages.upgrade_review`)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._reviews: dict[int, PackageUpgradeReview | None] = {}

    plugin_identifier = serializers.CharField(source="plugin.identifier")
    name = serializers.SerializerMethodField()
    description = serializers.SerializerMethodField()
    publisher = serializers.SerializerMethodField()
    icon_data_url = serializers.SerializerMethodField()
    navigation = serializers.SerializerMethodField()
    signature = serializers.CharField(source="signature_status")
    signer = serializers.SerializerMethodField()
    market_source = serializers.SerializerMethodField()
    market_source_visibility = serializers.ChoiceField(
        choices=SOURCE_VISIBILITIES,
        allow_null=True,
        help_text="Whether the repository the market built the package from is public or "
        "private, as its listing said when the install began (by hand or by an automatic "
        "update). `private`: the source link cannot be checked, the market's review is what "
        "is trusted. Null for an upload, and when the listing does not say.",
    )
    market_build_origin = serializers.ChoiceField(
        choices=BUILD_ORIGINS,
        allow_null=True,
        help_text="Who built the package, as the market's listing said when the install began "
        "(by hand or by an automatic update). `market`: built from the source in "
        "`market_source`'s listing. `developer`: built and uploaded by the developer, then "
        "checked, reviewed and re-signed by the market. Null for an upload, and when the "
        "listing does not say.",
    )
    market_declared_source = serializers.SerializerMethodField(
        help_text="Only with a `developer` build: the repository and commit the developer says "
        "the package was built from. Declared by the developer, not verified. Null otherwise."
    )
    market_channel = serializers.ChoiceField(
        choices=CHANNELS,
        allow_null=True,
        help_text="The channel the market's listing published the version on when the install "
        "began. `beta`: a pre-release a Superadmin chose to install from a source opted in to "
        "beta versions. Null for an upload.",
    )
    uploaded_by = UserRefSerializer(allow_null=True)
    approved_by = UserRefSerializer(allow_null=True)
    is_upgrade = serializers.SerializerMethodField()
    current_version = serializers.SerializerMethodField()
    contents = serializers.SerializerMethodField()
    access = serializers.SerializerMethodField()
    user_permissions = serializers.SerializerMethodField()
    public_paths = serializers.SerializerMethodField()
    outbound_hosts = serializers.SerializerMethodField()
    settings = serializers.SerializerMethodField()
    limits = serializers.SerializerMethodField()
    hooks = serializers.SerializerMethodField()
    warnings = serializers.SerializerMethodField()
    access_growth = serializers.SerializerMethodField()
    upgrade = serializers.SerializerMethodField()

    class Meta:
        model = PluginPackage
        fields = [
            "id",
            "plugin_identifier",
            "version",
            "name",
            "description",
            "publisher",
            "icon_data_url",
            "navigation",
            "trust",
            "signature",
            "signer",
            "market_source",
            "market_source_visibility",
            "market_build_origin",
            "market_declared_source",
            "market_channel",
            "review_state",
            "sha256",
            "size",
            "uploaded_at",
            "uploaded_by",
            "approved_at",
            "approved_by",
            "is_upgrade",
            "current_version",
            "contents",
            "access",
            "user_permissions",
            "public_paths",
            "outbound_hosts",
            "settings",
            "limits",
            "hooks",
            "warnings",
            "access_growth",
            "upgrade",
        ]
        read_only_fields = fields

    def get_name(self, package: PluginPackage) -> str:
        return package.parsed_manifest.name

    def get_description(self, package: PluginPackage) -> str:
        return package.parsed_manifest.description

    def get_publisher(self, package: PluginPackage) -> dict:
        publisher = package.parsed_manifest.publisher
        return {"name": publisher.name, "url": publisher.url}

    def get_icon_data_url(self, package: PluginPackage) -> str:
        return _data_url(package.icon_media_type, bytes(package.icon_bytes))

    def get_navigation(self, package: PluginPackage) -> list[dict]:
        """The app menu in the manifest's order, each item's icon as a `data:` URL and the action
        it is shown for (null: everyone); one query, none without a menu."""
        spa = package.parsed_manifest.spa
        if spa is None or not spa.navigation:
            return []
        icons = {icon.path: icon for icon in package.navigation_icons.all()}
        return [
            {
                "label": item.label,
                "path": item.path,
                "icon_data_url": _data_url(
                    icons[item.icon].media_type, bytes(icons[item.icon].icon_bytes)
                ),
                "permission": item.permission,
            }
            for item in spa.navigation
        ]

    def get_signer(self, package: PluginPackage) -> dict | None:
        if package.signature_status == SignatureStatus.ABSENT:
            return None
        key_name = package.signer_key_name if package.trust == Trust.TRUSTED else None
        return {"key_name": key_name, "key_id": package.signer_key_id}

    @extend_schema_field(MarketSourceRefSerializer(allow_null=True))
    def get_market_source(self, package: PluginPackage) -> dict | None:
        """The market source the package was downloaded from; null for an upload."""
        return market_source_ref(package)

    @extend_schema_field(DeclaredSourceSerializer(allow_null=True))
    def get_market_declared_source(self, package: PluginPackage) -> dict | None:
        if package.market_declared_source_repository is None:
            return None
        return {
            "repository": package.market_declared_source_repository,
            "commit": package.market_declared_source_commit,
        }

    def get_is_upgrade(self, package: PluginPackage) -> bool:
        """Whether approving the package upgrades an installed plugin."""
        return (
            package.review_state == ReviewState.PENDING
            and package.plugin.current_package_id is not None
        )

    def get_current_version(self, package: PluginPackage) -> str | None:
        current = package.plugin.current_package
        return current.version if current is not None else None

    def get_contents(self, package: PluginPackage) -> dict:
        manifest = package.parsed_manifest
        return {
            "has_spa": manifest.spa is not None,
            "has_backend": manifest.backend is not None,
            "has_database": manifest.database is not None,
            "spa_file_count": package.spa_file_count,
            "spa_bytes": package.spa_bytes,
            "wheel_count": package.wheel_count,
            "migration_count": package.migration_count,
        }

    def get_access(self, package: PluginPackage) -> list[dict]:
        return declared_access_rows(package.parsed_manifest)

    def get_user_permissions(self, package: PluginPackage) -> list[dict]:
        return [
            {
                "action": permission.action,
                "label": action_label(permission.action),
                "description": permission.description,
                "defaults": permission.defaults.model_dump(),
            }
            for permission in package.parsed_manifest.user_permissions
        ]

    def get_public_paths(self, package: PluginPackage) -> list[dict]:
        return [public_path.model_dump() for public_path in package.parsed_manifest.public_paths]

    def get_outbound_hosts(self, package: PluginPackage) -> list[dict]:
        return [outbound.model_dump() for outbound in package.parsed_manifest.outbound_hosts]

    def get_settings(self, package: PluginPackage) -> list[dict]:
        return [
            {
                "key": setting.key,
                "type": setting.type,
                "label": setting.label,
                "description": setting.description,
                "required": setting.required,
                "has_default": setting.default is not None,
            }
            for setting in package.parsed_manifest.settings
        ]

    def get_limits(self, package: PluginPackage) -> dict | None:
        limits = package.parsed_manifest.limits
        return limits.model_dump() if limits else None

    def get_hooks(self, package: PluginPackage) -> dict:
        return package.parsed_manifest.hooks.model_dump(
            include={"install", "upgrade", "org_removed"}
        )

    def get_warnings(self, package: PluginPackage) -> list[dict]:
        manifest = package.parsed_manifest
        return [
            *review_warnings(manifest, package.trust),
            *host_warnings(manifest.id, PluginHostVerifier()),
        ]

    @extend_schema_field(AccessGrowthSerializer(allow_null=True))
    def get_access_growth(self, package: PluginPackage) -> dict | None:
        """What the new version may do that its baseline may not; null for a first install and
        for a decided package."""
        review = self._upgrade_review(package)
        return AccessGrowthSerializer(review.growth).data if review is not None else None

    @extend_schema_field(UpgradeReviewSerializer(allow_null=True))
    def get_upgrade(self, package: PluginPackage) -> dict | None:
        review = self._upgrade_review(package)
        return UpgradeReviewSerializer(review.review).data if review is not None else None

    def _upgrade_review(self, package: PluginPackage) -> PackageUpgradeReview | None:
        # Both fields read one review, computed once per package.
        if package.pk not in self._reviews:
            self._reviews[package.pk] = review_upgrade(package)
        return self._reviews[package.pk]


class AutomaticUpdateAttemptSerializer(serializers.Serializer):
    """The automatic update of the offered version that did not go through
    (`PluginAutomaticUpdateAttempt`)."""

    outcome = serializers.ChoiceField(
        choices=AutomaticUpdateOutcome.choices,
        help_text="`held`: it needs a Superadmin's review (`reasons`); `failed`: installing or "
        "upgrading failed (`message`). Either way it is not tried again automatically.",
    )
    reasons = serializers.ListField(
        child=serializers.ChoiceField(choices=list(AUTOMATIC_UPDATE_BLOCKERS)),
        help_text="What it brings that needs review, by blocker code; empty unless held.",
    )
    message = serializers.CharField(
        allow_null=True, help_text="Why it failed, as text; null unless failed."
    )
    attempted_at = serializers.DateTimeField()


_INDEX_EXPIRED_HELP = (
    "The source's index has expired: the install refuses the update until the source syncs a "
    "fresh index."
)
_AUTOMATIC_ATTEMPT_HELP = (
    "The automatic update of this version that was held or failed; null when none was tried, "
    "and on a version an automatic update may not install (a beta or a pre-release)."
)
_WILL_INSTALL_HELP = (
    "A coming sync of the source installs this version by itself, unless the package turns out "
    "to need a review: a stable SemVer release, the policy is `automatic`, the index is "
    "current, the plugin runs with no open upgrade and no package waiting for review, and no "
    "automatic update of this version was held, failed or started before."
)


class AutomaticStableUpdateSerializer(serializers.Serializer):
    """The version an automatic update of the source would install instead of the offered one."""

    version = serializers.CharField()
    channel = serializers.ChoiceField(choices=CHANNELS, help_text="Always `stable`.")
    released_at = serializers.DateTimeField()
    index_expired = serializers.BooleanField(help_text=_INDEX_EXPIRED_HELP)
    automatic = AutomaticUpdateAttemptSerializer(allow_null=True, help_text=_AUTOMATIC_ATTEMPT_HELP)
    will_install_automatically = serializers.BooleanField(help_text=_WILL_INSTALL_HELP)


class MarketUpdateSerializer(serializers.Serializer):
    """The newer version a plugin's bound market source offers (`market_updates`)."""

    version = serializers.CharField()
    channel = serializers.ChoiceField(
        choices=CHANNELS,
        help_text="`beta` only from a source opted in to beta versions; a beta is never "
        "installed automatically.",
    )
    released_at = serializers.DateTimeField()
    index_expired = serializers.BooleanField(help_text=_INDEX_EXPIRED_HELP)
    policy = serializers.ChoiceField(
        choices=MarketUpdatePolicy.choices,
        help_text="The source's update policy: `automatic` installs a stable release on the "
        "next sync when it brings nothing new to approve.",
    )
    automatic = AutomaticUpdateAttemptSerializer(allow_null=True, help_text=_AUTOMATIC_ATTEMPT_HELP)
    will_install_automatically = serializers.BooleanField(help_text=_WILL_INSTALL_HELP)
    automatic_stable = AutomaticStableUpdateSerializer(
        allow_null=True,
        help_text="Only on an `automatic` source whose offered version an automatic update may "
        "not install (a beta, or a pre-release however it is labelled): the highest stable "
        "release it would install instead, with its own automatic facts; null when there is "
        "none, and on every other offer.",
    )


class MarketDeprecationSerializer(serializers.Serializer):
    """The bound market source deprecated the version the plugin runs. Advice only: the plugin
    keeps running. The message is the market's text: show it as text, never as markup."""

    version = serializers.CharField(help_text="The deprecated version, the one the plugin runs.")
    message = serializers.CharField(
        help_text="Why, in the market's words; plain text, at most 200."
    )
    market_name = serializers.CharField(help_text="The source's name.")


class MarketRevocationSerializer(serializers.Serializer):
    """The bound market source revoked the version the plugin runs (`PluginRevocationNotice`).

    The reason is the market's text: show it as text, never as markup.
    """

    version = serializers.CharField(help_text="The revoked version, the one the plugin runs.")
    reason = serializers.CharField(help_text="Why the market revoked it; plain text, at most 200.")
    revoked_at = serializers.DateTimeField()
    replacement_version = serializers.CharField(
        allow_null=True, help_text="The version the market recommends instead, if it names one."
    )
    replacement_is_newer = serializers.SerializerMethodField(
        help_text="Whether the replacement is newer than the installed version; null without a "
        "replacement. EpicStaff never downgrades, so an older one is only shown."
    )
    market_name = serializers.CharField(
        source="source_name", help_text="The source's name as the last sync that saw it stored it."
    )
    source_removed = serializers.SerializerMethodField(
        help_text="The source was removed: the warning stays, but the plugin cannot be updated."
    )
    found_at = serializers.DateTimeField(help_text="When a sync found the revocation.")

    def get_replacement_is_newer(self, notice: PluginRevocationNotice) -> bool | None:
        if notice.replacement_version is None:
            return None
        return is_newer(notice.replacement_version, notice.version)

    def get_source_removed(self, notice: PluginRevocationNotice) -> bool:
        return notice.source_id is None


class PluginSummarySerializer(serializers.ModelSerializer):
    """A plugin in the SuperAdmin list; expects a `Plugin.objects.with_summary()` row.

    A list passes `market_updates` (`market_updates_for`), `market_revocations`
    (`revocation_notices_for`) and `market_listing_notices` (`bound_listing_notices_for`), all by
    plugin id, in the context, so `market_update`, `market_revocation`, `market_deprecation`
    and `market_listed` cost no query per plugin; without them each plugin computes its own.
    """

    trust = serializers.SerializerMethodField()
    current_version = serializers.SerializerMethodField()
    icon_url = serializers.SerializerMethodField()
    frame_origin = serializers.SerializerMethodField()
    grant_count = serializers.IntegerField()
    pending_package = serializers.SerializerMethodField()
    state = serializers.ChoiceField(choices=PluginState.choices)
    needs_attention = serializers.BooleanField(
        help_text=(
            "A data removal failed for good, the plugin node failed to remove the plugin, "
            "some of a grant's data could not be deleted yet, the open upgrade failed, or an "
            "organization's upgrade failed."
        )
    )
    upgrade = serializers.SerializerMethodField()
    development = serializers.SerializerMethodField()
    market_source = serializers.SerializerMethodField()
    market_update = serializers.SerializerMethodField()
    market_revocation = serializers.SerializerMethodField()
    market_deprecation = serializers.SerializerMethodField()
    market_listed = serializers.SerializerMethodField()

    class Meta:
        model = Plugin
        fields = [
            "identifier",
            "name",
            "description",
            "state",
            "trust",
            "current_version",
            "icon_url",
            "frame_origin",
            "grant_count",
            "pending_package",
            "purge_after",
            "needs_attention",
            "upgrade",
            "development",
            "market_source",
            "market_update",
            "market_revocation",
            "market_deprecation",
            "market_listed",
            "created_at",
        ]
        read_only_fields = fields

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._listing_notices: dict[int, BoundListingNotice | None] = {}

    @extend_schema_field(MarketUpdateSerializer(allow_null=True))
    def get_market_update(self, plugin: Plugin) -> dict | None:
        """The newer version the plugin's bound market source offers; null when it offers
        none, or the plugin came from an upload or its source was removed."""
        updates = self.context.get("market_updates")
        update: MarketUpdate | None = (
            updates[plugin.pk] if updates is not None else market_update_of(plugin)
        )
        return MarketUpdateSerializer(update).data if update is not None else None

    @extend_schema_field(MarketRevocationSerializer(allow_null=True))
    def get_market_revocation(self, plugin: Plugin) -> dict | None:
        """The bound market source's revocation of the version the plugin runs; null when that
        version is not revoked. It stays after the source is removed, and goes once the plugin
        runs another version or the market withdraws it. EpicStaff only warns: the plugin keeps
        running until a Superadmin updates, suspends or uninstalls it."""
        revocations = self.context.get("market_revocations")
        notice: PluginRevocationNotice | None = (
            revocations[plugin.pk]
            if revocations is not None
            else revocation_notices_for([plugin])[plugin.pk]
        )
        return MarketRevocationSerializer(notice).data if notice is not None else None

    @extend_schema_field(MarketDeprecationSerializer(allow_null=True))
    def get_market_deprecation(self, plugin: Plugin) -> dict | None:
        """The bound market source's deprecation of the version the plugin runs, from its
        listing as the last sync stored it, listed or not; null when it is not deprecated, the
        plugin came from an upload or its source was removed."""
        notice = self._listing_notice(plugin)
        if notice is None or notice.deprecation is None:
            return None
        return MarketDeprecationSerializer(notice.deprecation).data

    @extend_schema_field(serializers.BooleanField(allow_null=True))
    def get_market_listed(self, plugin: Plugin) -> bool | None:
        """Whether the bound market source still lists the plugin. `false`: the Store no longer
        shows it, but updates still arrive from the source. Null for an upload, a removed
        source, or a source whose index no longer has the plugin at all."""
        notice = self._listing_notice(plugin)
        return notice.listed if notice is not None else None

    def _listing_notice(self, plugin: Plugin) -> BoundListingNotice | None:
        notices = self.context.get("market_listing_notices")
        if notices is not None:
            return notices[plugin.pk]
        if plugin.pk not in self._listing_notices:
            self._listing_notices[plugin.pk] = bound_listing_notices_for([plugin])[plugin.pk]
        return self._listing_notices[plugin.pk]

    @extend_schema_field(MarketSourceRefSerializer(allow_null=True))
    def get_market_source(self, plugin: Plugin) -> dict | None:
        """The market source the plugin was installed from; null for an upload. A plugin
        whose source was removed keeps its URL, with a null id and name."""
        return market_source_ref(plugin)

    @extend_schema_field(PluginDevelopmentPortsSerializer(allow_null=True))
    def get_development(self, plugin: Plugin) -> dict | None:
        """The stored development target's ports; null unless development mode is on and a
        target is stored."""
        return routed_ports(plugin)

    @extend_schema_field(UpgradeSummarySerializer(allow_null=True))
    def get_upgrade(self, plugin: Plugin) -> dict | None:
        """The open upgrade, if any."""
        upgrade = open_upgrade_from_summary(plugin)
        if upgrade is None:
            return None
        return {"to_version": upgrade.to_version, "stage": upgrade.stage, "failed": upgrade.failed}

    def get_trust(self, plugin: Plugin) -> str | None:
        package = plugin.current_package or self._pending(plugin)
        return package.trust if package else None

    def get_current_version(self, plugin: Plugin) -> str | None:
        return plugin.current_package.version if plugin.current_package else None

    def get_icon_url(self, plugin: Plugin) -> str | None:
        return icon_url(plugin)

    def get_frame_origin(self, plugin: Plugin) -> str:
        return PluginOrigins().frame_origin(plugin.identifier)

    def get_pending_package(self, plugin: Plugin) -> dict | None:
        pending = self._pending(plugin)
        if pending is None:
            return None
        return {"id": pending.id, "version": pending.version, "trust": pending.trust}

    @staticmethod
    def _pending(plugin: Plugin) -> PluginPackage | None:
        return plugin.pending_packages[0] if plugin.pending_packages else None


class UpgradeHookCountsSerializer(serializers.Serializer):
    upgrading = serializers.IntegerField()
    upgrade_failed = serializers.IntegerField()


class PluginDetailSerializer(PluginSummarySerializer):
    """A plugin's detail page; expects a `Plugin.objects.with_summary()` row."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._databases: dict[int, PluginDatabase | None] = {}

    current_package = serializers.SerializerMethodField()
    allowed_actions = serializers.SerializerMethodField()
    purge_progress = serializers.SerializerMethodField()
    open_upgrade = serializers.SerializerMethodField()
    last_upgrade = serializers.SerializerMethodField()
    upgrade_hooks = serializers.SerializerMethodField()
    development_mode = serializers.SerializerMethodField()

    class Meta(PluginSummarySerializer.Meta):
        fields = [
            *PluginSummarySerializer.Meta.fields,
            "current_package",
            "allowed_actions",
            "uninstall_requested_at",
            "purge_started_at",
            "purge_progress",
            "open_upgrade",
            "last_upgrade",
            "upgrade_hooks",
            "development_mode",
        ]
        read_only_fields = fields

    def get_development_mode(self, plugin: Plugin) -> bool:
        """PLUGINS_DEV_MODE as django_app reads it now: the Development tab shows only then."""
        return development_mode_on()

    @extend_schema_field(PluginUpgradeSerializer(allow_null=True))
    def get_open_upgrade(self, plugin: Plugin) -> dict | None:
        upgrade = open_upgrade_from_summary(plugin)
        return self._upgrade(plugin, upgrade) if upgrade is not None else None

    @extend_schema_field(PluginUpgradeSerializer(allow_null=True))
    def get_last_upgrade(self, plugin: Plugin) -> dict | None:
        """The latest upgrade that is over."""
        upgrade = (
            PluginUpgrade.objects.filter(plugin=plugin)
            .exclude(stage__in=OPEN_UPGRADE_STAGES)
            .select_related("started_by", "from_package", "to_package")
            .defer("from_package__icon_bytes", "to_package__icon_bytes")
            .order_by("-started_at", "-pk")
            .first()
        )
        return self._upgrade(plugin, upgrade) if upgrade is not None else None

    @extend_schema_field(UpgradeHookCountsSerializer)
    def get_upgrade_hooks(self, plugin: Plugin) -> dict[str, int]:
        """How many organizations are still being upgraded, and how many failed."""
        counts = dict(
            PluginGrant.objects.filter(
                plugin=plugin, state__in=(GrantState.UPGRADING, GrantState.UPGRADE_FAILED)
            )
            .values("state")
            .annotate(count=Count("pk"))
            .values_list("state", "count")
        )
        return {
            "upgrading": counts.get(GrantState.UPGRADING, 0),
            "upgrade_failed": counts.get(GrantState.UPGRADE_FAILED, 0),
        }

    def _upgrade(self, plugin: Plugin, upgrade: PluginUpgrade) -> dict:
        if plugin.pk not in self._databases:
            self._databases[plugin.pk] = (
                PluginDatabase.objects.filter(plugin=plugin).only("pk", "ledger").first()
            )
        return PluginUpgradeSerializer(
            upgrade, context={"plugin_database": self._databases[plugin.pk]}
        ).data

    @extend_schema_field(
        serializers.ListField(
            child=serializers.ChoiceField(
                choices=[action.value for action in PluginLifecycleAction]
            )
        )
    )
    def get_allowed_actions(self, plugin: Plugin) -> list[str]:
        """The lifecycle actions the plugin allows now: the only input of the frontend's buttons."""
        facts = PluginActionFacts.of(plugin, open_upgrade_from_summary(plugin))
        return [action.value for action in allowed_plugin_actions(plugin, facts)]

    @extend_schema_field(PluginPurgeProgressSerializer(allow_null=True))
    def get_purge_progress(self, plugin: Plugin) -> dict | None:
        progress = purge_progress(plugin)
        return PluginPurgeProgressSerializer(progress).data if progress is not None else None

    def get_current_package(self, plugin: Plugin) -> dict | None:
        if plugin.current_package_id is None:
            return None
        # The summary queryset defers the manifest and icon; the review needs both.
        package = (
            PluginPackage.objects.select_related(
                "plugin", "uploaded_by", "approved_by", "market_source"
            )
            .defer(*(f"market_source__{field}" for field in MARKET_SOURCE_DETAIL_FIELDS))
            .get(pk=plugin.current_package_id)
        )
        return PackageReviewSerializer(package).data


class PluginGrantSerializer(serializers.ModelSerializer):
    """A grant in the SuperAdmin's list: a `PluginGrant.objects.with_admin_details()` row, with
    `owned_resource_count` set by `with_owned_resource_counts`."""

    plugin_identifier = serializers.CharField(source="plugin.identifier")
    organization = serializers.SerializerMethodField()
    granted_by = UserRefSerializer(source="created_by", allow_null=True)
    granted_at = serializers.DateTimeField(source="created_at")
    service_account = serializers.SerializerMethodField()
    install_hook = serializers.SerializerMethodField()
    upgrade_hook = serializers.SerializerMethodField()
    owned_resource_count = serializers.IntegerField()
    allowed_actions = serializers.SerializerMethodField()
    suspension_cause = serializers.ChoiceField(choices=SuspensionCause.choices, allow_null=True)
    org_removed_hook = serializers.SerializerMethodField()

    class Meta:
        model = PluginGrant
        fields = [
            "id",
            "plugin_identifier",
            "organization",
            "state",
            "granted_by",
            "granted_at",
            "suspended_at",
            "suspension_cause",
            "purge_after",
            "purge_started_at",
            "last_purge_error",
            "last_hook_error",
            "service_account",
            "install_hook",
            "installed_version",
            "upgrade_hook",
            "org_removed_hook",
            "owned_resource_count",
            "allowed_actions",
        ]
        read_only_fields = fields

    @extend_schema_field(UpgradeHookSerializer(allow_null=True))
    def get_upgrade_hook(self, grant: PluginGrant) -> dict | None:
        """The grant's latest upgrade job."""
        if not grant.upgrade_jobs:
            return None
        job = grant.upgrade_jobs[0]
        return {
            "state": job.state,
            "attempt": job.attempt,
            "from_version": job.previous_version,
            "next_attempt_at": datetime_text(job.next_attempt_at),
            "started_at": datetime_text(job.claimed_at),
            "finished_at": datetime_text(job.finished_at),
            "error": job.error,
        }

    def get_organization(self, grant: PluginGrant) -> dict:
        return {"id": grant.org_id, "name": grant.org.name}

    def get_service_account(self, grant: PluginGrant) -> dict | None:
        # A grant of a plugin without a backend has none (reverse one-to-one).
        account = getattr(grant, "service_account", None)
        if account is None:
            return None
        return {
            "created_at": datetime_text(account.created_at),
            "key_last_used_at": datetime_text(grant.key_last_used_at),
        }

    def get_install_hook(self, grant: PluginGrant) -> dict | None:
        if not grant.install_jobs:
            return None
        job = grant.install_jobs[0]
        return {
            "state": job.state,
            "attempt": job.attempt,
            "started_at": datetime_text(job.claimed_at),
            "finished_at": datetime_text(job.finished_at),
            "error": job.error,
        }

    @extend_schema_field(OrgRemovedJobSerializer(allow_null=True))
    def get_org_removed_hook(self, grant: PluginGrant) -> dict | None:
        """The grant's latest organization removed job, while its data is deleted."""
        if not grant.org_removed_jobs:
            return None
        return OrgRemovedJobSerializer(grant.org_removed_jobs[0]).data

    @extend_schema_field(
        serializers.ListField(
            child=serializers.ChoiceField(choices=[action.value for action in GrantAction])
        )
    )
    def get_allowed_actions(self, grant: PluginGrant) -> list[str]:
        """The lifecycle actions the grant allows now: the only input of the frontend's buttons."""
        return [action.value for action in allowed_grant_actions(grant)]
