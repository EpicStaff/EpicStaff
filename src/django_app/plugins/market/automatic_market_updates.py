"""Updating the plugins of an `automatic` market source by themselves, after a sync it accepted.

Only stable SemVer releases are installed by themselves, whether or not the source offers beta
versions, and whatever channel a pre-release is labelled with: each plugin's candidate is its
offer's automatic target (`MarketUpdate.automatic_target`), so a newer beta never hides a newer
stable release. A release goes through only when it brings nothing new to approve
(`packages.upgrade_review.AUTOMATIC_UPDATE_BLOCKERS`). It runs the pipeline a Superadmin's
update runs: the Store install's download and checks (size, SHA-256, the source's pinned keys,
revocations, expiry), then the approval, whose upgrade checks access growth again under the
plugin's lock. The system is the actor throughout (`None`); the upgrade is marked `automatic`.

Outcomes:
- started: the upgrade began (a plugin without a backend is already on the new version);
- held: something needs a Superadmin's review, so the system rejects its own package and records
  the reasons;
- failed: the install or the approval was refused, or an unexpected error stopped it; recorded
  and emailed once;
- skipped, nothing recorded: the market was unreachable (the next sync tries again), the index
  expired (the stale email covers it), or a person took over (a package waits for review, the
  plugin was uninstalled, the system's package was decided meanwhile).
A plugin keeps one attempt row, its latest: the version it names is not tried again while it is
the version the source offers, and a newer release replaces it. Only the target version of an
automatic upgrade, however that upgrade ended, is never tried again by itself. A Superadmin can
still review any of them as an update.

A package of the system's own (no uploader, from this source) that a stopped worker left pending
review is rejected before the plugins are picked, so it never blocks the plugin's updates.
"""

import contextlib
import secrets

from django.utils import timezone
from utils.exceptions import CustomAPIExeption
from utils.logger import logger

from plugins.audit import AutomaticUpdateLogOutcome, log_market_automatic_update
from plugins.exceptions import (
    AutomaticUpdateSkippedError,
    MarketError,
    MarketIndexExpiredError,
    PackageNotPendingError,
    PluginPackageNotFoundError,
    PluginUninstallingError,
    PluginVersionNotNewerError,
    ReviewOutdatedError,
)
from plugins.lifecycle.installation_service import PluginInstallationService
from plugins.market.market_automatic_update_alert import MarketAutomaticUpdateAlert
from plugins.market.market_install_service import MarketInstallService
from plugins.market.market_updates import market_updates_for
from plugins.models import (
    AutomaticUpdateOutcome,
    MarketFailureCode,
    MarketSource,
    MarketUpdatePolicy,
    Plugin,
    PluginAutomaticUpdateAttempt,
    PluginPackage,
    PluginState,
    ReviewState,
)
from plugins.models.installed_from_market import MAX_AUTOMATIC_UPDATE_MESSAGE_LENGTH
from plugins.packages.upgrade_review import automatic_update_blockers, review_upgrade

# At most this many packages are downloaded per sync; the rest wait for the next one. The worker
# serves one stream entry at a time, so one source must not hold back every other source's sync
# for an hour of downloads (PACKAGE_DOWNLOAD_DEADLINE_SECONDS each).
MAX_AUTOMATIC_UPDATES_PER_RUN = 5
# Market failures of the install that are not the release's fault: tried again by a later sync.
_TRANSIENT_MARKET_FAILURES = (
    MarketFailureCode.UNREACHABLE,
    MarketFailureCode.SOURCE_NOT_FOUND,
    # A refused or undecryptable read token: tried again once a Superadmin replaces it.
    MarketFailureCode.ACCESS_DENIED,
)
# A person, another worker's automatic update or the plugin's lifecycle took over before or
# during the install (a version not newer: it was installed meanwhile).
_TAKEN_OVER_AT_INSTALL = (
    AutomaticUpdateSkippedError,
    PluginUninstallingError,
    PluginVersionNotNewerError,
)
# The system's own package was decided by a person meanwhile: it is theirs now, left as it is.
_DECIDED_BY_A_PERSON = (PackageNotPendingError, PluginPackageNotFoundError)
# The plugin moved under the approval: the system's package is discarded, nothing recorded.
_TAKEN_OVER_AT_APPROVAL = (ReviewOutdatedError, PluginUninstallingError)


class AutomaticMarketUpdates:
    """Update each plugin bound to an `automatic` source to the version the source offers.

    Args:
        market_installs: Downloads a release and keeps it pending review.
        installation: Approves or rejects the pending package.
        alert: Emails the Superadmins about the failed attempts of a run.
        clock: When an attempt is recorded, and what the index's expiry is judged against.
    """

    def __init__(
        self,
        market_installs: MarketInstallService | None = None,
        installation: PluginInstallationService | None = None,
        alert: MarketAutomaticUpdateAlert | None = None,
        clock=timezone.now,
    ):
        self._installation = installation or PluginInstallationService()
        self._market_installs = market_installs or MarketInstallService(
            installation=self._installation
        )
        self._alert = alert or MarketAutomaticUpdateAlert()
        self._clock = clock

    def run(self, source_id: int) -> None:
        """Update the source's plugins whose offered update `will_install_automatically`.

        That is the one rule (`market_updates._installs_automatically`) the admin pages show:
        an `automatic` source with a current index, a running plugin with no open upgrade and
        no package waiting for review, and a version never held, failed or upgraded to
        automatically. At most `MAX_AUTOMATIC_UPDATES_PER_RUN` per run, by identifier. One
        plugin's error never stops the others. Then one email about this run's failures
        (`MarketAutomaticUpdateAlert`).
        """
        # A short cut for the many manual sources: the rule itself checks the policy again.
        source = MarketSource.objects.only("id", "update_policy").filter(pk=source_id).first()
        if source is None or source.update_policy != MarketUpdatePolicy.AUTOMATIC:
            return
        offers = self._offers(source.pk)
        failed: list[int] = []
        for plugin, version in offers[:MAX_AUTOMATIC_UPDATES_PER_RUN]:
            attempt = self._update_guarded(source.pk, plugin, version)
            if attempt is not None and attempt.outcome == AutomaticUpdateOutcome.FAILED:
                failed.append(attempt.pk)
        if len(offers) > MAX_AUTOMATIC_UPDATES_PER_RUN:
            logger.info(
                "Market source {}: {} more automatic updates wait for the next sync",
                source.pk,
                len(offers) - MAX_AUTOMATIC_UPDATES_PER_RUN,
            )
        self._alert.send(failed)

    def _offers(self, source_id: int) -> list[tuple[Plugin, str]]:
        """The plugins to update and the version for each, by identifier."""
        self._discard_leftovers(source_id)
        plugins = list(
            Plugin.objects.with_summary()
            .filter(market_source_id=source_id, state=PluginState.RUNNING)
            .order_by("identifier")
        )
        updates = market_updates_for(plugins)
        targets = [
            (plugin, updates[plugin.pk].automatic_target if updates[plugin.pk] else None)
            for plugin in plugins
        ]
        return [
            (plugin, target.version)
            for plugin, target in targets
            if target is not None and target.will_install_automatically
        ]

    def _discard_leftovers(self, source_id: int) -> None:
        """Reject the packages an automatic update of this source left pending review when its
        worker stopped between the install and the approval: no uploader, from this source, of
        a plugin installed from it. A person's package always names its uploader."""
        leftovers = PluginPackage.objects.filter(
            review_state=ReviewState.PENDING,
            uploaded_by__isnull=True,
            market_source_id=source_id,
            plugin__market_source_id=source_id,
            plugin__current_package__isnull=False,
        ).values_list("pk", "plugin__identifier", "version")
        for package_id, identifier, version in leftovers:
            logger.warning(
                "Market source {}: rejecting {} {}, a package an automatic update left pending "
                "review",
                source_id,
                identifier,
                version,
            )
            self._discard(package_id)

    def _update_guarded(
        self, source_id: int, plugin: Plugin, version: str
    ) -> PluginAutomaticUpdateAttempt | None:
        try:
            return self._update(source_id, plugin, version)
        except Exception:
            reference = secrets.token_hex(6)
            logger.exception(
                "Market source {}: the automatic update of {} to {} stopped on an unexpected "
                "error (reference {})",
                source_id,
                plugin.identifier,
                version,
                reference,
            )
        try:
            return self._record_failure(
                source_id,
                plugin,
                version,
                f"An unexpected error stopped the automatic update (reference {reference}).",
                code="unexpected",
            )
        except Exception:
            # The plugin was deleted meanwhile, or the database is failing: nothing to record.
            logger.exception(
                "Market source {}: the failed automatic update of {} could not be recorded",
                source_id,
                plugin.identifier,
            )
            return None

    def _update(
        self, source_id: int, plugin: Plugin, version: str
    ) -> PluginAutomaticUpdateAttempt | None:
        try:
            package = self._market_installs.install(
                source_id, plugin.identifier, version, None, automatic=True
            )
        except (*_TAKEN_OVER_AT_INSTALL, MarketIndexExpiredError) as reason:
            return self._skip(source_id, plugin, version, _code_of(reason))
        except MarketError as failure:
            if failure.failure_code in _TRANSIENT_MARKET_FAILURES:
                return self._skip(source_id, plugin, version, failure.failure_code)
            return self._record_refusal(source_id, plugin, version, failure)
        except CustomAPIExeption as refusal:
            return self._record_refusal(source_id, plugin, version, refusal)
        return self._judge_and_approve(source_id, plugin, version, package.pk)

    def _judge_and_approve(
        self, source_id: int, plugin: Plugin, version: str, package_id: int
    ) -> PluginAutomaticUpdateAttempt | None:
        """Hold or approve the system's package; whatever stops it unexpectedly, the package
        is rejected first."""
        try:
            return self._hold_or_approve(source_id, plugin, version, package_id)
        except Exception:
            self._discard(package_id)
            raise

    def _hold_or_approve(
        self, source_id: int, plugin: Plugin, version: str, package_id: int
    ) -> PluginAutomaticUpdateAttempt | None:
        pending = (
            PluginPackage.objects.select_related("plugin", "plugin__current_package")
            .filter(pk=package_id)
            .first()
        )
        review = review_upgrade(pending) if pending is not None else None
        if review is None:
            # A person approved or rejected the system's package meanwhile: it is theirs.
            return self._skip(source_id, plugin, version, PackageNotPendingError.default_code)
        blockers = automatic_update_blockers(review)
        if blockers:
            self._discard(package_id)
            log_market_automatic_update(
                source_id=source_id,
                plugin=plugin.identifier,
                version=version,
                outcome=AutomaticUpdateLogOutcome.HELD,
                reasons=blockers,
            )
            return self._record(plugin, version, AutomaticUpdateOutcome.HELD, reasons=blockers)
        try:
            self._installation.approve(
                package_id,
                None,
                reviewed_against_package_id=review.review.baseline_package_id,
                automatic=True,
            )
        except _DECIDED_BY_A_PERSON as reason:
            return self._skip(source_id, plugin, version, _code_of(reason))
        except _TAKEN_OVER_AT_APPROVAL as reason:
            self._discard(package_id)
            return self._skip(source_id, plugin, version, _code_of(reason))
        except CustomAPIExeption as refusal:
            self._discard(package_id)
            return self._record_refusal(source_id, plugin, version, refusal)
        log_market_automatic_update(
            source_id=source_id,
            plugin=plugin.identifier,
            version=version,
            outcome=AutomaticUpdateLogOutcome.STARTED,
        )
        return None

    def _discard(self, package_id: int) -> None:
        """Reject the system's own package, so no package nobody asked for waits for review
        (it would block uploads and the Superadmin's update); one a person decided is theirs."""
        with contextlib.suppress(*_DECIDED_BY_A_PERSON):
            self._installation.reject(package_id, None)

    def _skip(self, source_id: int, plugin: Plugin, version: str, code: str) -> None:
        log_market_automatic_update(
            source_id=source_id,
            plugin=plugin.identifier,
            version=version,
            outcome=AutomaticUpdateLogOutcome.SKIPPED,
            code=code,
        )

    def _record_refusal(
        self, source_id: int, plugin: Plugin, version: str, refusal: CustomAPIExeption
    ) -> PluginAutomaticUpdateAttempt:
        return self._record_failure(
            source_id, plugin, version, str(refusal.detail), code=_code_of(refusal)
        )

    def _record_failure(
        self, source_id: int, plugin: Plugin, version: str, message: str, *, code: str
    ) -> PluginAutomaticUpdateAttempt:
        log_market_automatic_update(
            source_id=source_id,
            plugin=plugin.identifier,
            version=version,
            outcome=AutomaticUpdateLogOutcome.FAILED,
            code=code,
        )
        return self._record(plugin, version, AutomaticUpdateOutcome.FAILED, message=message)

    def _record(
        self,
        plugin: Plugin,
        version: str,
        outcome: str,
        *,
        reasons: list[str] | None = None,
        message: str | None = None,
    ) -> PluginAutomaticUpdateAttempt:
        attempt, _ = PluginAutomaticUpdateAttempt.objects.update_or_create(
            plugin_id=plugin.pk,
            defaults={
                "version": version,
                "outcome": outcome,
                "reasons": reasons or [],
                "message": message[:MAX_AUTOMATIC_UPDATE_MESSAGE_LENGTH] if message else None,
                "attempted_at": self._clock(),
                "alerted_at": None,
            },
        )
        return attempt


def _code_of(error: Exception) -> str:
    """The API code of a refusal, or the class name of an internal exception, for the log."""
    code = getattr(error, "default_code", None)
    return str(code) if code else type(error).__name__
