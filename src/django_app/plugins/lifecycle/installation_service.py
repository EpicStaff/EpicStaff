import hashlib
import tempfile
import zipfile
from dataclasses import dataclass
from typing import BinaryIO

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from epicstaff_plugin.contracts.manifest import PluginManifest
from epicstaff_plugin.package_layout import PackageArchive, icon_media_type_of
from epicstaff_plugin.problems import MANIFEST_LOC, Problem
from utils.logger import logger

from plugins.access.declared_access import declared_access_problems
from plugins.activity.recorder import ActivityRecorder
from plugins.audit import PackageFacts, log_package_action
from plugins.configuration.limits import PlatformMaximums, manifest_limit_problems
from plugins.databases.database_records import PluginDatabaseRecords
from plugins.exceptions import (
    InvalidPluginError,
    MarketSourceRemovedError,
    PackageFileMismatchError,
    PackageNotPendingError,
    PackageTooLargeError,
    PluginPackageNotFoundError,
    UntrustedNotAcknowledgedError,
    source_not_found,
)
from plugins.gateway.host_verifier import PluginHostVerifier
from plugins.lifecycle.lifecycle_locks import lock_plugin
from plugins.lifecycle.plugin_actions import assert_plugin_in_service
from plugins.lifecycle.upgrade_service import ApprovalRequest, PluginUpgradeService
from plugins.models import (
    MarketSource,
    Plugin,
    PluginPackage,
    PluginPackageNavigationIcon,
    PluginState,
    ReviewState,
    Trust,
)
from plugins.models.plugin import MARKET_SOURCE_DETAIL_FIELDS
from plugins.nodes.placement_service import PlacementService
from plugins.packages.package_provenance import PackageProvenance
from plugins.packages.package_reader import migration_files, read_uploaded_package
from plugins.packages.package_store import (
    PackageFileMissingError,
    PluginPackageStore,
    get_package_store,
    package_storage_key,
)
from plugins.packages.signature_verifier import SignatureJudgement, judge_package_signature
from plugins.packages.spa_publisher import SpaPublisher
from plugins.packages.version_rules import (
    UpgradeCandidate,
    assert_upgrade_allowed,
    installed_version_of,
)

_HASH_CHUNK_BYTES = 1024 * 1024


def max_package_bytes() -> int:
    return settings.PLUGINS_MAX_PACKAGE_MB * 1024 * 1024


class PluginInstallationService:
    """Upload of plugin packages and the review decisions on them.

    The first approval of a plugin installs it: it publishes the SPA; a plugin without a
    backend runs at once, one with a backend is placed on the plugin node and is
    `provisioning` until the node reports its process running. A package with a database also
    gets the record of the plugin's own database, which the node creates before it first
    starts the backend. Approving a newer package of an installed plugin starts its upgrade
    instead (`PluginUpgradeService`); uploading one only puts it up for review.
    """

    def __init__(
        self,
        store: PluginPackageStore | None = None,
        publisher: SpaPublisher | None = None,
        placements: PlacementService | None = None,
        hosts: PluginHostVerifier | None = None,
    ):
        self._store = store or get_package_store()
        self._publisher = publisher or SpaPublisher()
        self._placements = placements or PlacementService()
        self._hosts = hosts or PluginHostVerifier()

    def upload(
        self,
        file: BinaryIO,
        size: int,
        uploaded_by,
        provenance: PackageProvenance | None = None,
    ) -> PluginPackage:
        """Check a package and keep it as the plugin's package pending review.

        A new identifier creates its plugin in state `uploaded`. A pending package of the same
        plugin is replaced, row and file. `provenance` says where the package comes from (an
        upload unless given): it decides the keys that may make it Trusted, the rules on its
        manifest and on the plugin it may become pending for, and is stored with the package.

        Raises:
            PackageTooLargeError: Larger than PLUGINS_MAX_PACKAGE_MB.
            InvalidPluginError: The package breaks a format or manifest rule, declares access
                this EpicStaff's catalog does not have, asks for more than the platform
                maximums, or holds nothing to install.
            InvalidSignatureError: The package's signature does not belong to it.
            PluginUninstallingError: The plugin is uninstalled or being deleted.
            PluginVersionNotNewerError: The plugin is installed and this version is not newer
                than its latest approved one.
            PluginUpgradeUnavailableError: The package cannot upgrade the installed plugin.
            PluginBoundToMarketError: An upload for a plugin installed from a market source.
            MarketPackageMismatchError, MarketPackageUntrustedError,
            PluginIdentifierTakenError: A market package's refusals (`PackageProvenance`).
            MarketError: `market_source_not_found`: a market package's source was removed
                while it was checked; nothing is stored.
        """
        provenance = provenance or PackageProvenance.uploaded()
        if size > max_package_bytes():
            raise PackageTooLargeError()
        package = read_uploaded_package(file)
        manifest = package.manifest
        provenance.check_manifest(manifest)
        if problems := declared_access_problems(manifest):
            raise InvalidPluginError(problems)
        judgement = judge_package_signature(package, provenance.trusted_keys())
        provenance.check_verdict(judgement.verdict)
        _assert_installable(manifest)
        _assert_within_platform_maximums(manifest)
        candidate = UpgradeCandidate(manifest, migration_files(package))
        # Checked before the file is stored, and again under the plugin's lock.
        existing = self.assert_may_register(manifest.id, provenance)
        if existing is not None and existing.current_package_id is not None:
            assert_upgrade_allowed(candidate, installed_version_of(existing))

        sha256 = _sha256(file)
        storage_key = package_storage_key(manifest.id, manifest.version, sha256)
        file.seek(0)
        self._store.save(storage_key, file)
        try:
            with transaction.atomic():
                pending, replaced = self._register_pending_package(
                    package,
                    candidate,
                    provenance,
                    sha256=sha256,
                    size=size,
                    storage_key=storage_key,
                    judgement=judgement,
                    uploaded_by=uploaded_by,
                )
        except BaseException:
            self._discard_stored_files([storage_key])
            raise
        for old in replaced:
            log_package_action("replace_pending", uploaded_by, old, replaced_by=pending.pk)
        log_package_action(
            "upload",
            uploaded_by,
            PackageFacts.of(pending),
            size=size,
            trust=pending.trust,
            signer=pending.signer_key_name or pending.signer_key_id or "none",
            market_source=pending.market_source_id or "none",
        )
        return pending

    @staticmethod
    def assert_may_register(identifier: str, provenance: PackageProvenance) -> Plugin | None:
        """Refuse a package of `identifier` that could not become its package pending review.

        Read without a lock, to refuse early (before a file is stored, or downloaded); the
        same checks run again under the plugin's lock. Returns the existing plugin, if any,
        with its current package.

        Raises:
            PluginUninstallingError: The plugin is uninstalled or being deleted.
            PluginBoundToMarketError, PluginIdentifierTakenError, PackageAwaitingReviewError,
                AutomaticUpdateSkippedError: `provenance`'s refusals
                (`PackageProvenance.check_may_register`).
        """
        existing = (
            Plugin.objects.select_related("current_package", "market_source")
            .defer(
                "current_package__icon_bytes",
                *(f"market_source__{field}" for field in MARKET_SOURCE_DETAIL_FIELDS),
            )
            .filter(identifier=identifier)
            .first()
        )
        if existing is None:
            provenance.check_may_register(None, None)
            return None
        assert_plugin_in_service(existing)
        pending = (
            existing.packages.filter(review_state=ReviewState.PENDING)
            .select_related("market_source")
            .only("id", "plugin_id", "market_source_id", "market_source_url", "market_source__name")
            .first()
        )
        provenance.check_may_register(existing, pending)
        return existing

    def _register_pending_package(
        self,
        package: PackageArchive,
        candidate: UpgradeCandidate,
        provenance: PackageProvenance,
        *,
        sha256,
        size,
        storage_key,
        judgement: SignatureJudgement,
        uploaded_by,
    ) -> tuple[PluginPackage, list[PackageFacts]]:
        manifest = package.manifest
        # The source row before the plugin's, in the order a removal takes them
        # (`MarketSourceService.remove` locks the source, then its delete updates the plugins'
        # and packages' rows): either order alone is safe, mixing them could deadlock.
        if not _lock_market_source(provenance):
            raise source_not_found()
        plugin, _ = Plugin.objects.select_for_update(no_key=True).get_or_create(
            identifier=manifest.id,
            defaults={"name": manifest.name, "description": manifest.description},
        )
        assert_plugin_in_service(plugin)
        replaced = list(
            plugin.packages.select_for_update().filter(review_state=ReviewState.PENDING)
        )
        provenance.check_may_register(plugin, replaced[0] if replaced else None)
        installed = plugin.current_package_id is not None
        if installed:
            assert_upgrade_allowed(candidate, installed_version_of(plugin))
        replaced_keys = [old.storage_key for old in replaced if old.storage_key != storage_key]
        # Taken before the rows go, for the log written once this upload has committed.
        replaced_facts = [PackageFacts.of(old) for old in replaced]
        for old in replaced:
            old.delete()
        if not installed:
            # An installed plugin keeps its name until its new version is running.
            plugin.name = manifest.name
            plugin.description = manifest.description
            plugin.save(update_fields=["name", "description", "updated_at"])
        pending = PluginPackage.objects.create(
            plugin=plugin,
            version=manifest.version,
            sha256=sha256,
            size=size,
            storage_key=storage_key,
            manifest=manifest.model_dump(mode="json"),
            trust=judgement.verdict.trust,
            signature_status=judgement.verdict.signature,
            signer_key_id=judgement.verdict.key_id,
            signer_key_name=judgement.verdict.key_name,
            signer_public_key=judgement.signer_public_key,
            **provenance.package_fields(),
            icon_bytes=package.icon,
            icon_media_type=package.icon_media_type,
            spa_file_count=package.summary.spa_file_count,
            spa_bytes=package.summary.spa_bytes,
            wheel_count=package.summary.wheel_count,
            migration_count=package.summary.migration_count,
            migration_files=candidate.migration_files,
            uploaded_by=uploaded_by,
        )
        PluginPackageNavigationIcon.objects.bulk_create(
            PluginPackageNavigationIcon(
                package=pending, path=path, media_type=icon_media_type_of(path), icon_bytes=data
            )
            for path, data in package.navigation_icons.items()
        )
        if replaced_keys:
            self._after_commit_robustly(self._delete_unreferenced, replaced_keys)
        return pending, replaced_facts

    def approve(
        self,
        package_id: int,
        approved_by,
        *,
        untrusted_acknowledged: bool = False,
        access_growth_acknowledged: bool = False,
        reviewed_against_package_id: int | None = None,
        settings: dict | None = None,
        automatic: bool = False,
    ) -> Plugin:
        """Approve a pending package: install the plugin, or start its upgrade.

        The stored file is checked again first: it must still be the reviewed file, and its
        signature is judged with the trusted keys as they are now, so a key the operator has
        removed since the upload no longer makes the package Trusted. The keys are those of
        the package's provenance: PLUGINS_TRUSTED_SIGNING_KEYS for an upload, the keys its
        market source pins now for a package from a market, which must still make it Trusted.
        A changed verdict is saved even when the approval is then refused, so the review
        shows it. A first install from a market binds the plugin to its source, for good: a
        later market package must come from that source (an update), and is checked again
        under the plugin's lock to still come from it.

        A first approval installs the plugin: the SPA's files are written before the approval
        commits and served (`current` switched) only once it has; a failed approval leaves
        nothing served. A package with a backend gets its placement (port and Unix user id on
        the plugin node) and leaves the plugin `provisioning`, and one with a database gets
        its database record, in the same transaction; the platform maximums are checked
        again, as they are now. Approving a newer package of an installed plugin starts its
        upgrade (`PluginUpgradeService.start_locked`), with the acknowledgements, the
        reviewed baseline and the settings the upgrade needs.

        `automatic` is the market sync updating a plugin by itself (`approved_by` None): the
        upgrade is marked as the system's. No request ever sets it.

        Raises:
            PluginPackageNotFoundError: No package with this id.
            PackageNotPendingError: The package was already decided.
            PackageFileMismatchError: The stored file is missing or not the reviewed one.
            InvalidPluginError: The stored package breaks a package rule or asks for more than
                today's platform maximums.
            InvalidSignatureError: Its signature does not verify with today's trusted keys.
            MarketSourceRemovedError: A market package whose source was removed.
            MarketPackageUntrustedError: A market package its source no longer vouches for:
                the key that signed it is not pinned any more.
            MarketReleaseRevokedError: A market package whose version its source has revoked
                since the download.
            PluginIdentifierTakenError: A market package of an installed plugin that does not
                come from the source the plugin is bound to.
            PluginBoundToMarketError: An uploaded package of a plugin bound to a market source.
            PluginUninstallingError: The plugin is uninstalled or being deleted.
            UntrustedNotAcknowledgedError: The package is untrusted now and the SuperAdmin did
                not acknowledge it.
            NoPluginNodeError: The package has a backend and no plugin node is registered.
            PluginNodeFullError: The plugin node has no free port or user id left.
            PluginHostNotServedHereError: The plugin's host does not answer with this
                deployment's proof (`PluginHostVerifier`): another server holds that name.
            NoPluginDatabaseServerError: The package has a database and no plugin database
                server is registered.
            PluginNotUpgradableError, PluginVersionNotNewerError,
            PluginUpgradeUnavailableError, ReviewOutdatedError,
            AccessGrowthNotAcknowledgedError, InvalidPluginSettingsError: An upgrade's
                refusals (`PluginUpgradeService.start_locked`).
        """
        request = ApprovalRequest(
            untrusted_acknowledged=untrusted_acknowledged,
            access_growth_acknowledged=access_growth_acknowledged,
            reviewed_against_package_id=reviewed_against_package_id,
            settings=settings,
            automatic=automatic,
        )
        with tempfile.TemporaryFile() as local_copy:
            pending = self._pending_package(package_id)
            assert_plugin_in_service(pending.plugin)
            # Before anything is written: a plugin whose host another server holds would get
            # its people's login codes sent there (PluginHostVerifier).
            self._hosts.assert_served_here(pending.plugin.identifier)
            archive = self._reviewed_archive(pending, local_copy)
            _assert_within_platform_maximums(archive.manifest)
            provenance = PackageProvenance.of_package(pending)
            judgement = judge_package_signature(archive, provenance.trusted_keys())
            self._record_verdict(package_id, judgement)
            provenance.check_verdict(judgement.verdict)
            provenance.check_not_withdrawn()
            approved = self._approve_checked(
                package_id, approved_by, archive, local_copy, request, provenance
            )
        log_package_action(
            "approve",
            approved_by,
            approved.facts,
            # First, so the 200-character cut of a long line never takes it.
            **({"automatic": "true"} if automatic else {}),
            trust=approved.trust,
            signer=approved.signer_key_name or "none",
            untrusted_acknowledged=untrusted_acknowledged,
            market_source=provenance.market.source_id if provenance.market else "none",
        )
        return approved.plugin

    def _approve_checked(
        self,
        package_id: int,
        approved_by,
        archive: PackageArchive,
        local_copy: BinaryIO,
        request: ApprovalRequest,
        provenance: PackageProvenance,
    ) -> "_Approval":
        manifest = archive.manifest
        version_written = False
        committed = False

        def write_spa() -> None:
            nonlocal version_written
            if manifest.spa is None:
                return
            local_copy.seek(0)
            with zipfile.ZipFile(local_copy) as zip_file:
                self._publisher.write_version(
                    manifest.id,
                    manifest.version,
                    zip_file,
                    [file.path for file in archive.spa_files],
                )
            version_written = True

        def mark_committed() -> None:
            nonlocal committed
            committed = True

        try:
            with transaction.atomic():
                # Before the plugin, as at upload. A source removed since the verdict was
                # taken leaves nothing to bind the plugin to.
                if not _lock_market_source(provenance):
                    raise MarketSourceRemovedError()
                plugin, package = self._lock_pending(package_id)
                assert_plugin_in_service(plugin)
                # The binding as it is under the lock: the package must still come from the
                # source an installed plugin is bound to.
                provenance.check_may_register(plugin, None)
                facts = PackageFacts.of(package)
                # The verdict as `_record_verdict` stored it, read under the package's lock.
                trust, signer_key_name = package.trust, package.signer_key_name
                if plugin.current_package_id is not None:
                    PluginUpgradeService(
                        publisher=self._publisher, store=self._store, placements=self._placements
                    ).start_locked(plugin, package, approved_by, request, write_spa)
                    transaction.on_commit(mark_committed)
                else:
                    if package.trust == Trust.UNTRUSTED and not request.untrusted_acknowledged:
                        raise UntrustedNotAcknowledgedError()
                    write_spa()
                    transaction.on_commit(mark_committed)
                    self._install(plugin, package, manifest, approved_by)
        except BaseException:
            if version_written and not committed:
                self._discard_written_version(manifest)
            raise
        return _Approval(
            plugin=Plugin.objects.with_summary().get(pk=plugin.pk),
            facts=facts,
            trust=trust,
            signer_key_name=signer_key_name,
        )

    def _install(self, plugin: Plugin, package: PluginPackage, manifest, approved_by) -> None:
        """A plugin's first approval: `package` becomes its current package, and the plugin is
        bound to the market source the package came from, if any, for good."""
        package.review_state = ReviewState.APPROVED
        package.approved_by = approved_by
        package.approved_at = timezone.now()
        package.save(update_fields=["review_state", "approved_by", "approved_at"])
        if manifest.backend is not None:
            self._placements.ensure_placement(plugin)
        if manifest.database is not None:
            PluginDatabaseRecords().ensure_for(plugin)
        plugin.current_package = package
        plugin.state = PluginState.RUNNING if manifest.backend is None else PluginState.PROVISIONING
        plugin.name = manifest.name
        plugin.description = manifest.description
        plugin.market_source_id = package.market_source_id
        plugin.market_source_url = package.market_source_url
        plugin.save(
            update_fields=[
                "current_package",
                "state",
                "name",
                "description",
                "market_source",
                "market_source_url",
                "updated_at",
            ]
        )
        ActivityRecorder().package_approved(
            approved_by,
            identifier=plugin.identifier,
            version=package.version,
            trust=package.trust,
        )
        if manifest.spa is not None:
            identifier, version = manifest.id, manifest.version
            transaction.on_commit(lambda: self._publisher.switch_current(identifier, version))

    @staticmethod
    def _lock_pending(package_id: int) -> tuple[Plugin, PluginPackage]:
        """Lock the package's plugin, then the package, which must still be pending.

        Raises:
            PluginPackageNotFoundError: No package with this id.
            PackageNotPendingError: The package was already decided.
        """
        identifier = (
            PluginPackage.objects.filter(pk=package_id)
            .values_list("plugin__identifier", flat=True)
            .first()
        )
        plugin = lock_plugin(identifier) if identifier is not None else None
        package = (
            PluginPackage.objects.select_for_update(of=("self",))
            .filter(pk=package_id, plugin=plugin)
            .first()
            if plugin is not None
            else None
        )
        if package is None:
            raise PluginPackageNotFoundError()
        if package.review_state != ReviewState.PENDING:
            raise PackageNotPendingError()
        package.plugin = plugin
        return plugin, package

    def reject(self, package_id: int, rejected_by) -> None:
        """Reject a pending package: delete its row and file, and its plugin if never approved.

        A plugin deleted this way also loses its published files, once the deletion commits.

        Raises:
            PluginPackageNotFoundError: No package with this id.
            PackageNotPendingError: The package was already decided.
        """
        with transaction.atomic():
            plugin, package = self._lock_pending(package_id)
            facts = PackageFacts.of(package)
            package.delete()
            plugin_removed = plugin.current_package_id is None
            if plugin_removed:
                plugin.delete()
                self._after_commit_robustly(self._publisher.remove_plugin, plugin.identifier)
            self._after_commit_robustly(self._delete_unreferenced, [package.storage_key])
        log_package_action("reject", rejected_by, facts, plugin_removed=plugin_removed)

    @staticmethod
    def _after_commit_robustly(cleanup, *args) -> None:
        """Run `cleanup(*args)` once the transaction commits; a failure is logged and never
        undoes or fails what committed."""

        # A named function, not a `partial`: Django logs a failed robust callback by its
        # `__qualname__`, which a `partial` lacks, and would raise from the handler.
        def run_cleanup() -> None:
            cleanup(*args)

        transaction.on_commit(run_cleanup, robust=True)

    @staticmethod
    def _pending_package(package_id: int) -> PluginPackage:
        package = (
            PluginPackage.objects.select_related("plugin", "market_source")
            # The source's revocations are read: a version revoked since may not install.
            .defer("market_source__market_document", "market_source__skipped_entries")
            .filter(pk=package_id)
            .first()
        )
        if package is None:
            raise PluginPackageNotFoundError()
        if package.review_state != ReviewState.PENDING:
            raise PackageNotPendingError()
        return package

    def _reviewed_archive(self, package: PluginPackage, local_copy: BinaryIO) -> PackageArchive:
        """Download the package into `local_copy`, check it is the reviewed file, and read it."""
        try:
            self._store.download(package.storage_key, local_copy)
        except PackageFileMissingError:
            _log_file_mismatch(package, found=None)
            raise PackageFileMismatchError() from None
        found = _sha256(local_copy)
        if found != package.sha256:
            _log_file_mismatch(package, found=found)
            raise PackageFileMismatchError()
        return read_uploaded_package(local_copy)

    def _record_verdict(self, package_id: int, judgement: SignatureJudgement) -> PluginPackage:
        verdict = judgement.verdict
        verdict_fields = {
            "trust": verdict.trust,
            "signature_status": verdict.signature,
            "signer_key_id": verdict.key_id,
            "signer_key_name": verdict.key_name,
            "signer_public_key": judgement.signer_public_key,
        }
        with transaction.atomic():
            _, package = self._lock_pending(package_id)
            changed = [
                name for name, value in verdict_fields.items() if getattr(package, name) != value
            ]
            for name in changed:
                setattr(package, name, verdict_fields[name])
            if changed:
                package.save(update_fields=changed)
            # A market package's key is named after its source, so a sync that renamed the
            # source changes only the name: saved, but the package was not judged otherwise.
            if set(changed) & {"trust", "signature_status", "signer_public_key"}:
                logger.info(
                    "Plugin package {package_id} judged {trust} at approval ({signature}); "
                    "it was judged otherwise at upload",
                    package_id=package_id,
                    trust=verdict.trust,
                    signature=verdict.signature,
                )
        return package

    def _discard_written_version(self, manifest: PluginManifest) -> None:
        # Cleanup after a failed approval: the files are not served, so a failure here only
        # leaves them for the next approval of this version to replace.
        try:
            self._publisher.discard_version(manifest.id, manifest.version)
        except OSError:
            logger.exception(
                "Could not remove the unpublished files of {identifier} {version}",
                identifier=manifest.id,
                version=manifest.version,
            )

    def _discard_stored_files(self, storage_keys: list[str]) -> None:
        # Cleanup after a failed upload must not hide why the upload failed.
        try:
            self._delete_unreferenced(storage_keys)
        except Exception:
            logger.exception(
                "Could not delete {storage_keys} from the plugin package bucket after a failed "
                "upload; delete them by hand",
                storage_keys=storage_keys,
            )

    def _delete_unreferenced(self, storage_keys: list[str]) -> None:
        # A re-upload of identical bytes reuses the key of the package it replaced.
        referenced = set(
            PluginPackage.objects.filter(storage_key__in=storage_keys).values_list(
                "storage_key", flat=True
            )
        )
        for key in storage_keys:
            if key not in referenced:
                self._store.delete(key)


@dataclass(frozen=True)
class _Approval:
    """What an approval committed, for its audit line: the package's trust and signer as they
    were when it was approved."""

    plugin: Plugin
    facts: PackageFacts
    trust: str
    signer_key_name: str | None


def _lock_market_source(provenance: PackageProvenance) -> bool:
    """Lock a market package's source row until the transaction ends, so the source cannot be
    removed meanwhile; False when it is gone. True for an upload, which has no source."""
    if provenance.market is None:
        return True
    source_id = provenance.market_source_id
    if source_id is None:
        return False
    return bool(
        MarketSource.objects.select_for_update().filter(pk=source_id).values_list("pk", flat=True)
    )


def _assert_installable(manifest: PluginManifest) -> None:
    if manifest.spa is None and manifest.backend is None:
        raise InvalidPluginError(
            [
                Problem(
                    MANIFEST_LOC,
                    "declares neither an spa nor a backend section, so there is nothing to install",
                )
            ]
        )


def _assert_within_platform_maximums(manifest: PluginManifest) -> None:
    if problems := manifest_limit_problems(manifest, PlatformMaximums.from_settings()):
        raise InvalidPluginError(problems)


def _log_file_mismatch(package: PluginPackage, *, found: str | None) -> None:
    logger.error(
        "Plugin package {package_id}: the stored file {storage_key} is {problem}; "
        "expected sha256 {expected}, found {found}",
        package_id=package.pk,
        storage_key=package.storage_key,
        problem="missing" if found is None else "not the reviewed file",
        expected=package.sha256,
        found=found or "nothing",
    )


def _sha256(file: BinaryIO) -> str:
    file.seek(0)
    digest = hashlib.sha256()
    while chunk := file.read(_HASH_CHUNK_BYTES):
        digest.update(chunk)
    file.seek(0)
    return digest.hexdigest()
