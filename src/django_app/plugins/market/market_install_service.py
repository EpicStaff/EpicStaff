"""Installing or updating a plugin from a market source: download a listed release and put it
up for review.

The market adds one step in front of the upload pipeline: resolve the release in the source's
stored listing, download its package under the fetcher's guarantees, check the size and SHA-256
the index lists, and hand the file to `PluginInstallationService.upload` with its provenance.
Approval, the review and the plugin node then treat it as any package.

The same path updates a plugin installed from that source: a newer release becomes its package
pending review, and approving it starts the upgrade, as for an uploaded newer version. Only the
plugin's bound source may update it (`PackageProvenance.check_may_register`).

A version is installable on the channels the source offers (`MarketSource.offered_channels`);
an automatic update installs stable SemVer releases only. A plugin its market unlisted can no longer
be installed, but the copy installed from the source still updates from it.
"""

import hashlib
import tempfile
import time
from typing import BinaryIO

from django.utils import timezone
from epicstaff_plugin.contracts.market import IndexPlugin
from epicstaff_plugin.contracts.versions import is_newer
from epicstaff_plugin.problems import Problem, format_loc
from pydantic import ValidationError
from utils.exceptions import CustomAPIExeption

from plugins.audit import log_market_install, log_market_install_refused
from plugins.development.development_mode import development_mode_on
from plugins.exceptions import (
    MarketError,
    MarketIndexExpiredError,
    MarketListingChangedError,
    MarketListingNotFoundError,
    MarketPackageMismatchError,
    MarketReleaseRevokedError,
    PackageTooLargeError,
    PluginVersionNotNewerError,
    source_not_found,
)
from plugins.lifecycle.installation_service import PluginInstallationService, max_package_bytes
from plugins.lifecycle.open_upgrades import latest_approved_package, open_upgrade_of
from plugins.market.market_fetcher import (
    PACKAGE_DOWNLOAD_DEADLINE_SECONDS,
    FetchBudget,
    MarketFetcher,
)
from plugins.market.market_network_access import MarketNetworkAccess, network_access_for
from plugins.market.market_read_token import MarketReadCredential, read_credential_for
from plugins.market.market_url import MarketUrl
from plugins.models import MarketFailureCode, MarketListing, MarketSource, Plugin, PluginPackage
from plugins.models.market import (
    STABLE_CHANNEL_ONLY,
    bound_listing_filter,
    may_install_automatically,
)
from plugins.packages.package_provenance import (
    MarketRelease,
    PackageProvenance,
    pinned_source_keys,
)

_HASH_CHUNK_BYTES = 1024 * 1024
# How many problems of a stored listing this EpicStaff can no longer read are reported.
MAX_LISTING_PROBLEMS = 20


class MarketInstallService:
    """Install a plugin from a market source the deployment has added, or update one installed
    from it. The caller is a SuperAdmin.

    Every refusal before the download downloads nothing, nothing is stored after any refused
    check, and every refusal is audited with its code.

    Args:
        clock: What the download's `PACKAGE_DOWNLOAD_DEADLINE_SECONDS` is counted on.
    """

    def __init__(self, installation: PluginInstallationService | None = None, clock=time.monotonic):
        self._installation = installation or PluginInstallationService()
        self._clock = clock

    def install(
        self,
        source_id: int,
        plugin_identifier: str,
        version: str,
        actor,
        automatic: bool = False,
    ) -> PluginPackage:
        """Download `version` of `plugin_identifier` from the source and keep it pending review.

        For a plugin installed from this source, `version` must be newer than its latest
        approved version; the package then waits for review as its upgrade. `automatic` is the
        market sync updating an installed plugin by itself (`actor` None): it never installs a
        plugin for the first time and never replaces a package waiting for review
        (`PackageProvenance.check_may_register`). No request ever sets it.

        Holds the request for as long as the download takes, up to
        `PACKAGE_DOWNLOAD_DEADLINE_SECONDS`; no database transaction is open meanwhile.

        Raises:
            MarketError: `market_source_not_found` (also when the source is removed during the
                download), `market_url_refused` (a plain http source outside development
                mode), `market_access_denied` (the market refused the source's read token, or
                asked for one it does not have, or the stored token can no longer be
                decrypted), `market_unreachable` (the download failed, was redirected,
                compressed or too slow), `market_invalid` (the stored listing entry no longer
                reads as this EpicStaff's market protocol, or names a package path outside the
                market).
            MarketIndexExpiredError: The source's last accepted index.json has expired.
            MarketListingNotFoundError: The source's listing does not offer the plugin, or the
                market unlisted it and it is not installed from the source.
            MarketListingChangedError: The version is not one the listing offers on the
                source's channels; for an automatic update, not a stable SemVer release.
            MarketReleaseRevokedError: The source's last accepted revocations.json withdrew
                the version.
            PluginIdentifierTakenError: The identifier is installed from elsewhere (an upload,
                another source, or a source since removed), or waits for review from elsewhere.
            PluginVersionNotNewerError: The plugin is installed from this source and `version`
                is not newer than its latest approved version; nothing is downloaded.
            PackageTooLargeError: The index lists a size above PLUGINS_MAX_PACKAGE_MB.
            MarketPackageMismatchError: The download is not the package the index lists.
            MarketPackageUntrustedError: It is not signed with a key the source pins.
            AutomaticUpdateSkippedError, PackageAwaitingReviewError: An automatic update of a
                plugin that is not installed, or whose package waits for review; internal,
                not audited as a refusal.
            And every refusal of `PluginInstallationService.upload`.
        """
        try:
            release, package, url, upgrade_from = self._install(
                source_id, plugin_identifier, version, actor, automatic
            )
        except CustomAPIExeption as refusal:
            log_market_install_refused(
                actor,
                source_id=source_id,
                plugin=plugin_identifier,
                version=version,
                code=refusal.default_code,
                message=str(refusal.detail),
            )
            raise
        log_market_install(
            actor,
            source_id=release.source_id,
            plugin=release.plugin_identifier,
            version=release.version,
            package_id=package.pk,
            index_sequence=release.index_sequence,
            sha256=package.sha256,
            url=url,
            upgrade_from=upgrade_from,
            trigger="automatic" if automatic else "manual",
        )
        return package

    def _install(
        self, source_id: int, plugin_identifier: str, version: str, actor, automatic: bool
    ) -> tuple[MarketRelease, PluginPackage, str, str | None]:
        """The release, the package pending review, the URL it came from, and the version it
        upgrades (None for a first install)."""
        # The revocations and the read token are read; the other large columns are not.
        source = (
            MarketSource.objects.defer("market_document", "skipped_entries")
            .filter(pk=source_id)
            .first()
        )
        if source is None:
            raise source_not_found()
        if source.index_expired(timezone.now()):
            raise MarketIndexExpiredError()
        release = _resolve_release(source, plugin_identifier, version, automatic)
        provenance = PackageProvenance.from_market_release(
            release, pinned_source_keys(source.pk), automatic=automatic
        )
        existing = PluginInstallationService.assert_may_register(
            release.plugin_identifier, provenance
        )
        upgrade_from = _assert_newer_than_installed(existing, release.version)
        if release.size > max_package_bytes():
            raise PackageTooLargeError(
                detail=(
                    f"The market lists this package at {release.size} bytes, more than "
                    f"PLUGINS_MAX_PACKAGE_MB allows. Nothing was downloaded."
                )
            )
        # Parsed again rather than trusted as stored: a plain http source stops working once
        # development mode is off.
        market_url = MarketUrl.parse(source.base_url, allow_http=development_mode_on())
        url = market_url.package_url(release.path)
        credential = read_credential_for(source, market_url)
        access = network_access_for(source)
        with tempfile.TemporaryFile() as download:
            self._download(url, download, release, credential, access)
            package = self._installation.upload(download, release.size, actor, provenance)
        return release, package, url, upgrade_from

    def _download(
        self,
        url: str,
        destination: BinaryIO,
        release: MarketRelease,
        credential: MarketReadCredential | None,
        access: MarketNetworkAccess,
    ) -> None:
        """Download the package into `destination` and check it is exactly the listed file.

        Raises:
            MarketError: `market_access_denied`, `market_unreachable`.
            MarketPackageMismatchError: More or fewer bytes than the index lists, or another
                SHA-256.
        """
        budget = FetchBudget(
            operation_seconds=PACKAGE_DOWNLOAD_DEADLINE_SECONDS,
            file_seconds=PACKAGE_DOWNLOAD_DEADLINE_SECONDS,
            clock=self._clock,
        )
        with MarketFetcher(budget=budget, credential=credential, access=access) as fetcher:
            try:
                received = fetcher.fetch_into(url, destination, release.size)
            except MarketError as error:
                if error.failure_code != MarketFailureCode.FILE_TOO_LARGE:
                    raise
                raise _mismatch(
                    f"its size is more than {release.size} bytes, the size the index lists"
                ) from None
        if received != release.size:
            raise _mismatch(f"its size is {received} bytes, not the {release.size} the index lists")
        found = _sha256(destination)
        if found != release.sha256:
            raise _mismatch(f"its sha256 is {found}, not {release.sha256}")


def _resolve_release(
    source: MarketSource, plugin_identifier: str, version: str, automatic: bool
) -> MarketRelease:
    """The release as the source's last good sync stored it, read once and frozen.

    The listing must be listed, or the plugin installed from the source (an unlisted plugin
    still updates; this is checked first, so a new install of it is never told more). The
    version must be on a channel the source offers and, for an automatic update, a stable
    SemVer release (`may_install_automatically`); and not withdrawn by the source's
    revocations.
    """
    listing = (
        MarketListing.objects.filter(
            bound_listing_filter(), source=source, plugin_identifier=plugin_identifier
        )
        .only("entry", "listed")
        .first()
    )
    if listing is None or not (listing.listed or _installed_from(source, plugin_identifier)):
        raise MarketListingNotFoundError()
    try:
        plugin = IndexPlugin.model_validate(listing.entry)
    except ValidationError as error:
        # Stored by an earlier sync, but this EpicStaff now reads the protocol more strictly. A
        # new sync leaves such an entry out, and the Store stops offering it.
        raise MarketError(
            MarketFailureCode.INVALID,
            f"The stored listing of {plugin_identifier} no longer reads as this EpicStaff's "
            "market protocol. Sync the source again, then load the Store again.",
            [
                Problem(
                    format_loc(f"index.plugins[{plugin_identifier}]", problem["loc"]),
                    problem["msg"],
                )
                for problem in error.errors()[:MAX_LISTING_PROBLEMS]
            ],
        ) from None
    entry = plugin.find_version(version)
    channels = STABLE_CHANNEL_ONLY if automatic else source.offered_channels()
    if entry is None or entry.channel not in channels:
        raise MarketListingChangedError(
            detail=(
                f"{version} is not a {' or '.join(channels)} version of {plugin_identifier} in "
                "the market's listing any more. Load the Store again."
            )
        )
    if automatic and not may_install_automatically(entry.version, entry.channel):
        raise MarketListingChangedError(
            detail=(
                f"{entry.version} of {plugin_identifier} is a pre-release: an automatic update "
                "installs SemVer releases only."
            )
        )
    if revocation := source.revocation_of(plugin.id, entry.version):
        raise MarketReleaseRevokedError(
            source.name,
            plugin.id,
            entry.version,
            revocation["reason"],
            revocation["replacement_version"],
        )
    return MarketRelease(
        source_id=source.pk,
        source_name=source.name,
        source_url=source.base_url,
        plugin_identifier=plugin.id,
        version=entry.version,
        path=entry.package.path,
        sha256=entry.package.sha256,
        size=entry.package.size,
        index_sequence=source.index_sequence,
        source_visibility=entry.source.visibility if entry.source is not None else None,
        build_origin=entry.build.by if entry.build is not None else None,
        declared_source=entry.build.declared_source if entry.build is not None else None,
        channel=entry.channel,
    )


def _installed_from(source: MarketSource, plugin_identifier: str) -> bool:
    """Whether the plugin is installed (a version approved) and bound to the source."""
    return Plugin.objects.filter(
        identifier=plugin_identifier, market_source_id=source.pk, current_package__isnull=False
    ).exists()


def _assert_newer_than_installed(existing: Plugin | None, version: str) -> str | None:
    """Refuse an update that is not newer before its package is downloaded; `upload` checks
    the version again with the other upgrade rules, which need the package. Returns the
    installed version, None when the plugin is not installed.

    Raises:
        PluginVersionNotNewerError: `version` is not newer than the latest approved version.
    """
    if existing is None or existing.current_package_id is None:
        return None
    installed = existing.current_package.version
    latest = latest_approved_package(existing, open_upgrade_of(existing)).version
    if not is_newer(version, latest):
        raise PluginVersionNotNewerError(
            version, installed_version=installed, latest_version=latest
        )
    return installed


def _mismatch(problem: str) -> MarketPackageMismatchError:
    return MarketPackageMismatchError(
        detail=f"The downloaded package is not the one the market's index lists: {problem}."
    )


def _sha256(file: BinaryIO) -> str:
    file.seek(0)
    digest = hashlib.sha256()
    while chunk := file.read(_HASH_CHUNK_BYTES):
        digest.update(chunk)
    file.seek(0)
    return digest.hexdigest()
