"""What the SuperAdmin reviews before approving a new version of an installed plugin.

Computed when asked, never stored: the baseline it compares with is the latest approved
package (the open upgrade's target, else the current package), and that moves. Access growth
(`GROWTH_RULES`) is what the new version may do that the baseline may not; approving it needs
an explicit acknowledgement, bound to the baseline the review named. Everything else in
`UpgradeReview` is shown without one.

The same review decides whether a market source's `automatic` policy may install the version
with nobody approving it: only when it brings nothing new to approve, judged by
`AUTOMATIC_UPDATE_BLOCKERS`; `AUTOMATIC_UPDATE_IGNORED` says why each other field does not hold
it. Every field of `UpgradeReview` and `AccessGrowth` is in exactly one of the two tables.

Adding a growth rule: a comparer in `GROWTH_RULES`, keyed by the `AccessGrowth` field it
fills, then the frontend's review section for it and its row in
`reference/compatibility-and-versioning.md`. It holds an automatic update with no step of its
own: every growth rule is a blocker.

Adding a field to `UpgradeReview`: an entry in `AUTOMATIC_UPDATE_BLOCKERS` (a new blocker code,
then the frontend's label for it and its row in the operator's update policy docs) or in
`AUTOMATIC_UPDATE_IGNORED` with the reason it never holds an automatic update; a test fails
until it is in one of them.
"""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, fields

from epicstaff_plugin.contracts.manifest import PluginManifest, PublicPath

from plugins.configuration.setting_values import NeededSetting, settings_needed
from plugins.lifecycle.open_upgrades import latest_approved_package, open_upgrade_of
from plugins.models import (
    GrantState,
    PluginDatabase,
    PluginGrant,
    PluginPackage,
    PluginUpgrade,
    ReviewState,
    Trust,
)
from plugins.packages.review import resource_label

HOOK_KINDS = ("install", "upgrade", "org_removed")
_PUBLIC_PATH_FIELDS = {"path", "match", "methods", "rate_limit_per_minute", "max_body_kb"}
LIMIT_NAMES = (
    "memory_mb",
    "db_connections",
    "statement_timeout_seconds",
    "requests_per_minute",
    "cpu_priority",
)


@dataclass(frozen=True)
class AccessGrowth:
    """What a new version may do that its baseline may not, by kind."""

    access: list[dict]
    outbound_hosts: list[dict]
    public_paths: list[dict]

    @property
    def requires_acknowledgement(self) -> bool:
        return any(getattr(self, field.name) for field in fields(self))


def _new_access(baseline: PluginManifest, new: PluginManifest) -> list[dict]:
    """The `(resource type, action)` pairs the baseline does not declare, one row per type."""
    declared = {
        (declaration.resource_type, action)
        for declaration in baseline.access
        for action in declaration.actions
    }
    rows = []
    for declaration in new.access:
        actions = [
            action
            for action in declaration.actions
            if (declaration.resource_type, action) not in declared
        ]
        if actions:
            rows.append(
                {
                    "resource_type": declaration.resource_type,
                    "resource_label": resource_label(declaration.resource_type),
                    "actions": actions,
                    "reason": declaration.reason,
                }
            )
    return rows


def _new_outbound_hosts(baseline: PluginManifest, new: PluginManifest) -> list[dict]:
    """Hosts the baseline does not list, as written: a new wildcard is new even when it covers
    a host the baseline lists."""
    listed = {outbound.host for outbound in baseline.outbound_hosts}
    return [
        {"host": outbound.host, "reason": outbound.reason}
        for outbound in new.outbound_hosts
        if outbound.host not in listed
    ]


def _covers(wider: PublicPath, narrower: PublicPath) -> bool:
    return (
        wider.path == narrower.path
        and wider.match == narrower.match
        and set(narrower.methods) <= set(wider.methods)
        and wider.rate_limit_per_minute >= narrower.rate_limit_per_minute
        and wider.max_body_kb >= narrower.max_body_kb
    )


def _wider_public_paths(baseline: PluginManifest, new: PluginManifest) -> list[dict]:
    """Public path rules no baseline rule covers: `new` for a path the baseline does not make
    public, `widened` for one it does with a narrower rule (`exact` to `prefix`, more
    methods, higher limits)."""
    baseline_paths = {rule.path for rule in baseline.public_paths}
    return [
        {
            **rule.model_dump(include=_PUBLIC_PATH_FIELDS),
            "change": "widened" if rule.path in baseline_paths else "new",
        }
        for rule in new.public_paths
        if not any(_covers(known, rule) for known in baseline.public_paths)
    ]


GROWTH_RULES: dict[str, Callable[[PluginManifest, PluginManifest], list[dict]]] = {
    "access": _new_access,
    "outbound_hosts": _new_outbound_hosts,
    "public_paths": _wider_public_paths,
}


def access_growth(baseline: PluginManifest, new: PluginManifest) -> AccessGrowth:
    """The growth of `new` over `baseline`, by every rule of `GROWTH_RULES`."""
    return AccessGrowth(**{name: rule(baseline, new) for name, rule in GROWTH_RULES.items()})


@dataclass(frozen=True)
class UpgradeReview:
    """The changes a new version brings that need no acknowledgement, and what the upgrade
    will do: whether the plugin goes offline, the backup, and who waits."""

    baseline_package_id: int
    from_version: str
    replaces_version: str | None
    trust_change: str
    build_change: str
    maintenance: bool
    backend: str
    database: str
    migrations_added: list[str]
    hooks_added: list[str]
    hooks_removed: list[str]
    has_upgrade_hook: bool
    user_permissions: dict[str, list[str]]
    settings_added: list[str]
    settings_removed: list[str]
    settings_needed: list[NeededSetting]
    limits_changed: list[str]
    navigation_changed: bool
    name_changed: bool
    description_changed: bool
    publisher_changed: bool
    icons_changed: list[str]
    texts_changed: list[str]
    backup_required: bool
    database_size_bytes: int | None
    database_name: str | None
    organizations_going_offline: int
    cancellable: bool


@dataclass(frozen=True)
class PackageUpgradeReview:
    growth: AccessGrowth
    review: UpgradeReview


def review_upgrade(package: PluginPackage) -> PackageUpgradeReview | None:
    """The upgrade review of a pending package; None for a first install or a decided package.

    `package` comes with its plugin and the plugin's current package. A handful of queries:
    the open upgrade, the database record, the stored settings and the active grants.
    """
    plugin = package.plugin
    if package.review_state != ReviewState.PENDING or plugin.current_package_id is None:
        return None
    current = plugin.current_package
    upgrade = open_upgrade_of(plugin)
    baseline = latest_approved_package(plugin, upgrade)
    new = package.parsed_manifest
    baseline_manifest = baseline.parsed_manifest
    database = PluginDatabase.objects.filter(plugin=plugin).first()
    current_manifest = current.parsed_manifest
    maintenance = current_manifest.backend is not None
    hooks_before, hooks_after = _hooks(baseline_manifest), _hooks(new)
    review = UpgradeReview(
        baseline_package_id=baseline.pk,
        from_version=current.version,
        replaces_version=upgrade.to_version if upgrade is not None and upgrade.failed else None,
        trust_change=_trust_change(baseline, package),
        build_change=_build_change(baseline, package),
        maintenance=maintenance,
        backend="added" if current_manifest.backend is None and new.backend else "unchanged",
        database=_database_change(current_manifest, new),
        migrations_added=_migrations_added(package, baseline, database),
        hooks_added=[kind for kind in HOOK_KINDS if hooks_after[kind] and not hooks_before[kind]],
        hooks_removed=[kind for kind in HOOK_KINDS if hooks_before[kind] and not hooks_after[kind]],
        has_upgrade_hook=new.backend is not None and new.hooks.upgrade,
        user_permissions=_user_permission_changes(baseline_manifest, new),
        settings_added=sorted(_keys(new) - _keys(baseline_manifest)),
        settings_removed=sorted(_keys(baseline_manifest) - _keys(new)),
        settings_needed=settings_needed(new, plugin.setting_values.all()),
        limits_changed=_limits_changed(baseline_manifest, new),
        navigation_changed=_navigation(baseline_manifest) != _navigation(new),
        name_changed=baseline_manifest.name != new.name,
        description_changed=baseline_manifest.description != new.description,
        publisher_changed=baseline_manifest.publisher != new.publisher,
        icons_changed=_icons_changed(baseline, package),
        texts_changed=_texts_changed(baseline_manifest, new),
        backup_required=_backup_required(upgrade, database),
        database_size_bytes=database.size_bytes if database is not None else None,
        database_name=database.database_name if database is not None else None,
        organizations_going_offline=(
            PluginGrant.objects.filter(plugin=plugin, state=GrantState.ACTIVE).count()
            if maintenance
            else 0
        ),
        cancellable=not (current_manifest.backend is None and new.backend is not None),
    )
    return PackageUpgradeReview(growth=access_growth(baseline_manifest, new), review=review)


def _trust_change(baseline: PluginPackage, new: PluginPackage) -> str:
    if baseline.trust == Trust.TRUSTED and new.trust == Trust.TRUSTED:
        return "signer_changed" if baseline.signer_public_key != new.signer_public_key else "none"
    if baseline.trust == Trust.TRUSTED:
        return "became_untrusted"
    if new.trust == Trust.TRUSTED:
        return "became_trusted"
    return "none"


def _build_change(baseline: PluginPackage, new: PluginPackage) -> str:
    """Whether another party built the new version than the baseline, as the market's listings
    said. `unknown_to_developer`: a developer build over a market package whose build is not
    recorded (installed before EpicStaff kept it, or from a listing that did not say), which may
    have been built by the market. `none` when both say the same, the new listing does not say,
    or the baseline came from an upload."""
    before, after = baseline.market_build_origin, new.market_build_origin
    if before is None:
        from_a_market = baseline.market_source_url is not None
        return "unknown_to_developer" if from_a_market and after == "developer" else "none"
    if after is None or before == after:
        return "none"
    return "market_to_developer" if after == "developer" else "developer_to_market"


def _database_change(current: PluginManifest, new: PluginManifest) -> str:
    if new.database is None:
        return "none"
    return "unchanged" if current.database is not None else "added"


def _migrations_added(
    package: PluginPackage, baseline: PluginPackage, database: PluginDatabase | None
) -> list[str]:
    """The new version's files the database has not applied: against the reported ledger,
    or the baseline's files while the node has reported none."""
    if database is not None and database.ready_at is not None:
        applied = {entry["name"] for entry in database.ledger}
    else:
        applied = {file["name"] for file in baseline.migration_files}
    return [file["name"] for file in package.migration_files if file["name"] not in applied]


def _hooks(manifest: PluginManifest) -> dict[str, bool]:
    declared = manifest.backend is not None
    return {kind: declared and getattr(manifest.hooks, kind) for kind in HOOK_KINDS}


def _user_permission_changes(baseline: PluginManifest, new: PluginManifest) -> dict[str, list[str]]:
    before = {permission.action: permission.defaults for permission in baseline.user_permissions}
    after = {permission.action: permission.defaults for permission in new.user_permissions}
    return {
        "added": [action for action in after if action not in before],
        "removed": [action for action in before if action not in after],
        "defaults_changed": [
            action for action in after if action in before and after[action] != before[action]
        ],
    }


def _keys(manifest: PluginManifest) -> set[str]:
    return {setting.key for setting in manifest.settings}


def _limits_changed(baseline: PluginManifest, new: PluginManifest) -> list[str]:
    before = baseline.limits.model_dump() if baseline.limits else {}
    after = new.limits.model_dump() if new.limits else {}
    return [name for name in LIMIT_NAMES if before.get(name) != after.get(name)]


def _navigation(manifest: PluginManifest) -> list[tuple[str, str, str, str | None]]:
    """The app menu as the review compares it: label, path, icon file name and permission of
    each item, in order. A redrawn icon under the same name is not a menu change; it is in
    `icons_changed`."""
    if manifest.spa is None:
        return []
    return [(item.label, item.path, item.icon, item.permission) for item in manifest.spa.navigation]


PLUGIN_ICON = "icon"


def _icon_hashes(package: PluginPackage) -> dict[str, str]:
    """The SHA-256 of each image the package shows in EpicStaff's own pages, by name: the
    plugin's icon (`icon`) and each app menu icon (its `icons/...` path), from the copies the
    upload stored with the package. One query for the menu icons."""
    hashes = {PLUGIN_ICON: hashlib.sha256(bytes(package.icon_bytes)).hexdigest()}
    for path, icon_bytes in package.navigation_icons.values_list("path", "icon_bytes"):
        hashes[path] = hashlib.sha256(bytes(icon_bytes)).hexdigest()
    return hashes


def _icons_changed(baseline: PluginPackage, new: PluginPackage) -> list[str]:
    """The images of the new version the baseline does not show with the same bytes: `icon`
    when the plugin's icon was redrawn, and each menu icon path redrawn or new. Compared by
    content, so a redrawn icon under the same file name is a change."""
    before, after = _icon_hashes(baseline), _icon_hashes(new)
    return sorted(name for name, digest in after.items() if before.get(name) != digest)


def _texts_changed(baseline: PluginManifest, new: PluginManifest) -> list[str]:
    """The texts EpicStaff shows in its own pages (the role editor, the settings form, the
    service accounts and review pages) that the new version words differently, for an entry
    both versions declare: a user permission's description, a setting's label, description or
    values, an access declaration's or an outbound host's reason. A new entry is judged as
    new access, a new permission or a new setting instead."""

    def texts(manifest: PluginManifest) -> dict[str, object]:
        found: dict[str, object] = {}
        for permission in manifest.user_permissions:
            found[f"user_permissions.{permission.action}.description"] = permission.description
        for setting in manifest.settings:
            found[f"settings.{setting.key}.label"] = setting.label
            found[f"settings.{setting.key}.description"] = setting.description
            found[f"settings.{setting.key}.values"] = setting.values
        for declaration in manifest.access:
            found[f"access.{declaration.resource_type}.reason"] = declaration.reason
        for outbound in manifest.outbound_hosts:
            found[f"outbound_hosts.{outbound.host}.reason"] = outbound.reason
        return found

    before, after = texts(baseline), texts(new)
    return sorted(key for key, text in after.items() if key in before and before[key] != text)


def _backup_required(upgrade: PluginUpgrade | None, database: PluginDatabase | None) -> bool:
    """Whether the upgrade will back the database up: it existed before the upgrade, and the
    open upgrade a new version replaces has not taken its backup yet."""
    if upgrade is not None:
        return upgrade.backup_required and upgrade.backup_id is None
    return database is not None and database.ready_at is not None


_BUILD_CHANGES_TO_THE_DEVELOPER = frozenset({"market_to_developer", "unknown_to_developer"})


@dataclass(frozen=True)
class AutomaticUpdateBlocker:
    """Something new a version brings that a Superadmin must approve, so the market sync never
    installs it by itself. `reads` names the review fields it judges."""

    reads: tuple[str, ...]
    holds: Callable[[PackageUpgradeReview], bool]


def _growth_blocker(field: str) -> AutomaticUpdateBlocker:
    return AutomaticUpdateBlocker((field,), lambda upgrade: bool(getattr(upgrade.growth, field)))


# By blocker code, the codes `automatic_update_blockers` returns and the API shows. Every growth
# rule comes first, so a new one blocks with no step of its own.
AUTOMATIC_UPDATE_BLOCKERS: dict[str, AutomaticUpdateBlocker] = {
    **{field: _growth_blocker(field) for field in GROWTH_RULES},
    # A removed action is less, not more: only added ones hold it.
    "user_permissions": AutomaticUpdateBlocker(
        ("user_permissions",), lambda upgrade: bool(upgrade.review.user_permissions["added"])
    ),
    # Defaults granted to more roles give more people the plugin's actions: more access.
    "user_permission_defaults": AutomaticUpdateBlocker(
        ("user_permissions",),
        lambda upgrade: bool(upgrade.review.user_permissions["defaults_changed"]),
    ),
    "settings": AutomaticUpdateBlocker(
        ("settings_added", "settings_needed"),
        lambda upgrade: bool(upgrade.review.settings_added or upgrade.review.settings_needed),
    ),
    "database": AutomaticUpdateBlocker(
        ("database",), lambda upgrade: upgrade.review.database == "added"
    ),
    "backend": AutomaticUpdateBlocker(
        ("backend",), lambda upgrade: upgrade.review.backend == "added"
    ),
    # A new signer, or a change of trust, is a key rotation a person confirms.
    "signer": AutomaticUpdateBlocker(
        ("trust_change",), lambda upgrade: upgrade.review.trust_change != "none"
    ),
    # A version the developer built and uploaded, where the installed one was built by the
    # market from its source, is weaker evidence of what it contains: a person confirms it. So
    # where the installed market package's build is not recorded, as it may have been the
    # market's. The reverse is stronger evidence and holds nothing.
    "build_origin_changed": AutomaticUpdateBlocker(
        ("build_change",),
        lambda upgrade: upgrade.review.build_change in _BUILD_CHANGES_TO_THE_DEVELOPER,
    ),
    # What EpicStaff's own pages show of the plugin, outside its frame: a release that renames
    # it, redraws its icons, changes its menu or rewords what people read about it could pass
    # itself off as EpicStaff (a "Change password" menu entry under EpicStaff's name and icon).
    "navigation": AutomaticUpdateBlocker(
        ("navigation_changed",), lambda upgrade: upgrade.review.navigation_changed
    ),
    "name": AutomaticUpdateBlocker(("name_changed",), lambda upgrade: upgrade.review.name_changed),
    "description": AutomaticUpdateBlocker(
        ("description_changed",), lambda upgrade: upgrade.review.description_changed
    ),
    "publisher": AutomaticUpdateBlocker(
        ("publisher_changed",), lambda upgrade: upgrade.review.publisher_changed
    ),
    "icons": AutomaticUpdateBlocker(
        ("icons_changed",), lambda upgrade: bool(upgrade.review.icons_changed)
    ),
    "texts": AutomaticUpdateBlocker(
        ("texts_changed",), lambda upgrade: bool(upgrade.review.texts_changed)
    ),
    # Operational: a failure after a migration or an upgrade hook cannot be undone by
    # cancelling, so the previous version could not run again by itself.
    "migrations": AutomaticUpdateBlocker(
        ("migrations_added",), lambda upgrade: bool(upgrade.review.migrations_added)
    ),
    "upgrade_hook": AutomaticUpdateBlocker(
        ("has_upgrade_hook",), lambda upgrade: upgrade.review.has_upgrade_hook
    ),
}

# The review fields that never hold an automatic update, each with the reason.
AUTOMATIC_UPDATE_IGNORED: dict[str, str] = {
    "baseline_package_id": "Names the version compared with, not a change.",
    "from_version": "Names the version compared with, not a change.",
    "replaces_version": "An automatic update starts only when no upgrade is open.",
    "limits_changed": "Resources, capped by the platform maximums; not access to data.",
    "hooks_added": "Run within the access already approved; the upgrade hook blocks on its own.",
    "hooks_removed": "Less, not more.",
    "settings_removed": "Less, not more.",
    "maintenance": "How every upgrade of a plugin with a backend runs.",
    "backup_required": "How every upgrade of a plugin with a database runs.",
    "database_size_bytes": "Describes the backup, not a change.",
    "database_name": "Describes the backup, not a change.",
    "organizations_going_offline": "How every upgrade of a plugin with a backend runs.",
    "cancellable": "False only for a version that adds a backend, which blocks on its own.",
}


def automatic_update_blockers(upgrade: PackageUpgradeReview) -> list[str]:
    """The codes of what `upgrade` brings that a Superadmin must approve, in table order; empty
    when the market sync may install it by itself."""
    return [code for code, blocker in AUTOMATIC_UPDATE_BLOCKERS.items() if blocker.holds(upgrade)]
