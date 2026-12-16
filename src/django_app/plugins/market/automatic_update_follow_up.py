"""Undoing the automatic upgrades that failed, on the market sync's next tick.

The upgrade pipeline never rolls back by itself: a failure leaves the upgrade in its stage for a
Superadmin to retry, replace, cancel or restore. An upgrade the system started by itself has
nobody watching it, so the system undoes its own unattended change: it cancels the failed
upgrade, and the previous version runs again. The releases an automatic update may install bring
no migration and no upgrade hook (`AUTOMATIC_UPDATE_BLOCKERS`), so a cancel is allowed after a
failure at any stage. An upgrade a person started, or took over by approving a newer target,
is never touched; neither is one a person took over since, by a Retry, a newer target or a
restore (each clears `PluginUpgrade.automatic`).
"""

import secrets

from django.db import transaction
from django.utils import timezone
from utils.logger import logger

from plugins.audit import AutomaticUpdateLogOutcome, log_market_automatic_update
from plugins.exceptions import PluginNotFoundError, UpgradeNotCancellableError
from plugins.lifecycle.lifecycle_locks import lock_existing_plugin
from plugins.lifecycle.open_upgrades import open_upgrade_of
from plugins.lifecycle.upgrade_service import PluginUpgradeService
from plugins.market.market_automatic_update_alert import MarketAutomaticUpdateAlert
from plugins.models import AutomaticUpdateOutcome, PluginAutomaticUpdateAttempt, PluginUpgrade
from plugins.models.upgrade import OPEN_UPGRADE_STAGES


class AutomaticUpdateFollowUp:
    """Cancel each failed automatic upgrade, record it as a failed attempt and email once.

    Args:
        upgrades: Cancels the upgrade.
        alert: Emails the Superadmins about the failures it records.
        clock: When an attempt is recorded.
    """

    def __init__(
        self,
        upgrades: PluginUpgradeService | None = None,
        alert: MarketAutomaticUpdateAlert | None = None,
        clock=timezone.now,
    ):
        self._upgrades = upgrades or PluginUpgradeService()
        self._alert = alert or MarketAutomaticUpdateAlert()
        self._clock = clock

    def run(self) -> None:
        """Follow up every open automatic upgrade that failed; run on each sync tick.

        Each is cancelled while it still is open, automatic and failed, checked under the
        plugin's lock, so a Superadmin's Retry, newer target or restore in the meantime keeps
        it. One that cannot be cancelled stays for a Superadmin, is reported once, and is tried
        again on each tick; once a later tick cancels it, the attempt says so and is emailed
        again. Either way the version is recorded as a failed attempt and not tried again.
        One upgrade's error never stops the others.
        """
        failed = list(
            PluginUpgrade.objects.filter(
                automatic=True, stage__in=OPEN_UPGRADE_STAGES, failed_at__isnull=False
            )
            .select_related("plugin")
            .only(
                "id",
                "to_version",
                "stage",
                "step",
                "plugin__id",
                "plugin__identifier",
                "plugin__market_source_id",
            )
            .order_by("pk")
        )
        to_email = []
        for upgrade in failed:
            try:
                attempt = self._follow_up(upgrade)
            except Exception:
                logger.exception(
                    "The follow-up of the failed automatic upgrade {} of {} stopped on an "
                    "unexpected error (reference {})",
                    upgrade.pk,
                    upgrade.plugin.identifier,
                    secrets.token_hex(6),
                )
                continue
            if attempt is not None and attempt.alerted_at is None:
                to_email.append(attempt.pk)
        self._alert.send(to_email)

    def _follow_up(self, upgrade: PluginUpgrade) -> PluginAutomaticUpdateAttempt | None:
        plugin = upgrade.plugin
        cancelled = self._cancel(plugin.identifier, upgrade.pk)
        if cancelled is None:
            return None
        attempt = PluginAutomaticUpdateAttempt.objects.filter(plugin_id=plugin.pk).first()
        if (
            not cancelled
            and attempt is not None
            and attempt.outcome == AutomaticUpdateOutcome.FAILED
            and attempt.concerns(upgrade.to_version)
        ):
            # Reported on an earlier tick: an upgrade that still cannot be cancelled.
            return attempt
        log_market_automatic_update(
            source_id=plugin.market_source_id,
            plugin=plugin.identifier,
            version=upgrade.to_version,
            outcome=(
                AutomaticUpdateLogOutcome.CANCELLED
                if cancelled
                else AutomaticUpdateLogOutcome.FAILED
            ),
            code=f"upgrade_failed_{upgrade.stage}",
        )
        attempt, _ = PluginAutomaticUpdateAttempt.objects.update_or_create(
            plugin_id=plugin.pk,
            defaults={
                "version": upgrade.to_version,
                "outcome": AutomaticUpdateOutcome.FAILED,
                "reasons": [],
                "message": _message(upgrade, cancelled),
                "attempted_at": self._clock(),
                "alerted_at": None,
            },
        )
        return attempt

    def _cancel(self, identifier: str, upgrade_id: int) -> bool | None:
        """Whether the upgrade was cancelled; None when it is no longer the plugin's open,
        failed, automatic upgrade (a person acted, it finished, or the plugin is gone)."""
        try:
            with transaction.atomic():
                plugin = lock_existing_plugin(identifier)
                upgrade = open_upgrade_of(plugin, lock=True)
                if (
                    upgrade is None
                    or upgrade.pk != upgrade_id
                    or not upgrade.automatic
                    or not upgrade.failed
                ):
                    return None
                try:
                    # In this transaction, under the same locks, so nothing slips in between.
                    self._upgrades.cancel(identifier, None)
                except UpgradeNotCancellableError:
                    return False
        except PluginNotFoundError:
            return None
        return True


def _message(upgrade: PluginUpgrade, cancelled: bool) -> str:
    step = f" ({upgrade.step})" if upgrade.step else ""
    failed = f"The upgrade to {upgrade.to_version} failed while {upgrade.stage}{step}"
    if cancelled:
        return f"{failed}; EpicStaff cancelled it, and the previous version runs again."
    return (
        f"{failed}. EpicStaff could not cancel it by itself; open the plugin's page to restore, "
        "retry or cancel it."
    )
