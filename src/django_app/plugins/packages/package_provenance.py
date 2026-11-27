"""Where a package comes from, and the trust rules that follow from it.

An uploaded package is judged with the deployment's PLUGINS_TRUSTED_SIGNING_KEYS. A package
downloaded from a market source is judged with that source's pinned keys and nothing else, must
be Trusted by one of them, and must be the release its listing describes. The rules are decided
per package, never for the whole deployment, so one market's key never vouches for another
market's listing, nor for a package uploaded by hand.
"""

from dataclasses import dataclass
from enum import StrEnum

from epicstaff_plugin.contracts.manifest import PluginManifest
from epicstaff_plugin.contracts.market import BuildOrigin, Channel, DeclaredSource, SourceVisibility
from epicstaff_plugin.signing import PublicKey, SignatureVerdict, TrustedKey

from plugins.exceptions import (
    AutomaticUpdateSkippedError,
    MarketPackageMismatchError,
    MarketPackageUntrustedError,
    MarketReleaseRevokedError,
    MarketSourceRemovedError,
    PackageAwaitingReviewError,
    PluginBoundToMarketError,
    PluginIdentifierTakenError,
)
from plugins.models import (
    MarketSource,
    MarketSourceKey,
    MarketSourceKeyStatus,
    Plugin,
    PluginPackage,
)
from plugins.packages.signature_verifier import deployment_trusted_keys


@dataclass(frozen=True)
class MarketRelease:
    """One version of a plugin as a source's stored listing described it when the install began.

    Frozen at the click, so a sync running during the download cannot change what the package
    is checked against. `source_visibility` is what the market reported about the repository
    the version was built from (`public` or `private`); None when the listing does not say.
    `build_origin` is who built the package (`market` or `developer`), None when the listing
    does not say; `declared_source` is the repository and commit the developer says they built
    it from, only with `developer`, and nobody verified it. `channel` is the channel the
    listing published the version on.
    """

    source_id: int
    source_name: str
    source_url: str
    plugin_identifier: str
    version: str
    path: str
    sha256: str
    size: int
    index_sequence: int | None
    source_visibility: SourceVisibility | None
    build_origin: BuildOrigin | None
    declared_source: DeclaredSource | None
    channel: Channel


@dataclass(frozen=True)
class Withdrawal:
    """A source's revocation of a package's version, as it stands now."""

    plugin_identifier: str
    version: str
    reason: str
    replacement_version: str | None


@dataclass(frozen=True)
class MarketOrigin:
    """The market part of a package's provenance.

    `source_id` is None when the source was removed after the download: the URL copy remains,
    the keys are gone. `release` is set only while the package is being downloaded;
    `withdrawal` only for a stored package whose version the source has revoked since.
    """

    source_id: int | None
    source_name: str | None
    source_url: str
    pinned_keys: tuple[TrustedKey, ...]
    release: MarketRelease | None = None
    withdrawal: Withdrawal | None = None

    @property
    def label(self) -> str:
        return self.source_name or f"{self.source_url} (source removed)"


class InstallBlockerCode(StrEnum):
    """Why a market source's listing cannot install its plugin here: the identifier is held."""

    INSTALLED_FROM_OTHER_SOURCE = "installed_from_other_source"
    INSTALLED_FROM_REMOVED_SOURCE = "installed_from_removed_source"
    INSTALLED_FROM_UPLOAD = "installed_from_upload"
    REVIEW_PENDING_FROM_OTHER_SOURCE = "review_pending_from_other_source"
    REVIEW_PENDING_FROM_UPLOAD = "review_pending_from_upload"


@dataclass(frozen=True)
class InstallBlocker:
    """What holds a plugin identifier against an install from a market source.

    `source_id` and `source_name` name the other source the plugin is installed from, or the
    pending package came from; both None for an upload, and for a source removed since (then
    `source_url` is the copy the plugin or package kept).
    """

    code: InstallBlockerCode
    source_id: int | None = None
    source_name: str | None = None
    source_url: str | None = None


def market_install_blocker(
    plugin: Plugin | None, pending: PluginPackage | None, source_id: int | None
) -> InstallBlocker | None:
    """Whether a package from market source `source_id` may become `plugin`'s package, and why
    not: the binding rule, as `PackageProvenance.check_may_register` enforces it for a market
    package and the Store states it.

    An installed plugin takes packages only from the source it is bound to, while that source
    exists: a plugin whose source was removed is bound to nothing, so nothing updates it. A
    package waiting for review holds the identifier unless it came from the same source, which
    a new one replaces. `source_id` is None for a package whose source was removed since its
    download. `plugin` and `pending` come with their `market_source` (its name), or that costs
    a query each.
    """
    if plugin is None:
        return None
    bound_here = plugin.market_source_id is not None and plugin.market_source_id == source_id
    if plugin.current_package_id is not None and not bound_here:
        return _origin_blocker(
            plugin,
            InstallBlockerCode.INSTALLED_FROM_UPLOAD,
            InstallBlockerCode.INSTALLED_FROM_REMOVED_SOURCE,
            InstallBlockerCode.INSTALLED_FROM_OTHER_SOURCE,
        )
    if pending is None or pending.market_source_id == source_id:
        return None
    return _origin_blocker(
        pending,
        InstallBlockerCode.REVIEW_PENDING_FROM_UPLOAD,
        # A package from a removed source is still from another source than this one.
        InstallBlockerCode.REVIEW_PENDING_FROM_OTHER_SOURCE,
        InstallBlockerCode.REVIEW_PENDING_FROM_OTHER_SOURCE,
    )


def _origin_blocker(
    row: Plugin | PluginPackage,
    uploaded: InstallBlockerCode,
    removed_source: InstallBlockerCode,
    other_source: InstallBlockerCode,
) -> InstallBlocker:
    if row.market_source_url is None:
        return InstallBlocker(uploaded)
    if row.market_source_id is None:
        return InstallBlocker(removed_source, source_url=row.market_source_url)
    return InstallBlocker(
        other_source,
        source_id=row.market_source_id,
        source_name=row.market_source.name,
        source_url=row.market_source_url,
    )


@dataclass(frozen=True)
class PackageProvenance:
    """Where a package comes from: an upload (`market` None) or a market source.

    Upload and market are the only origins (a bundle copied by hand is out of scope), so this is
    one value with an optional market part rather than a family of classes. `automatic` marks a
    package the market sync downloads by itself to update an installed plugin
    (`AutomaticMarketUpdates`); it is never stored, and never set from a request.
    """

    market: MarketOrigin | None = None
    automatic: bool = False

    @classmethod
    def uploaded(cls) -> "PackageProvenance":
        return cls()

    @classmethod
    def from_market_release(
        cls, release: MarketRelease, pinned_keys: list[PublicKey], automatic: bool = False
    ) -> "PackageProvenance":
        """A package being downloaded for `release`, judged with the source's `pinned_keys`;
        `automatic` when the market sync updates the plugin by itself."""
        return cls(
            MarketOrigin(
                source_id=release.source_id,
                source_name=release.source_name,
                source_url=release.source_url,
                pinned_keys=_named_keys(release.source_name, pinned_keys),
                release=release,
            ),
            automatic=automatic,
        )

    @classmethod
    def of_package(cls, package: PluginPackage) -> "PackageProvenance":
        """The provenance of a stored package, with its source's keys and revocations as they
        are now.

        One query for a market package whose source still exists (its pinned keys); the source
        itself, with its revocations, is read through `package.market_source`, so select it
        with the package.
        """
        if package.market_source_url is None:
            return cls.uploaded()
        source = package.market_source
        if source is None:
            return cls(
                MarketOrigin(
                    source_id=None,
                    source_name=None,
                    source_url=package.market_source_url,
                    pinned_keys=(),
                )
            )
        return cls(
            MarketOrigin(
                source_id=source.pk,
                source_name=source.name,
                source_url=package.market_source_url,
                pinned_keys=_named_keys(source.name, pinned_source_keys(source.pk)),
                withdrawal=_withdrawal(source, package),
            )
        )

    def trusted_keys(self) -> list[TrustedKey]:
        """The keys that may make this package Trusted: the source's pinned keys for a market
        package, PLUGINS_TRUSTED_SIGNING_KEYS for an upload; never both."""
        if self.market is None:
            return deployment_trusted_keys()
        return list(self.market.pinned_keys)

    def check_manifest(self, manifest: PluginManifest) -> None:
        """A downloaded package must be the release its listing names.

        Raises:
            MarketPackageMismatchError: The manifest's id or version is not the release's; the
                message names the field.
        """
        release = self.market.release if self.market is not None else None
        if release is None:
            return
        for field, found, expected in (
            ("manifest.id", manifest.id, release.plugin_identifier),
            ("manifest.version", manifest.version, release.version),
        ):
            if found != expected:
                raise MarketPackageMismatchError(
                    detail=(
                        f"The downloaded package is not the one the market's index lists: its "
                        f"{field} is {found!r}, not {expected!r}."
                    )
                )

    def check_verdict(self, verdict: SignatureVerdict) -> None:
        """A market package must be Trusted by its source's pinned keys.

        Raises:
            MarketSourceRemovedError: The source was removed after the download.
            MarketPackageUntrustedError: The package is unsigned, or signed with a key the
                source does not pin.
        """
        if self.market is None:
            return
        if self.market.source_id is None:
            raise MarketSourceRemovedError()
        if verdict.trust == "trusted":
            return
        signature = (
            "is not signed"
            if verdict.key_id is None
            else f"is signed with key {verdict.key_id}, which is not pinned for that source"
        )
        raise MarketPackageUntrustedError(
            detail=(
                f"The package from the market source {self.market.label} {signature}. A package "
                "from a market must be signed with a key pinned for its source."
            )
        )

    def check_not_withdrawn(self) -> None:
        """A stored market package whose version its source has revoked since may not install.

        Raises:
            MarketReleaseRevokedError: The source's revocations withdraw the version.
        """
        withdrawal = self.market.withdrawal if self.market is not None else None
        if withdrawal is None:
            return
        raise MarketReleaseRevokedError(
            self.market.label,
            withdrawal.plugin_identifier,
            withdrawal.version,
            withdrawal.reason,
            withdrawal.replacement_version,
        )

    def check_may_register(self, plugin: Plugin | None, pending: PluginPackage | None) -> None:
        """Whether this package may become `plugin`'s package pending review.

        An upload may not replace a plugin bound to a market (installed from one, its source
        removed or not). A market package of an installed plugin is an update, allowed only
        from the source the plugin is bound to, while that source exists: updates come from
        the bound source with its keys, never from another market that lists the same
        identifier. A market package of a plugin not installed needs the identifier free. In
        both cases a package of it waiting for review blocks it unless it came from the same
        source, which it replaces as an upload replaces one.

        An automatic package only ever updates an installed plugin, and never replaces a
        package waiting for review, whoever it came from: a Superadmin's package under review
        stays theirs.

        Also called at approval, with `pending` None, to check again under the plugin's lock
        that the package still comes from the plugin's bound source.

        Raises:
            PluginBoundToMarketError: An upload for a plugin installed from a market source.
            PluginIdentifierTakenError: A market package whose identifier is taken; the message
                says by what.
            PackageAwaitingReviewError: An automatic package while a package of the plugin
                waits for review (internal, never an API answer).
            AutomaticUpdateSkippedError: An automatic package for a plugin that is not
                installed (internal, never an API answer).
        """
        if self.automatic:
            if plugin is None or plugin.current_package_id is None:
                raise AutomaticUpdateSkippedError(
                    "an automatic update only updates an installed plugin"
                )
            if pending is not None:
                raise PackageAwaitingReviewError(
                    f"a package of {plugin.identifier} is waiting for review"
                )
        if plugin is None:
            return
        if self.market is None:
            if plugin.market_source_url is not None:
                raise PluginBoundToMarketError(detail=_bound_message(plugin))
            return
        blocker = market_install_blocker(plugin, pending, self.market.source_id)
        if blocker is not None:
            raise _identifier_taken(plugin.identifier, _blocker_cause(blocker))

    def package_fields(self) -> dict:
        """The `PluginPackage` columns that record where the package came from."""
        if self.market is None:
            return {
                "market_source_id": None,
                "market_source_url": None,
                "market_source_visibility": None,
                "market_channel": None,
                **_build_fields(None),
            }
        release = self.market.release
        return {
            "market_source_id": self.market.source_id,
            "market_source_url": self.market.source_url,
            "market_source_visibility": release.source_visibility if release is not None else None,
            "market_channel": release.channel if release is not None else None,
            **_build_fields(release),
        }

    @property
    def market_source_id(self) -> int | None:
        return self.market.source_id if self.market is not None else None


def _build_fields(release: MarketRelease | None) -> dict:
    """Who built the package and the source the developer declares, as `release` lists them;
    all None for an upload."""
    build_origin = release.build_origin if release is not None else None
    declared = release.declared_source if release is not None else None
    return {
        "market_build_origin": build_origin,
        "market_declared_source_repository": declared.repository if declared is not None else None,
        "market_declared_source_commit": declared.commit if declared is not None else None,
    }


def pinned_source_keys(source_id: int) -> list[PublicKey]:
    """The keys a market source pins now, oldest first."""
    return [
        PublicKey.from_text(public_key)
        for public_key in MarketSourceKey.objects.filter(
            source_id=source_id, status=MarketSourceKeyStatus.PINNED
        )
        .order_by("pinned_at", "id")
        .values_list("public_key", flat=True)
    ]


def _withdrawal(source: MarketSource, package: PluginPackage) -> Withdrawal | None:
    revocation = source.revocation_of(package.plugin.identifier, package.version)
    if revocation is None:
        return None
    return Withdrawal(
        plugin_identifier=package.plugin.identifier,
        version=package.version,
        reason=revocation["reason"],
        replacement_version=revocation["replacement_version"],
    )


def _named_keys(source_name: str, keys: list[PublicKey]) -> tuple[TrustedKey, ...]:
    # The source's name is what the review shows as the signer: the SuperAdmin pinned the key
    # for that market, and the market's own key list has no names.
    return tuple(TrustedKey(name=source_name, public_key=key) for key in keys)


def _origin_of(source_url: str | None, source_name: str | None) -> str:
    """Where a plugin was installed from, or a package came from, in words: from its copy of
    the source's URL (None for an upload) and the source's name (None once it was removed)."""
    if source_url is None:
        return "an upload"
    if source_name is None:
        return f"the removed market source {source_url}"
    return f"the market source {source_name}"


def _row_origin(row: Plugin | PluginPackage) -> str:
    source = row.market_source
    return _origin_of(row.market_source_url, source.name if source is not None else None)


_INSTALLED_CODES = frozenset(
    {
        InstallBlockerCode.INSTALLED_FROM_OTHER_SOURCE,
        InstallBlockerCode.INSTALLED_FROM_REMOVED_SOURCE,
        InstallBlockerCode.INSTALLED_FROM_UPLOAD,
    }
)


def _blocker_cause(blocker: InstallBlocker) -> str:
    if blocker.code in _INSTALLED_CODES:
        return f"it is installed from {_origin_of(blocker.source_url, blocker.source_name)}"
    if blocker.code == InstallBlockerCode.REVIEW_PENDING_FROM_UPLOAD:
        return "a package of it uploaded by hand is waiting for review"
    return (
        f"a package of it from {_origin_of(blocker.source_url, blocker.source_name)} is waiting "
        "for review"
    )


def _identifier_taken(identifier: str, cause: str) -> PluginIdentifierTakenError:
    return PluginIdentifierTakenError(
        detail=f"The plugin identifier {identifier!r} is taken: {cause}."
    )


def _bound_message(plugin: Plugin) -> str:
    refusal = (
        f"{plugin.name} was installed from {_row_origin(plugin)}, so it cannot be changed by "
        "uploading a package."
    )
    if plugin.market_source_id is not None:
        return f"{refusal} Update it from its market source on the plugin's page."
    return (
        f"{refusal} Its source was removed, so it cannot be updated. To install another "
        "version, delete the plugin permanently (Delete permanently, which also deletes its "
        "data), then install it again."
    )
