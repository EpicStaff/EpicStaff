"""A market's revocations of the versions installed plugins run, copied onto those plugins.

Only the source a plugin is bound to counts (the binding rule of `PackageProvenance`): another
market revoking the same identifier, or a market revoking a plugin installed from an upload,
never warns about it. EpicStaff only warns: a revoked plugin keeps running, with its grants and
keys, until a Superadmin updates, suspends or uninstalls it.
"""

from collections.abc import Iterable
from datetime import datetime

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from plugins.audit import log_market_revocation_found, log_market_revocation_withdrawn
from plugins.models import MarketSource, Plugin, PluginRevocationNotice


class MarketRevocationNotices:
    """Keep each plugin's revocation notices in step with its bound source's last accepted
    revocations.json.

    Args:
        clock: When a notice is found or withdrawn.
    """

    def __init__(self, clock=timezone.now):
        self._clock = clock

    def reconcile(self, source_id: int) -> list[int]:
        """Bring the notices of the plugins bound to the source in line with its revocations;
        run after each sync the source accepted. Returns the ids of the notices whose
        Superadmins still need an email (`MarketRevocationAlert`).

        For each plugin bound to the source with an approved version: a revoked running version
        gets a notice, or has its notice renewed (a new `revoked_at` clears `notified_at`, so it
        is emailed again; the reason, replacement and the source's name and URL are copied
        again); a running version the market no longer revokes has its notice marked withdrawn;
        a notice of a version the plugin no longer runs is deleted. One transaction holding the
        source's row, so two syncs of the source never reconcile at once and a removal waits.
        """
        now = self._clock()
        with transaction.atomic():
            source = (
                MarketSource.objects.select_for_update()
                .only("id", "name", "base_url", "revocations")
                .filter(pk=source_id)
                .first()
            )
            if source is None:
                return []
            plugins = list(
                Plugin.objects.filter(market_source_id=source.pk, current_package__isnull=False)
                .select_related("current_package")
                .only("id", "identifier", "current_package__version")
            )
            notices = _notices_by_plugin(plugin.pk for plugin in plugins)
            to_email = []
            for plugin in plugins:
                notice = self._reconcile_plugin(source, plugin, notices.get(plugin.pk, []), now)
                if notice is not None and notice.notified_at is None:
                    to_email.append(notice.pk)
        return to_email

    def _reconcile_plugin(
        self,
        source: MarketSource,
        plugin: Plugin,
        notices: list[PluginRevocationNotice],
        now: datetime,
    ) -> PluginRevocationNotice | None:
        """The plugin's notice of the version it runs, if that version is revoked now."""
        running = plugin.current_package.version
        current = next((notice for notice in notices if notice.version == running), None)
        stale = [notice.pk for notice in notices if notice is not current]
        if stale:
            PluginRevocationNotice.objects.filter(pk__in=stale).delete()
        revocation = source.revocation_of(plugin.identifier, running)
        if revocation is None:
            if current is not None and current.withdrawn_at is None:
                current.withdrawn_at = now
                current.save(update_fields=["withdrawn_at"])
                log_market_revocation_withdrawn(
                    source_id=source.pk, plugin=plugin.identifier, version=running
                )
            return None
        copied = {
            "source_id": source.pk,
            "source_name": source.name,
            "source_url": source.base_url,
            "reason": revocation["reason"],
            "revoked_at": parse_datetime(revocation["revoked_at"]),
            "replacement_version": revocation["replacement_version"],
        }
        if current is None:
            current = PluginRevocationNotice.objects.create(
                plugin=plugin, version=running, found_at=now, **copied
            )
            log_market_revocation_found(
                source_id=source.pk, plugin=plugin.identifier, version=running, notice_id=current.pk
            )
            return current
        renewed = current.withdrawn_at is not None or current.revoked_at != copied["revoked_at"]
        changed = [name for name, value in copied.items() if getattr(current, name) != value]
        for name in changed:
            setattr(current, name, copied[name])
        if current.withdrawn_at is not None:
            current.withdrawn_at = None
            changed.append("withdrawn_at")
        if "revoked_at" in changed and current.notified_at is not None:
            current.notified_at = None
            changed.append("notified_at")
        if changed:
            current.save(update_fields=changed)
        if renewed:
            log_market_revocation_found(
                source_id=source.pk, plugin=plugin.identifier, version=running, notice_id=current.pk
            )
        return current


def revocation_notices_for(plugins: Iterable[Plugin]) -> dict[int, PluginRevocationNotice | None]:
    """The revocation notice that applies to each plugin now, by plugin id; one query for any
    number of plugins, none for no plugin.

    Each plugin comes with its current package. A notice applies while it is not withdrawn and
    the plugin runs its version (`PluginRevocationNotice.applies_to`), matched here rather than
    in the query so build metadata compares as the market compares it.
    """
    plugins = list(plugins)
    found: dict[int, PluginRevocationNotice | None] = {plugin.pk: None for plugin in plugins}
    if not plugins:
        return found
    notices = _notices_by_plugin(
        (plugin.pk for plugin in plugins if plugin.current_package_id is not None),
        only_active=True,
    )
    for plugin in plugins:
        found[plugin.pk] = next(
            (notice for notice in notices.get(plugin.pk, []) if notice.applies_to(plugin)), None
        )
    return found


def _notices_by_plugin(
    plugin_ids: Iterable[int], *, only_active: bool = False
) -> dict[int, list[PluginRevocationNotice]]:
    plugin_ids = list(plugin_ids)
    if not plugin_ids:
        return {}
    notices = PluginRevocationNotice.objects.filter(plugin_id__in=plugin_ids).order_by("pk")
    if only_active:
        notices = notices.filter(withdrawn_at__isnull=True)
    grouped: dict[int, list[PluginRevocationNotice]] = {}
    for notice in notices:
        grouped.setdefault(notice.plugin_id, []).append(notice)
    return grouped
