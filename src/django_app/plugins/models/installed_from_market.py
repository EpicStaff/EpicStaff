"""What EpicStaff keeps about a plugin installed from a market after the install: the market's
revocations of the version it runs, and the latest automatic update that did not go through.

Deployment-wide, like `Plugin`: only Superadmins see them.
"""

from django.db import models
from epicstaff_plugin.contracts.versions import version_key

from plugins.models.enums import AutomaticUpdateOutcome
from plugins.models.plugin import MAX_MARKET_SOURCE_URL_LENGTH, Plugin

# The SDK's `Reason`: a revocation's reason is plain text of at most 200 characters.
MAX_REVOCATION_REASON_LENGTH = 200
# What an attempt keeps of why it failed; longer messages are cut.
MAX_AUTOMATIC_UPDATE_MESSAGE_LENGTH = 1000


def same_version(left: str, right: str) -> bool:
    """Whether two versions are the same release: SemVer, build metadata aside."""
    return version_key(left) == version_key(right)


class PluginRevocationNotice(models.Model):
    """The plugin's bound market source revoked `version`, a version the plugin ran when a sync
    found it.

    Copied from the source at sync time (`MarketRevocationNotices.reconcile`), with the source's
    name and URL, so the warning outlives the source's removal. It applies while the market has
    not withdrawn it and the plugin still runs that version (`applies_to`): an upgrade, a cancel
    or an abandon changes the running version, and the warning follows at once. `notified_at`
    is when the Superadmins were emailed about it; a revocation the market renews (a new
    `revoked_at`) clears it, so they are emailed again.
    """

    plugin = models.ForeignKey(Plugin, on_delete=models.CASCADE, related_name="revocation_notices")
    version = models.CharField(max_length=64)
    source = models.ForeignKey(
        "plugins.MarketSource",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    source_name = models.CharField(max_length=64)
    source_url = models.CharField(max_length=MAX_MARKET_SOURCE_URL_LENGTH)
    reason = models.CharField(max_length=MAX_REVOCATION_REASON_LENGTH)
    revoked_at = models.DateTimeField()
    replacement_version = models.CharField(max_length=64, null=True, blank=True)
    found_at = models.DateTimeField()
    notified_at = models.DateTimeField(null=True, blank=True)
    withdrawn_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["plugin", "version"], name="plugins_revocation_notice_plugin_version_uniq"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.plugin_id}@{self.version} revoked"

    def applies_to(self, plugin: Plugin) -> bool:
        """Whether the warning shows for `plugin` (this notice's plugin, with its current
        package): not withdrawn, and the version it runs is the revoked one."""
        current = plugin.current_package
        return (
            self.withdrawn_at is None
            and current is not None
            and same_version(self.version, current.version)
        )


class PluginAutomaticUpdateAttempt(models.Model):
    """The latest automatic update of the plugin that did not leave it on the new version.

    One row per plugin, replaced by the next attempt. `held`: the release brings something a
    Superadmin must review (`reasons`, the codes of `AUTOMATIC_UPDATE_BLOCKERS`), so the system
    rejected its own package. `failed`: the install, the approval or the upgrade failed
    (`message`). Either way that version is not tried automatically again. `alerted_at` is when
    the Superadmins were emailed about a failure; a held release sends no email.
    """

    plugin = models.OneToOneField(
        Plugin, on_delete=models.CASCADE, related_name="automatic_update_attempt"
    )
    version = models.CharField(max_length=64)
    outcome = models.CharField(max_length=16, choices=AutomaticUpdateOutcome.choices)
    reasons = models.JSONField(default=list, blank=True)
    message = models.CharField(
        max_length=MAX_AUTOMATIC_UPDATE_MESSAGE_LENGTH, null=True, blank=True
    )
    attempted_at = models.DateTimeField()
    alerted_at = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        return f"{self.plugin_id}@{self.version} {self.outcome}"

    def concerns(self, version: str) -> bool:
        return same_version(self.version, version)
