"""Actor log lines for plugin decisions, in the form the rbac governance services write theirs.

Every line names the acting user by e-mail and id. `utils.logger` keeps only the first 200
characters of a message, so a package's SHA-256 (64 hex digits) goes on a second line of its
own, tied to the first by the package id; a market source's key fingerprints and its URL go on
lines of their own the same way. Nothing secret and no file content is ever logged.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from epicstaff_plugin.signing import PublicKey
from utils.logger import logger

from plugins.models import PluginGrant, PluginPackage


def actor_label(actor) -> str:
    return f"{getattr(actor, 'email', 'system')} (id {getattr(actor, 'pk', None)})"


@dataclass(frozen=True)
class PackageFacts:
    """What the log says about a package, taken while its row still exists."""

    package_id: int
    identifier: str
    version: str
    sha256: str

    @classmethod
    def of(cls, package: PluginPackage) -> "PackageFacts":
        return cls(
            package_id=package.pk,
            identifier=package.plugin.identifier,
            version=package.version,
            sha256=package.sha256,
        )


def log_package_action(action: str, actor, package: PackageFacts, **details: object) -> None:
    """Log one decision on a package: who, which package, the `details`, then its SHA-256."""
    logger.info(
        "PluginInstallationService.{action} actor={actor} package={package_id} plugin={identifier} "
        "version={version}{details}",
        action=action,
        actor=actor_label(actor),
        package_id=package.package_id,
        identifier=package.identifier,
        version=package.version,
        details="".join(f" {name}={value}" for name, value in details.items()),
    )
    logger.info(
        "PluginInstallationService.{action} package={package_id} sha256={sha256}",
        action=action,
        package_id=package.package_id,
        sha256=package.sha256,
    )


class GrantChannel(StrEnum):
    """Where a grant was made: the SuperAdmin's plugin admin, or the Store by someone acting in
    the organization."""

    ADMIN = "admin"
    ORGANIZATION = "organization"


def log_grant(actor, grant: PluginGrant, via: GrantChannel = GrantChannel.ADMIN) -> None:
    logger.info(
        "PluginGrantService.grant actor={actor} plugin={identifier} grant={grant_id} "
        "org={org_id} org_name={org_name!r} via={via}",
        actor=actor_label(actor),
        identifier=grant.plugin.identifier,
        grant_id=grant.pk,
        org_id=grant.org_id,
        org_name=grant.org.name,
        via=via.value,
    )


def log_plugin_requested(
    *,
    requester_id: int,
    org_id: int,
    identifier: str,
    source_id: int | None,
    recipients: int,
    delivered: int,
    notified: bool,
) -> None:
    """Log a member's request to add a plugin: ids and counts, never an address."""
    logger.info(
        "plugins.request.recorded requester={requester_id} org={org_id} plugin={identifier} "
        "source={source_id} recipients={recipients} delivered={delivered} notified={notified}",
        requester_id=requester_id,
        org_id=org_id,
        identifier=identifier,
        source_id=source_id,
        recipients=recipients,
        delivered=delivered,
        notified=notified,
    )


def log_plugin_request_refused(
    *, requester_id: int, org_id: int, identifier: str, code: str
) -> None:
    """Log a refused request to add a plugin, by its error code; never an address."""
    logger.info(
        "plugins.request.refused requester={requester_id} org={org_id} plugin={identifier} "
        "code={code}",
        requester_id=requester_id,
        org_id=org_id,
        identifier=identifier,
        code=code,
    )


def log_grant_suspended(actor, grant: PluginGrant, previous_state: str) -> None:
    logger.info(
        "plugins.grant.suspended actor={actor} plugin={identifier} grant={grant_id} org={org_id} "
        "previous_state={previous_state} purge_after={purge_after} cause={cause}",
        actor=actor_label(actor),
        identifier=grant.plugin.identifier,
        grant_id=grant.pk,
        org_id=grant.org_id,
        previous_state=previous_state,
        purge_after=grant.purge_after.isoformat(),
        cause=grant.suspension_cause,
    )


def log_grant_resumed(actor, grant: PluginGrant) -> None:
    logger.info(
        "plugins.grant.resumed actor={actor} plugin={identifier} grant={grant_id} org={org_id} "
        "state={state}",
        actor=actor_label(actor),
        identifier=grant.plugin.identifier,
        grant_id=grant.pk,
        org_id=grant.org_id,
        state=grant.state,
    )


def log_suspended_sessions_stopped(
    *, identifier: str, grant_id: int, org_id: int, count: int, failed: int
) -> None:
    """Log how many running sessions a suspension stopped, and how many stops failed."""
    logger.info(
        "plugins.grant.sessions_stopped plugin={identifier} grant={grant_id} org={org_id} "
        "count={count} failed={failed}",
        identifier=identifier,
        grant_id=grant_id,
        org_id=org_id,
        count=count,
        failed=failed,
    )


def log_refused_sessions_stopped(*, org_id: int, count: int, failed: int) -> None:
    """Log the sessions the periodic enforcement stopped: ones that started while a
    suspension committed."""
    logger.info(
        "plugins.retention.sessions_stopped org={org_id} count={count} failed={failed}",
        org_id=org_id,
        count=count,
        failed=failed,
    )


def log_role_plugin_actions(
    actor, *, role_id: int, org_id: int, identifier: str, before: list[str], after: list[str]
) -> None:
    """Log one change of a custom role's actions on a plugin."""
    logger.info(
        "PluginRolePermissionService.replace actor={actor} role={role_id} org={org_id} "
        "plugin={identifier} actions={after} was={before}",
        actor=actor_label(actor),
        role_id=role_id,
        org_id=org_id,
        identifier=identifier,
        after=",".join(after) or "none",
        before=",".join(before) or "none",
    )


def log_setting_changes(actor, identifier: str, keys: list[str]) -> None:
    """Log which settings of a plugin changed; values, secret or not, are never logged."""
    logger.info(
        "PluginSettingsService.update actor={actor} plugin={identifier} keys={keys}",
        actor=actor_label(actor),
        identifier=identifier,
        keys=",".join(keys),
    )


def log_limit_overrides(actor, identifier: str, overrides: dict) -> None:
    logger.info(
        "PluginLimitsService.update actor={actor} plugin={identifier} overrides={overrides}",
        actor=actor_label(actor),
        identifier=identifier,
        overrides=",".join(f"{name}={value}" for name, value in sorted(overrides.items()))
        or "none",
    )


def log_restart(actor, identifier: str, restart_generation: int) -> None:
    logger.info(
        "PluginRuntimeService.restart actor={actor} plugin={identifier} "
        "restart_generation={restart_generation}",
        actor=actor_label(actor),
        identifier=identifier,
        restart_generation=restart_generation,
    )


def log_database_record_created(*, identifier: str, database: str, server: str) -> None:
    """Log that a plugin got the record of its own database; its app password never is."""
    logger.info(
        "plugins.database.record_created plugin={identifier} database={database} server={server}",
        identifier=identifier,
        database=database,
        server=server,
    )


def log_signing_key_rotation(new_kid: str, retired_kids: list[str]) -> None:
    logger.info(
        "PluginSigningKeyService.rotate kid={kid} retired={retired}",
        kid=new_kid,
        retired=",".join(retired_kids) or "none",
    )


# The login lines name people by id only and never carry a code, verifier, token, cookie or
# `state`: the code and the token are credentials, and `state` binds the browser's login.
def log_login_token_issued(*, user_id: int, org_id: int, identifier: str, jti: str) -> None:
    logger.info(
        "plugins.login.token_issued user_id={user_id} org_id={org_id} plugin={identifier} "
        "jti={jti}",
        user_id=user_id,
        org_id=org_id,
        identifier=identifier,
        jti=jti,
    )


def log_login_access_denied(*, user_id: int, identifier: str, reason: str) -> None:
    """Log a refused plugin login; `reason` is `not_eligible`, `org_not_eligible` or
    `no_eligible_org`."""
    logger.info(
        "plugins.login.access_denied user_id={user_id} plugin={identifier} reason={reason}",
        user_id=user_id,
        identifier=identifier,
        reason=reason,
    )


def log_origin_refused(*, origin: str, method: str, path: str) -> None:
    """Log a request from a plugin page that EpicStaff refused; values are quoted, as the
    browser's page controls the path and a non-browser client the origin and method too."""
    logger.info(
        "plugins.origin_refused origin={origin!r} method={method!r} path={path!r}",
        origin=origin,
        method=method,
        path=path,
    )


# The service-account and hook lines never carry a key, a key hash, a hook assertion, a hook
# body or a person's permissions.
def log_service_account_keys_minted(identifier: str, org_ids: list[int]) -> None:
    logger.info(
        "plugins.service_account.keys_minted plugin={identifier} org_ids={org_ids} count={count}",
        identifier=identifier,
        org_ids=",".join(str(org_id) for org_id in org_ids),
        count=len(org_ids),
    )


def log_service_account_refused(*, identifier: str | None, reason: str) -> None:
    """Log a refused service-account key; `identifier` is None when the key named no plugin.

    `reason` is `outside_plugin_listeners`, `unknown_key`, `revoked`, `superseded`,
    `development_mode_off`, `wrong_listener`, `grant_state`, `org_inactive` or `no_backend`.
    """
    logger.info(
        "plugins.service_account.refused plugin={identifier} reason={reason}",
        identifier=identifier or "-",
        reason=reason,
    )


def log_on_behalf_of_refused(*, identifier: str, org_id: int, user_id: int) -> None:
    logger.info(
        "plugins.on_behalf_of.refused plugin={identifier} org={org_id} user_id={user_id}",
        identifier=identifier,
        org_id=org_id,
        user_id=user_id,
    )


def log_hook_claimed(*, identifier: str, job_id: int, kind: str, org_id: int, attempt: int) -> None:
    logger.info(
        "plugins.hook.claimed plugin={identifier} job={job_id} kind={kind} org={org_id} "
        "attempt={attempt}",
        identifier=identifier,
        job_id=job_id,
        kind=kind,
        org_id=org_id,
        attempt=attempt,
    )


def log_hook_finished(
    *,
    identifier: str,
    job_id: int,
    kind: str,
    org_id: int,
    attempt: int,
    outcome: str,
    duration_ms: int | None,
) -> None:
    """Log a hook's outcome; `duration_ms` is None when the node never reported one."""
    logger.info(
        "plugins.hook.finished plugin={identifier} job={job_id} kind={kind} org={org_id} "
        "attempt={attempt} outcome={outcome} duration_ms={duration_ms}",
        identifier=identifier,
        job_id=job_id,
        kind=kind,
        org_id=org_id,
        attempt=attempt,
        outcome=outcome,
        duration_ms="-" if duration_ms is None else duration_ms,
    )


def log_hook_gave_up(*, identifier: str, job_id: int, org_id: int, attempts: int) -> None:
    """Log an organization removed hook that failed on every attempt of its retry window."""
    logger.warning(
        "plugins.hook.gave_up plugin={identifier} job={job_id} org={org_id} attempts={attempts}",
        identifier=identifier,
        job_id=job_id,
        org_id=org_id,
        attempts=attempts,
    )


def log_org_removed_hook_action(
    action: str, actor, *, identifier: str, job_id: int, org_id: int
) -> None:
    """Log a retry or skip of an organization removed hook; `actor` None is the platform."""
    logger.info(
        "plugins.hook.{action} actor={actor} plugin={identifier} job={job_id} org={org_id}",
        action=action,
        actor=_actor_or_platform(actor),
        identifier=identifier,
        job_id=job_id,
        org_id=org_id,
    )


def log_grant_purge_started(
    actor, *, identifier: str, grant_id: int, org_id: int, reason: str, previous_state: str
) -> None:
    """Log that deleting a grant's data began; `actor` None is the platform."""
    logger.info(
        "plugins.grant.purge_started actor={actor} plugin={identifier} grant={grant_id} "
        "org={org_id} reason={reason} previous_state={previous_state}",
        actor=_actor_or_platform(actor),
        identifier=identifier,
        grant_id=grant_id,
        org_id=org_id,
        reason=reason,
        previous_state=previous_state,
    )


def log_grant_purged(*, identifier: str, grant_id: int, org_id: int) -> None:
    logger.info(
        "plugins.grant.purged plugin={identifier} grant={grant_id} org={org_id}",
        identifier=identifier,
        grant_id=grant_id,
        org_id=org_id,
    )


def log_plugin_uninstalled(actor, *, identifier: str, purge_after, grants: int) -> None:
    logger.info(
        "plugins.plugin.uninstalled actor={actor} plugin={identifier} purge_after={purge_after} "
        "grants={grants}",
        actor=actor_label(actor),
        identifier=identifier,
        purge_after=purge_after.isoformat(),
        grants=grants,
    )


def log_plugin_reinstalled(actor, *, identifier: str, grants_resumed: int) -> None:
    logger.info(
        "plugins.plugin.reinstalled actor={actor} plugin={identifier} grants_resumed={grants_resumed}",
        actor=actor_label(actor),
        identifier=identifier,
        grants_resumed=grants_resumed,
    )


def log_plugin_purge_started(actor, *, identifier: str, reason: str) -> None:
    """Log that deleting a plugin began; `actor` None is the platform."""
    logger.info(
        "plugins.plugin.purge_started actor={actor} plugin={identifier} reason={reason}",
        actor=_actor_or_platform(actor),
        identifier=identifier,
        reason=reason,
    )


def log_plugin_removal_requested(*, identifier: str, placement_id: int, node: str) -> None:
    logger.info(
        "plugins.plugin.removal_requested plugin={identifier} placement={placement_id} node={node}",
        identifier=identifier,
        placement_id=placement_id,
        node=node,
    )


def log_plugin_removal_failed(*, identifier: str, placement_id: int, error: str | None) -> None:
    logger.warning(
        "plugins.plugin.removal_failed plugin={identifier} placement={placement_id} error={error}",
        identifier=identifier,
        placement_id=placement_id,
        error=error,
    )


def log_plugin_purged(*, identifier: str, had_database: bool) -> None:
    logger.info(
        "plugins.plugin.purged plugin={identifier} had_database={had_database}",
        identifier=identifier,
        had_database=had_database,
    )


def log_organization_deleted(*, org_id: int, grants: int, data_removals: int) -> None:
    logger.info(
        "plugins.organization_deleted org={org_id} grants={grants} data_removals={data_removals}",
        org_id=org_id,
        grants=grants,
        data_removals=data_removals,
    )


def log_retention_tick(counts: dict[str, int]) -> None:
    """Log what one scheduled maintenance run did, naming only the counts above zero."""
    done = {name: count for name, count in counts.items() if count}
    if done:
        logger.info(
            "plugins.retention.tick {counts}",
            counts=" ".join(f"{name}={count}" for name, count in done.items()),
        )


def log_housekeeping(counts: dict[str, int]) -> None:
    """Log what one hourly housekeeping run did, naming only the counts above zero."""
    done = {name: count for name, count in counts.items() if count}
    if done:
        logger.info(
            "plugins.housekeeping.run {counts}",
            counts=" ".join(f"{name}={count}" for name, count in done.items()),
        )


def log_upgrade_started(
    actor,
    *,
    identifier: str,
    from_version: str,
    to_version: str,
    replaced: str | None,
    automatic: bool,
) -> None:
    """Log an upgrade's start; `automatic` when the market sync started it by itself."""
    logger.info(
        "plugins.upgrade.started actor={actor} plugin={identifier} from={from_version} "
        "to={to_version} replaced={replaced} automatic={automatic}",
        actor=actor_label(actor),
        identifier=identifier,
        from_version=from_version,
        to_version=to_version,
        replaced=replaced or "none",
        automatic=str(automatic).lower(),
    )


def log_maintenance_started(*, identifier: str, to_version: str, grants: int) -> None:
    logger.info(
        "plugins.upgrade.maintenance_started plugin={identifier} to={to_version} grants={grants}",
        identifier=identifier,
        to_version=to_version,
        grants=grants,
    )


def log_migrations_started(*, identifier: str, to_version: str, backup: str | None) -> None:
    logger.info(
        "plugins.upgrade.migrations_started plugin={identifier} to={to_version} backup={backup}",
        identifier=identifier,
        to_version=to_version,
        backup=backup or "none",
    )


def log_upgrade_failed(*, identifier: str, to_version: str, stage: str, step: str | None) -> None:
    """Log that an upgrade failed; never with the error, which the plugin's code may write."""
    logger.warning(
        "plugins.upgrade.failed plugin={identifier} to={to_version} stage={stage} step={step}",
        identifier=identifier,
        to_version=to_version,
        stage=stage,
        step=step or "none",
    )


def log_upgrade_action(action: str, actor, *, identifier: str, to_version: str, stage: str) -> None:
    """Log a SuperAdmin's `retried` or `cancelled` on an upgrade."""
    logger.info(
        "plugins.upgrade.{action} actor={actor} plugin={identifier} to={to_version} stage={stage}",
        action=action,
        actor=actor_label(actor),
        identifier=identifier,
        to_version=to_version,
        stage=stage,
    )


def log_upgrade_done(
    *, identifier: str, from_version: str, to_version: str, maintenance_seconds: int
) -> None:
    logger.info(
        "plugins.upgrade.done plugin={identifier} from={from_version} to={to_version} "
        "maintenance_seconds={maintenance_seconds}",
        identifier=identifier,
        from_version=from_version,
        to_version=to_version,
        maintenance_seconds=maintenance_seconds,
    )


def log_upgrade_abandoned(*, identifier: str, to_version: str, migrations_started: bool) -> None:
    logger.info(
        "plugins.upgrade.abandoned plugin={identifier} to={to_version} "
        "migrations_started={migrations_started}",
        identifier=identifier,
        to_version=to_version,
        migrations_started=migrations_started,
    )


def log_backup_recorded(identifier: str, backup) -> None:
    logger.info(
        "plugins.backup.recorded plugin={identifier} file={file_name} reason={reason} "
        "size_bytes={size_bytes}",
        identifier=identifier,
        file_name=backup.file_name,
        reason=backup.reason,
        size_bytes=backup.size_bytes,
    )


def log_backup_mismatch(identifier: str, file_name: str) -> None:
    logger.warning(
        "plugins.backup.mismatch plugin={identifier} file={file_name}",
        identifier=identifier,
        file_name=file_name,
    )


def log_restore_requested(actor, *, identifier: str, backup: str) -> None:
    logger.info(
        "plugins.restore.requested actor={actor} plugin={identifier} backup={backup}",
        actor=actor_label(actor),
        identifier=identifier,
        backup=backup,
    )


def log_restore_finished(*, identifier: str, restore_id: int, outcome: str, step: str) -> None:
    logger.info(
        "plugins.restore.finished plugin={identifier} restore={restore_id} outcome={outcome} "
        "step={step}",
        identifier=identifier,
        restore_id=restore_id,
        outcome=outcome,
        step=step,
    )


def log_spa_repaired(identifier: str, what: str) -> None:
    logger.warning(
        "plugins.spa.repaired plugin={identifier} what={what}", identifier=identifier, what=what
    )


def _actor_or_platform(actor) -> str:
    return actor_label(actor) if actor is not None else "platform"


# The development lines never carry a key, a key hash, the runtime file or a setting value.
def log_development_target_set(
    actor, *, identifier: str, backend_port: int | None, spa_port: int | None
) -> None:
    logger.info(
        "plugins.development.target_set actor={actor} plugin={identifier} "
        "backend_port={backend_port} spa_port={spa_port}",
        actor=actor_label(actor),
        identifier=identifier,
        backend_port=backend_port if backend_port is not None else "-",
        spa_port=spa_port if spa_port is not None else "-",
    )


def log_development_target_cleared(actor, *, identifier: str, revoked_keys: int) -> None:
    logger.info(
        "plugins.development.target_cleared actor={actor} plugin={identifier} "
        "revoked_keys={revoked_keys}",
        actor=actor_label(actor),
        identifier=identifier,
        revoked_keys=revoked_keys,
    )


def log_development_runtime_file_issued(actor, *, identifier: str, organizations: int) -> None:
    logger.info(
        "plugins.development.runtime_file_issued actor={actor} plugin={identifier} "
        "organizations={organizations}",
        actor=actor_label(actor),
        identifier=identifier,
        organizations=organizations,
    )


def log_plugin_host_unverified(*, host: str, reason: str) -> None:
    """Log a plugin host that did not prove it reaches this deployment; `reason` is
    `unreachable`, `too_slow`, `status_<code>`, `not_a_proof` or `wrong_proof`."""
    logger.warning("plugins.host_unverified host={host} reason={reason}", host=host, reason=reason)


def log_development_host_unresolved(host: str) -> None:
    logger.warning("plugins.development.host_unresolved host={host}", host=host)


# Market sources: three lines per decision, so neither the fingerprint (51 characters) nor the
# URL pushes the actor out of the logger's 200 characters. The URL lines are audit records,
# which the logger never cuts: a market URL is at most 2048 characters (MarketUrl), and a sync
# failure's message at most MAX_SYNC_ERROR_MESSAGE_LENGTH. A preview saves no source, so its
# lines are tied by the key id instead.
_audit_logger = logger.bind(audit=True)


def log_market_source_previewed(
    actor,
    *,
    url: str,
    key: PublicKey,
    read_token: bool,
    internal_network: bool,
    ca_certificates: int,
) -> None:
    """Log a preview; `read_token` says whether one was sent with it, never what it was, and
    `ca_certificates` how many CA certificates were trusted for it."""
    logger.info(
        "plugins.market.source_previewed actor={actor} key_id={key_id} read_token={read_token} "
        "internal_network={internal_network} ca_certificates={ca_certificates}",
        actor=actor_label(actor),
        key_id=key.display_id,
        read_token=str(read_token).lower(),
        internal_network=str(internal_network).lower(),
        ca_certificates=ca_certificates,
    )
    logger.info(
        "plugins.market.source_previewed key_id={key_id} fingerprint={fingerprint}",
        key_id=key.display_id,
        fingerprint=key.fingerprint,
    )
    _audit_logger.info(
        "plugins.market.source_previewed key_id={key_id} url={url}", key_id=key.display_id, url=url
    )


def log_market_source_added(
    actor, *, source_id: int, name: str, url: str, key: PublicKey, read_token: bool
) -> None:
    """Log a source's addition; `read_token` says whether one was stored with it, never what it
    was."""
    logger.info(
        "plugins.market.source_added actor={actor} source={source_id} name={name!r} "
        "read_token={read_token}",
        actor=actor_label(actor),
        source_id=source_id,
        name=name,
        read_token=str(read_token).lower(),
    )
    _log_market_source_keys("source_added", source_id, [key])
    _log_market_source_url("source_added", source_id, url)


def log_market_source_removed(
    actor, *, source_id: int, name: str, url: str, keys: Iterable[PublicKey], bound_plugins: int
) -> None:
    """Log a source's removal; `bound_plugins` counts the plugins installed from it, which keep
    running and keep its URL."""
    logger.info(
        "plugins.market.source_removed actor={actor} source={source_id} name={name!r} "
        "bound_plugins={bound_plugins}",
        actor=actor_label(actor),
        source_id=source_id,
        name=name,
        bound_plugins=bound_plugins,
    )
    _log_market_source_keys("source_removed", source_id, keys)
    _log_market_source_url("source_removed", source_id, url)


def log_market_sync(
    actor,
    *,
    source_id: int,
    trigger: str,
    failure_code: str | None = None,
    failure_message: str | None = None,
    index_sequence: int | None = None,
    listings: int | None = None,
    skipped_entry_count: int | None = None,
    previous_name: str | None = None,
    name: str | None = None,
) -> None:
    """Log one sync of a market source: its outcome, as a warning when it was refused, and a
    change of the market's name that the verified files brought.

    `trigger` is `scheduled` or `requested` (Sync now, or the source's addition); a sync the
    background job runs logs the actor as `system`. `skipped_entry_count` counts the index
    entries a successful sync left out as unreadable.
    """
    if failure_code is None:
        logger.info(
            "plugins.market.synced actor={actor} source={source_id} trigger={trigger} "
            "index_sequence={sequence} listings={listings} "
            "skipped_entry_count={skipped_entry_count}",
            actor=actor_label(actor),
            source_id=source_id,
            trigger=trigger,
            sequence=index_sequence,
            listings=listings,
            skipped_entry_count=skipped_entry_count,
        )
        if previous_name != name:
            _audit_logger.info(
                "plugins.market.renamed source={source_id} from={previous_name!r} to={name!r}",
                source_id=source_id,
                previous_name=previous_name,
                name=name,
            )
        return
    logger.warning(
        "plugins.market.sync_failed actor={actor} source={source_id} trigger={trigger} code={code}",
        actor=actor_label(actor),
        source_id=source_id,
        trigger=trigger,
        code=failure_code,
    )
    _audit_logger.warning(
        "plugins.market.sync_failed source={source_id} message={message}",
        source_id=source_id,
        message=failure_message,
    )


def log_market_sync_requested(actor, *, source_id: int, queued: bool) -> None:
    """Log a sync asked for by a SuperAdmin (Sync now, or adding the source); `queued` false: a
    sync of the source was already queued or running, so nothing was added."""
    logger.info(
        "plugins.market.sync_requested actor={actor} source={source_id} queued={queued}",
        actor=actor_label(actor),
        source_id=source_id,
        queued=str(queued).lower(),
    )


def log_market_stale_alert(*, source_id: int, expires_at: str, recipients: int, sent: bool) -> None:
    """Log the stale-source email: how many Superadmins it went to, never who."""
    logger.info(
        "plugins.market.stale_alert source={source_id} expires_at={expires_at} "
        "recipients={recipients} sent={sent}",
        source_id=source_id,
        expires_at=expires_at,
        recipients=recipients,
        sent=str(sent).lower(),
    )


def log_market_install(
    actor,
    *,
    source_id: int,
    plugin: str,
    version: str,
    package_id: int,
    index_sequence: int | None,
    sha256: str,
    url: str,
    upgrade_from: str | None,
    trigger: str,
) -> None:
    """Log a package downloaded from a market source and put up for review: who, from which
    source and index, which package, the installed version it would upgrade (`none` for a
    first install), and whether a Superadmin asked for it (`manual`) or the sync updates the
    plugin by itself (`automatic`); then its SHA-256, then the URL it was downloaded from."""
    logger.info(
        "plugins.market.installed actor={actor} source={source_id} plugin={plugin} "
        "version={version} upgrade_from={upgrade_from} package={package_id} "
        "index_sequence={index_sequence} trigger={trigger}",
        actor=actor_label(actor),
        source_id=source_id,
        plugin=plugin,
        version=version,
        upgrade_from=upgrade_from or "none",
        package_id=package_id,
        index_sequence=index_sequence,
        trigger=trigger,
    )
    logger.info(
        "plugins.market.installed package={package_id} sha256={sha256}",
        package_id=package_id,
        sha256=sha256,
    )
    _audit_logger.info(
        "plugins.market.installed package={package_id} url={url}", package_id=package_id, url=url
    )


def log_market_install_refused(
    actor, *, source_id: int, plugin: str, version: str, code: str, message: str
) -> None:
    """Log a refused install from the Store as a warning: a refusal after the download can mean
    the market was tampered with. The message, which may quote the market's URLs, goes on an
    audit line of its own, which the logger never cuts."""
    logger.warning(
        "plugins.market.install_refused actor={actor} source={source_id} plugin={plugin!r} "
        "version={version!r} code={code}",
        actor=actor_label(actor),
        source_id=source_id,
        plugin=plugin,
        version=version,
        code=code,
    )
    _audit_logger.warning(
        "plugins.market.install_refused source={source_id} plugin={plugin!r} code={code} "
        "message={message}",
        source_id=source_id,
        plugin=plugin,
        code=code,
        message=message,
    )


def log_market_revocation_found(
    *, source_id: int, plugin: str, version: str, notice_id: int
) -> None:
    """Log a revocation of the version an installed plugin runs, found (or renewed) by a sync.

    Never the reason: it is the market's text, kept on the notice.
    """
    logger.warning(
        "plugins.market.revocation_found source={source_id} plugin={plugin} version={version} "
        "notice={notice_id}",
        source_id=source_id,
        plugin=plugin,
        version=version,
        notice_id=notice_id,
    )


def log_market_revocation_withdrawn(*, source_id: int, plugin: str, version: str) -> None:
    """Log a revocation the market dropped while the plugin still runs the version."""
    logger.info(
        "plugins.market.revocation_withdrawn source={source_id} plugin={plugin} version={version}",
        source_id=source_id,
        plugin=plugin,
        version=version,
    )


def log_market_revocation_alert(
    *, source_id: int, notices: int, recipients: int, sent: bool
) -> None:
    """Log the revoked-plugin email of one sync: how many notices it named and how many
    Superadmins it went to, never who."""
    logger.info(
        "plugins.market.revocation_alert source={source_id} notices={notices} "
        "recipients={recipients} sent={sent}",
        source_id=source_id,
        notices=notices,
        recipients=recipients,
        sent=str(sent).lower(),
    )


def log_market_update_policy_changed(actor, *, source_id: int, policy: str, previous: str) -> None:
    logger.info(
        "plugins.market.update_policy_changed actor={actor} source={source_id} policy={policy} "
        "was={previous}",
        actor=actor_label(actor),
        source_id=source_id,
        policy=policy,
        previous=previous,
    )


def log_market_beta_changed(actor, *, source_id: int, include: bool, previous: bool) -> None:
    """Log a Superadmin opting a source in to its beta versions, or out, with the previous
    setting, also when it does not change."""
    logger.info(
        "plugins.market.beta_changed actor={actor} source={source_id} include_beta={include} "
        "was={previous}",
        actor=actor_label(actor),
        source_id=source_id,
        include=str(include).lower(),
        previous=str(previous).lower(),
    )


def log_market_read_token_changed(actor, *, source_id: int, change: str) -> None:
    """Log a source's read token `set`, `replaced` or `removed`: never its text, its last
    characters or its ciphertext."""
    logger.info(
        "plugins.market.read_token_changed actor={actor} source={source_id} change={change}",
        actor=actor_label(actor),
        source_id=source_id,
        change=change,
    )


def log_market_internal_network_changed(
    actor, *, source_id: int, internal_network: bool, previous: bool, url: str
) -> None:
    """Log a source marked as on the internal network, or no longer; `url` on a line of its
    own, so the log names the address the access was given to."""
    logger.info(
        "plugins.market.internal_network_changed actor={actor} source={source_id} "
        "internal_network={internal_network} was={previous}",
        actor=actor_label(actor),
        source_id=source_id,
        internal_network=str(internal_network).lower(),
        previous=str(previous).lower(),
    )
    _log_market_source_url("internal_network_changed", source_id, url)


def log_market_internal_ca_changed(
    actor, *, source_id: int, fingerprints: list[str], previous: list[str]
) -> None:
    """Log a source's CA certificates set, replaced or removed: how many, then the SHA-256
    fingerprint of each one added and each one removed on a line of its own; never the
    certificates."""
    logger.info(
        "plugins.market.internal_ca_changed actor={actor} source={source_id} "
        "certificates={count} was={previous}",
        actor=actor_label(actor),
        source_id=source_id,
        count=len(fingerprints),
        previous=len(previous),
    )
    for change, changed in (
        ("added", [fingerprint for fingerprint in fingerprints if fingerprint not in previous]),
        ("removed", [fingerprint for fingerprint in previous if fingerprint not in fingerprints]),
    ):
        for fingerprint in changed:
            logger.info(
                "plugins.market.internal_ca_changed source={source_id} {change}={fingerprint}",
                source_id=source_id,
                change=change,
                fingerprint=fingerprint,
            )


def log_market_key_proposed(*, source_id: int, key: PublicKey, endorsed_by: PublicKey) -> None:
    """Log a key a verified market.json lists that the source has not pinned, first seen now;
    `endorsed_by` is the pinned key that signed that market.json."""
    logger.warning(
        "plugins.market.key_proposed source={source_id} key_id={key_id} fingerprint={fingerprint} "
        "endorsed_by={endorsed_by}",
        source_id=source_id,
        key_id=key.display_id,
        fingerprint=key.fingerprint,
        endorsed_by=endorsed_by.display_id,
    )


def log_market_key_proposal_withdrawn(*, source_id: int, key: PublicKey) -> None:
    """Log a proposed key the market's market.json no longer lists; it was never trusted."""
    logger.info(
        "plugins.market.key_proposal_withdrawn source={source_id} key_id={key_id} "
        "fingerprint={fingerprint}",
        source_id=source_id,
        key_id=key.display_id,
        fingerprint=key.fingerprint,
    )


def log_market_key_confirmed(actor, *, source_id: int, key: PublicKey) -> None:
    """Log a Superadmin pinning a key the market proposed."""
    logger.info(
        "plugins.market.key_confirmed actor={actor} source={source_id} key_id={key_id}",
        actor=actor_label(actor),
        source_id=source_id,
        key_id=key.display_id,
    )
    _log_market_source_keys("key_confirmed", source_id, [key])


def log_market_key_retired(*, source_id: int, key: PublicKey) -> None:
    """Log a pinned key deleted because a newer pinned key's market.json no longer lists it."""
    logger.info(
        "plugins.market.key_retired source={source_id} key_id={key_id} fingerprint={fingerprint}",
        source_id=source_id,
        key_id=key.display_id,
        fingerprint=key.fingerprint,
    )


def log_market_key_proposal_alert(
    *, source_id: int, keys: int, recipients: int, sent: bool
) -> None:
    """Log the new-key email of one sync: how many keys it named and how many Superadmins it
    went to, never who."""
    logger.info(
        "plugins.market.key_proposal_alert source={source_id} keys={keys} "
        "recipients={recipients} sent={sent}",
        source_id=source_id,
        keys=keys,
        recipients=recipients,
        sent=str(sent).lower(),
    )


class AutomaticUpdateLogOutcome(StrEnum):
    """What the system did about a release by itself, as `log_market_automatic_update` says it.

    `held` and `failed` are also recorded (`AutomaticUpdateOutcome`); the others only logged.
    """

    STARTED = "started"
    HELD = "held"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"


def log_market_automatic_update(
    *,
    source_id: int | None,
    plugin: str,
    version: str,
    outcome: AutomaticUpdateLogOutcome,
    reasons: Iterable[str] = (),
    code: str | None = None,
) -> None:
    """Log what the system did about a release of a plugin's bound source by itself: `started`
    the upgrade, `held` it for review (`reasons`, the blocker codes), `failed` (`code`, the
    refusal's API code or `unexpected`), `cancelled` its own failed upgrade, or `skipped` it
    because a person took over. Always as the system, `automatic=true`."""
    details = f" reasons={','.join(reasons)}" if outcome == AutomaticUpdateLogOutcome.HELD else ""
    if code is not None:
        details += f" code={code}"
    warning = outcome in (AutomaticUpdateLogOutcome.FAILED, AutomaticUpdateLogOutcome.CANCELLED)
    logger.log(
        "WARNING" if warning else "INFO",
        "plugins.market.automatic_update actor={actor} source={source_id} plugin={plugin} "
        "version={version} outcome={outcome}{details} automatic=true",
        actor=actor_label(None),
        source_id=source_id if source_id is not None else "none",
        plugin=plugin,
        version=version,
        outcome=str(outcome),
        details=details,
    )


def log_market_automatic_update_alert(*, attempts: int, recipients: int, sent: bool) -> None:
    """Log one email about failed automatic updates: how many it named and how many Superadmins
    it went to, never who."""
    logger.info(
        "plugins.market.automatic_update_alert attempts={attempts} recipients={recipients} "
        "sent={sent}",
        attempts=attempts,
        recipients=recipients,
        sent=str(sent).lower(),
    )


def _log_market_source_keys(event: str, source_id: int, keys: Iterable[PublicKey]) -> None:
    for key in keys:
        logger.info(
            "plugins.market.{event} source={source_id} key_id={key_id} fingerprint={fingerprint}",
            event=event,
            source_id=source_id,
            key_id=key.display_id,
            fingerprint=key.fingerprint,
        )


def _log_market_source_url(event: str, source_id: int, url: str) -> None:
    _audit_logger.info(
        "plugins.market.{event} source={source_id} url={url}",
        event=event,
        source_id=source_id,
        url=url,
    )
