from functools import cached_property

from django.conf import settings
from django.db import models
from django.db.models import BooleanField, Count, Exists, ExpressionWrapper, OuterRef, Prefetch, Q
from epicstaff_plugin.contracts.manifest import PluginManifest
from epicstaff_plugin.contracts.market import BUILD_ORIGINS, CHANNELS, SOURCE_VISIBILITIES

from plugins.models.enums import GrantState, PluginState, ReviewState, SignatureStatus, Trust

# Large columns a plugin list never shows.
PACKAGE_DETAIL_FIELDS = ("icon_bytes", "manifest")
# Large columns of a market source that a plugin's source line never shows.
MARKET_SOURCE_DETAIL_FIELDS = ("market_document", "skipped_entries", "revocations")
# The longest market base URL (`MarketUrl`), kept with a package and a plugin.
MAX_MARKET_SOURCE_URL_LENGTH = 2048
SOURCE_VISIBILITY_CHOICES = [(visibility, visibility) for visibility in SOURCE_VISIBILITIES]
BUILD_ORIGIN_CHOICES = [(origin, origin) for origin in BUILD_ORIGINS]
CHANNEL_CHOICES = [(channel, channel) for channel in CHANNELS]
# The longest declared repository URL the market protocol accepts (`HttpsUrl`).
MAX_DECLARED_REPOSITORY_LENGTH = 2048


def market_source_url_with_source() -> Q:
    """The rule of a market binding: a row pointing at a source keeps its URL too."""
    return Q(market_source__isnull=True) | Q(market_source_url__isnull=False)


def declared_source_only_from_the_developer() -> Q:
    """The market protocol's rule for a package's declared source: its repository and commit
    come together, and only with a package the developer built."""
    # `isnull=False` is not redundant: SQL compares NULL = 'developer' as unknown, and a CHECK
    # passes on unknown, so a declared source with no build origin would be let through.
    return Q(
        market_declared_source_repository__isnull=True,
        market_declared_source_commit__isnull=True,
    ) | Q(
        market_build_origin__isnull=False,
        market_build_origin="developer",
        market_declared_source_repository__isnull=False,
        market_declared_source_commit__isnull=False,
    )


class PluginQuerySet(models.QuerySet):
    def with_summary(self) -> "PluginQuerySet":
        """Load what a plugin summary shows in a fixed number of queries.

        Adds `grant_count` (active grants), `needs_attention` (an organization removed job
        failed for good, the node failed to remove the plugin, a grant's data could not all
        be deleted yet, the open upgrade failed, or an organization's upgrade failed),
        `pending_packages` (a list holding the pending package, if any) and `open_upgrades`
        (a list holding the open upgrade, if any, with its packages). The current package
        comes without its icon and manifest, the placement, the development target and the
        market source it was installed from with it.
        """
        # Imported here: these modules import this one.
        from plugins.models.enums import PlacementRemovalState
        from plugins.models.grant import PluginGrant
        from plugins.models.hook_job import HookJobKind, HookJobState, PluginHookJob
        from plugins.models.node import PluginPlacement
        from plugins.models.upgrade import OPEN_UPGRADE_STAGES, PluginUpgrade

        needs_attention = ExpressionWrapper(
            Exists(
                PluginHookJob.objects.filter(
                    plugin=OuterRef("pk"),
                    kind=HookJobKind.ORG_REMOVED,
                    state=HookJobState.FAILED,
                )
            )
            | Exists(
                PluginPlacement.objects.filter(
                    plugin=OuterRef("pk"), removal_state=PlacementRemovalState.FAILED
                )
            )
            | Exists(
                PluginGrant.objects.filter(
                    plugin=OuterRef("pk"),
                    state=GrantState.PURGING,
                    last_purge_error__isnull=False,
                )
            )
            | Exists(
                PluginUpgrade.objects.filter(
                    plugin=OuterRef("pk"),
                    stage__in=OPEN_UPGRADE_STAGES,
                    failed_at__isnull=False,
                )
            )
            | Exists(
                PluginGrant.objects.filter(plugin=OuterRef("pk"), state=GrantState.UPGRADE_FAILED)
            ),
            output_field=BooleanField(),
        )
        return (
            self.with_upgrade_facts()
            .select_related("placement", "development_target")
            .annotate(
                grant_count=Count(
                    "grants", filter=Q(grants__state=GrantState.ACTIVE), distinct=True
                ),
                needs_attention=needs_attention,
            )
        )

    def with_upgrade_facts(self, *, with_manifest: bool = False) -> "PluginQuerySet":
        """Load what a plugin's upgrade and market update facts need, in three queries.

        The current package (without its icon, and without its manifest unless
        `with_manifest`), the market source it was installed from (without its large columns),
        `pending_packages` (a list holding the pending package, if any) and `open_upgrades` (a
        list holding the open upgrade, if any, with its packages): what
        `market_updates.market_updates_for` and an organization's plugin state read.
        """
        # Imported here: these modules import this one.
        from plugins.models.upgrade import OPEN_UPGRADE_STAGES, PluginUpgrade

        deferred = ["current_package__icon_bytes"]
        if not with_manifest:
            deferred.append("current_package__manifest")
        return (
            self.select_related("current_package", "market_source")
            .defer(
                *deferred,
                *(f"market_source__{field}" for field in MARKET_SOURCE_DETAIL_FIELDS),
            )
            .prefetch_related(
                Prefetch(
                    "packages",
                    queryset=PluginPackage.objects.filter(review_state=ReviewState.PENDING).only(
                        "id", "plugin_id", "version", "trust"
                    ),
                    to_attr="pending_packages",
                ),
                Prefetch(
                    "upgrades",
                    queryset=PluginUpgrade.objects.filter(stage__in=OPEN_UPGRADE_STAGES)
                    .select_related("to_package", "from_package")
                    .defer("to_package__icon_bytes", "from_package__icon_bytes"),
                    to_attr="open_upgrades",
                ),
            )
        )


class Plugin(models.Model):
    """A plugin installed for the whole deployment.

    Deployment-wide, not organization-owned: only SuperAdmins manage plugins, and a
    `PluginGrant` gives one to an organization. The row exists from the first upload of its
    identifier; `current_package` is the approved package, None until the first approval.
    """

    identifier = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=64)
    description = models.CharField(max_length=500)
    # The market source the plugin was installed from, copied from its first approved package;
    # both None for a plugin installed from an upload. Removing the source clears the key and
    # keeps the URL, so a plugin whose URL is set stays bound to its market (no upload can
    # replace it) and still shows where it came from.
    market_source = models.ForeignKey(
        "plugins.MarketSource",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="installed_plugins",
    )
    market_source_url = models.CharField(
        max_length=MAX_MARKET_SOURCE_URL_LENGTH, null=True, blank=True
    )
    state = models.CharField(
        max_length=32, choices=PluginState.choices, default=PluginState.UPLOADED
    )
    # RESTRICT, not PROTECT: deleting the plugin may still cascade to this package.
    current_package = models.ForeignKey(
        "plugins.PluginPackage",
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        related_name="+",
    )
    # The SuperAdmin's lowered limits, by limit name; they can only lower what the manifest
    # asks for (plugins.configuration.limits).
    limit_overrides = models.JSONField(default=dict, blank=True)
    # Set by an uninstall: its data is kept until `purge_after`, then the plugin is deleted.
    uninstall_requested_at = models.DateTimeField(null=True, blank=True)
    purge_after = models.DateTimeField(null=True, blank=True)
    # When its deletion began; the row itself is deleted once the deletion is done.
    purge_started_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = PluginQuerySet.as_manager()

    class Meta:
        indexes = [
            # The grace-period sweep asks for uninstalled plugins whose time is up.
            models.Index(fields=["state", "purge_after"], name="plugins_plugin_state_purge"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=market_source_url_with_source(),
                name="plugins_plugin_market_source_has_url",
            ),
        ]

    def __str__(self) -> str:
        return self.identifier


class PluginPackage(models.Model):
    """One uploaded `.esplugin` file of a plugin, with what its review needs.

    The file itself lives in the plugin package bucket under `storage_key`. `manifest` holds
    the validated manifest; the icon, and the app menu's icons (`navigation_icons`), are
    copied out so the review and the public icon endpoints never open the package. At most
    one package per plugin is pending review.
    """

    plugin = models.ForeignKey(Plugin, on_delete=models.CASCADE, related_name="packages")
    version = models.CharField(max_length=64)
    sha256 = models.CharField(max_length=64)
    size = models.BigIntegerField()
    storage_key = models.CharField(max_length=255)
    manifest = models.JSONField()
    trust = models.CharField(max_length=16, choices=Trust.choices)
    signature_status = models.CharField(max_length=16, choices=SignatureStatus.choices)
    signer_key_id = models.CharField(max_length=16, null=True, blank=True)
    signer_key_name = models.CharField(max_length=64, null=True, blank=True)
    # The minisign public key (`RW...`) the signature verified with, as trusted when the
    # verdict was taken; set exactly when `trust` is trusted, so the plugin node checks the
    # signature with the key EpicStaff checked it with, whatever the trusted keys are today.
    signer_public_key = models.CharField(max_length=64, null=True, blank=True)
    # Where the package came from: both None for an upload. A package downloaded from a market
    # source is judged with that source's pinned keys only (`PackageProvenance`); removing the
    # source clears the key and keeps the URL, and such a package can no longer be approved.
    market_source = models.ForeignKey(
        "plugins.MarketSource",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    market_source_url = models.CharField(
        max_length=MAX_MARKET_SOURCE_URL_LENGTH, null=True, blank=True
    )
    # Whether the repository the version was built from could be read by anyone, as the
    # market's listing said when the install began (by hand or by an automatic update):
    # `private` means the source link cannot be checked, and the market's review is what
    # the reviewer trusts. None for an upload, and for a listing that does not say.
    market_source_visibility = models.CharField(
        max_length=16, choices=SOURCE_VISIBILITY_CHOICES, null=True, blank=True
    )
    # Who built the package, as the market's listing said when the install began (by hand or
    # by an automatic update): `market` built it from the version's source, `developer` built
    # and uploaded it, and the market checked, reviewed and re-signed it. None for an upload,
    # and for a listing that does not say.
    market_build_origin = models.CharField(
        max_length=16, choices=BUILD_ORIGIN_CHOICES, null=True, blank=True
    )
    # The repository and commit the developer says they built the package from. Declared by
    # the developer, not verified: nobody fetched or built it. Only with a `developer` build.
    market_declared_source_repository = models.URLField(
        max_length=MAX_DECLARED_REPOSITORY_LENGTH, null=True, blank=True
    )
    market_declared_source_commit = models.CharField(max_length=64, null=True, blank=True)
    # The channel the market's listing published the version on when the install began
    # (`stable` or `beta`), so its review can say it is a beta. None for an upload.
    market_channel = models.CharField(max_length=16, choices=CHANNEL_CHOICES, null=True, blank=True)
    review_state = models.CharField(
        max_length=16, choices=ReviewState.choices, default=ReviewState.PENDING
    )
    icon_bytes = models.BinaryField()
    icon_media_type = models.CharField(max_length=32)
    spa_file_count = models.PositiveIntegerField(default=0)
    spa_bytes = models.PositiveBigIntegerField(default=0)
    wheel_count = models.PositiveIntegerField(default=0)
    migration_count = models.PositiveIntegerField(default=0)
    # Every migration file of the package, `{name, sha256}` sorted by name, from CONTENTS.json.
    migration_files = models.JSONField(default=list, blank=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    approved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["plugin", "version"], name="plugins_package_plugin_version_uniq"
            ),
            models.UniqueConstraint(
                fields=["plugin"],
                condition=Q(review_state=ReviewState.PENDING),
                name="plugins_package_one_pending_per_plugin",
            ),
            models.CheckConstraint(
                condition=market_source_url_with_source(),
                name="plugins_package_market_source_has_url",
            ),
            models.CheckConstraint(
                condition=declared_source_only_from_the_developer(),
                name="plugins_package_declared_source_by_developer",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.plugin_id}@{self.version}"

    @cached_property
    def parsed_manifest(self) -> PluginManifest:
        return PluginManifest.model_validate(self.manifest)


class PluginPackageNavigationIcon(models.Model):
    """One icon file of a package's app menu (`spa.navigation`), copied out of the package.

    A row of its own rather than a column on `PluginPackage`, so the queries that load
    packages never carry these bytes. The upload stores every icon the menu names, and only
    those: the package reader refuses any other file under `icons/`.
    """

    package = models.ForeignKey(
        PluginPackage, on_delete=models.CASCADE, related_name="navigation_icons"
    )
    # The package path the manifest names, `icons/<name>.svg|png`: 73 characters at most.
    path = models.CharField(max_length=80)
    media_type = models.CharField(max_length=32)
    icon_bytes = models.BinaryField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["package", "path"], name="plugins_navigation_icon_package_path_uniq"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.package_id}:{self.path}"
