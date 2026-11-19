"""Installing a plugin from the Store: download a listed release and put it up for review.

The market adds one step in front of the upload pipeline: resolve the release in the source's
stored listing, download its package under the fetcher's guarantees, check the size and SHA-256
the index lists, and hand the file to `PluginInstallationService.upload` with its provenance.
Approval, the review and the plugin node then treat it as any package.
"""

import hashlib
import tempfile
import time
from typing import BinaryIO

from django.utils import timezone
from epicstaff_plugin.contracts.market import IndexPlugin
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
    source_not_found,
)
from plugins.lifecycle.installation_service import PluginInstallationService, max_package_bytes
from plugins.market.market_fetcher import (
    PACKAGE_DOWNLOAD_DEADLINE_SECONDS,
    FetchBudget,
    MarketFetcher,
)
from plugins.market.market_url import MarketUrl
from plugins.models import MarketFailureCode, MarketListing, MarketSource, PluginPackage
from plugins.models.market import store_listing_filter
from plugins.packages.package_provenance import (
    MarketRelease,
    PackageProvenance,
    pinned_source_keys,
)

_HASH_CHUNK_BYTES = 1024 * 1024
# How many problems of a stored listing this EpicStaff can no longer read are reported.
MAX_LISTING_PROBLEMS = 20


class MarketInstallService:
    """Install a plugin from a market source the deployment has added. The caller is a SuperAdmin.

    Every refusal before the download downloads nothing, nothing is stored after any refused
    check, and every refusal is audited with its code.

    Args:
        clock: What the download's `PACKAGE_DOWNLOAD_DEADLINE_SECONDS` is counted on.
    """

    def __init__(self, installation: PluginInstallationService | None = None, clock=time.monotonic):
        self._installation = installation or PluginInstallationService()
        self._clock = clock

    def install(self, source_id: int, plugin_identifier: str, version: str, actor) -> PluginPackage:
        """Download `version` of `plugin_identifier` from the source and keep it pending review.

        Holds the request for as long as the download takes, up to
        `PACKAGE_DOWNLOAD_DEADLINE_SECONDS`; no database transaction is open meanwhile.

        Raises:
            MarketError: `market_source_not_found` (also when the source is removed during the
                download), `market_url_refused` (a plain http source outside development
                mode), `market_unreachable` (the download failed, was redirected, compressed or
                too slow), `market_invalid` (the stored listing entry no longer reads as this
                EpicStaff's market protocol, or names a package path outside the market).
            MarketIndexExpiredError: The source's last accepted index.json has expired.
            MarketListingNotFoundError: The source's listing does not offer the plugin.
            MarketListingChangedError: The version is not a stable version of the listing.
            MarketReleaseRevokedError: The source's last accepted revocations.json withdrew
                the version.
            PluginIdentifierTakenError: The identifier is installed, or waits for review from
                elsewhere.
            PackageTooLargeError: The index lists a size above PLUGINS_MAX_PACKAGE_MB.
            MarketPackageMismatchError: The download is not the package the index lists.
            MarketPackageUntrustedError: It is not signed with a key the source pins.
            And every refusal of `PluginInstallationService.upload`.
        """
        try:
            release, package, url = self._install(source_id, plugin_identifier, version, actor)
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
        )
        return package

    def _install(
        self, source_id: int, plugin_identifier: str, version: str, actor
    ) -> tuple[MarketRelease, PluginPackage, str]:
        # The revocations are read; the other large columns are not.
        source = (
            MarketSource.objects.defer("market_document", "skipped_entries")
            .filter(pk=source_id)
            .first()
        )
        if source is None:
            raise source_not_found()
        if source.index_expires_at is not None and source.index_expires_at <= timezone.now():
            raise MarketIndexExpiredError()
        release = _resolve_release(source, plugin_identifier, version)
        provenance = PackageProvenance.from_market_release(release, pinned_source_keys(source.pk))
        PluginInstallationService.assert_may_register(release.plugin_identifier, provenance)
        if release.size > max_package_bytes():
            raise PackageTooLargeError(
                detail=(
                    f"The market lists this package at {release.size} bytes, more than "
                    f"PLUGINS_MAX_PACKAGE_MB allows. Nothing was downloaded."
                )
            )
        # Parsed again rather than trusted as stored: a plain http source stops working once
        # development mode is off.
        url = MarketUrl.parse(source.base_url, allow_http=development_mode_on()).package_url(
            release.path
        )
        with tempfile.TemporaryFile() as download:
            self._download(url, download, release)
            package = self._installation.upload(download, release.size, actor, provenance)
        return release, package, url

    def _download(self, url: str, destination: BinaryIO, release: MarketRelease) -> None:
        """Download the package into `destination` and check it is exactly the listed file.

        Raises:
            MarketError: `market_unreachable`.
            MarketPackageMismatchError: More or fewer bytes than the index lists, or another
                SHA-256.
        """
        budget = FetchBudget(
            operation_seconds=PACKAGE_DOWNLOAD_DEADLINE_SECONDS,
            file_seconds=PACKAGE_DOWNLOAD_DEADLINE_SECONDS,
            clock=self._clock,
        )
        with MarketFetcher(budget=budget) as fetcher:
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


def _resolve_release(source: MarketSource, plugin_identifier: str, version: str) -> MarketRelease:
    """The release as the source's last good sync stored it, read once and frozen: listed,
    a stable version, and not withdrawn by the source's revocations."""
    listing = (
        MarketListing.objects.filter(
            store_listing_filter(), source=source, plugin_identifier=plugin_identifier
        )
        .only("entry")
        .first()
    )
    if listing is None:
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
    if entry is None or entry.channel != "stable":
        raise MarketListingChangedError(
            detail=(
                f"{version} is not a stable version of {plugin_identifier} in the market's "
                "listing any more. Load the Store again."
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
    )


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
