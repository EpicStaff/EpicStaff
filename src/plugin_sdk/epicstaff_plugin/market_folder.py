"""A market folder on disk: create it, add packages to it, and check it as EpicStaff would.

A market folder holds the files of the market protocol (`epicstaff_plugin.contracts.market`):
the three signed JSON files and `packages/<plugin id>/<version>.esplugin`. Copy the folder to any
static HTTPS host, bucket or Git repository that serves files as they are, and EpicStaff can add
its address as a market source.

Every write is staged next to its target and moved over it with `os.replace`, so a reader sees
an old file or a new one, never half of one. An operation that fails leaves the folder as it was.

`index.json` names the `sequence` of the `revocations.json` it was published with
(`revocations_sequence`), and EpicStaff refuses an older `revocations.json` than that. So
`revocations.json` is only ever signed in `_signed_publication`, together with the index that
names it, and is written before that index. `revoke` is the only operation that changes it.
"""

import hashlib
import json
import os
import secrets
from collections.abc import Iterable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, cast, get_args

from epicstaff_plugin.contracts.manifest import PluginManifest
from epicstaff_plugin.contracts.market import (
    ALL_VERSIONS,
    INDEX_FILE_NAME,
    MARKET_FILE_NAME,
    MARKET_FILES,
    MARKET_PROTOCOL_VERSION,
    MAX_ACCESS_DECLARATIONS,
    MAX_SUMMARY_LENGTH,
    MEDIA_KINDS,
    PACKAGES_DIRECTORY,
    REVOCATIONS_FILE_NAME,
    Channel,
    IndexPlugin,
    MarketDocument,
    MarketFileKind,
    MarketIndex,
    MediaKind,
    MediaReference,
    PackageReference,
    Revocation,
    RevocationList,
    format_timestamp,
)
from epicstaff_plugin.contracts.versions import version_key
from epicstaff_plugin.json_documents import load_json_object
from epicstaff_plugin.market_media import media_problem
from epicstaff_plugin.market_signing import (
    MarketFileError,
    Verified,
    read_market_file,
    read_market_self_signed,
    sign_market_file,
    validate_market_document,
)
from epicstaff_plugin.package_layout import PACKAGE_EXTENSION, read_package_file
from epicstaff_plugin.package_writer import write_signed_copy
from epicstaff_plugin.problems import PackageProblemsError, Problem
from epicstaff_plugin.signing import (
    InvalidPackageSignatureError,
    PublicKey,
    SecretKey,
    SignatureFormatError,
    TrustedKey,
    evaluate_package_signature,
    sign_package,
)

DEFAULT_VALID_FOR_DAYS = 30
MAX_VALID_FOR_DAYS = 365
FIRST_SEQUENCE = 1
_ELLIPSIS = "\N{HORIZONTAL ELLIPSIS}"
_HASH_CHUNK_BYTES = 1024 * 1024
_MARKET_KEY_NAME = "market"
MEDIA_DIRECTORY = "media/"

ListingField = Literal[
    "summary",
    "description",
    "data_disclosure",
    "categories",
    "tags",
    "homepage",
    "support_url",
    "privacy_policy_url",
    "repository",
    "icon",
    "screenshots",
]
LISTING_FIELDS: tuple[ListingField, ...] = get_args(ListingField)
# The fields a listing needs, which `clear` may not remove.
_REQUIRED_LISTING_FIELDS = frozenset({"summary"})


class MarketFolderError(Exception):
    """The folder is not in a state the operation allows: not a market, already one, a version
    already listed, or a key that is not the market's active signing key."""


@dataclass(frozen=True)
class MarketMetadata:
    """What `market.json` says about the market."""

    name: str
    description: str | None = None
    homepage: str | None = None
    contact: str | None = None


@dataclass(frozen=True)
class ListingOptions:
    """What `add_package` writes into the index beyond what the package's manifest says.

    `summary` defaults to the plugin's summary already in the index, else to its manifest
    description shortened to `MAX_SUMMARY_LENGTH`. `repository` is the plugin's repository;
    with `commit` (and optionally `tag`) it is also the version's `source`.
    """

    summary: str | None = None
    channel: Channel = "stable"
    changelog: str | None = None
    repository: str | None = None
    commit: str | None = None
    tag: str | None = None
    valid_for_days: int = DEFAULT_VALID_FOR_DAYS


@dataclass(frozen=True)
class Screenshot:
    """An image file to show as a screenshot, and its optional caption."""

    path: Path
    caption: str | None = None


@dataclass(frozen=True)
class ListingDetails:
    """What `set_listing` writes into a plugin's index entry.

    A field left at None (or an empty tuple for `screenshots`) keeps what the entry holds; a
    given one replaces it, a list as a whole. `clear` names fields to remove from the entry
    (any of `LISTING_FIELDS` but `summary`). `description` and `data_disclosure` are Markdown
    text; `icon` and each screenshot are image files, copied into the market by hash.
    """

    summary: str | None = None
    description: str | None = None
    data_disclosure: str | None = None
    categories: tuple[str, ...] | None = None
    tags: tuple[str, ...] | None = None
    homepage: str | None = None
    support_url: str | None = None
    privacy_policy_url: str | None = None
    repository: str | None = None
    icon: Path | None = None
    screenshots: tuple[Screenshot, ...] = ()
    clear: frozenset[ListingField] = frozenset()
    valid_for_days: int = DEFAULT_VALID_FOR_DAYS


@dataclass(frozen=True)
class UpdatedListing:
    """A listing `set_listing` published."""

    plugin_id: str
    index_sequence: int
    copied_images: tuple[str, ...]
    """The image files written into the market, relative to its folder, as the index names
    them. An image the folder already held under its hash is not copied again."""


@dataclass(frozen=True)
class AddedVersion:
    """A version `add_package` published."""

    plugin_id: str
    version: str
    package_path: str
    """Relative to the market folder, as the index names it."""
    sha256: str
    size: int
    index_sequence: int


@dataclass(frozen=True)
class RevocationRequest:
    """What `revoke` pulls back: `versions`, or every version with `all_versions`, never both.

    `reason` is shown to the Superadmins of every EpicStaff that installed a revoked version:
    plain text of at most 200 characters. `replacement_version` names a stable version of the
    plugin the market lists, not revoked, to update to instead; it cannot go with
    `all_versions`. Versions compare as SemVer, build metadata aside.
    """

    reason: str
    versions: tuple[str, ...] = ()
    all_versions: bool = False
    replacement_version: str | None = None
    valid_for_days: int = DEFAULT_VALID_FOR_DAYS


@dataclass(frozen=True)
class PublishedRevocation:
    """A revocation `revoke` published."""

    plugin_id: str
    versions: tuple[str, ...]
    """The versions revoked, as given; empty when `all_versions` is True."""
    all_versions: bool
    revocations_sequence: int
    index_sequence: int
    notes: tuple[str, ...]
    """What the market should know but that did not stop the revocation: a plugin or version
    the index does not list, which may have been removed while installs of it remain."""


@dataclass(frozen=True)
class MarketCheck:
    """What `check` found. The folder is valid when `problems` is empty."""

    market: MarketDocument | None = None
    index: MarketIndex | None = None
    revocations: RevocationList | None = None
    signed_by: PublicKey | None = None
    problems: tuple[Problem, ...] = field(default_factory=tuple)

    @property
    def ok(self) -> bool:
        return not self.problems


def initialise(directory: Path, secret_key: SecretKey, metadata: MarketMetadata) -> MarketDocument:
    """Create a market in `directory` (made if missing), signed with `secret_key`.

    Writes `market.json` listing the key as the active signing key, an empty `revocations.json`
    (sequence 1) and an empty `index.json` (sequence 1, naming revocations sequence 1, valid for
    `DEFAULT_VALID_FOR_DAYS` days), each with its signature.

    Raises:
        MarketFolderError: `directory` already holds a market file, or is not a directory.
        MarketFileError: `metadata` breaks a rule of `market.json` (`invalid`, with problems).
    """
    if directory.exists() and not directory.is_dir():
        raise MarketFolderError(f"{directory} is not a directory")
    existing = [
        market_file.name
        for market_file in MARKET_FILES.values()
        if (directory / market_file.name).exists()
        or (directory / market_file.signature_name).exists()
    ]
    if existing:
        raise MarketFolderError(f"{directory} already holds a market ({', '.join(existing)})")
    public_key = secret_key.public_key
    now = _now()
    market = {
        "protocol": MARKET_PROTOCOL_VERSION,
        "name": metadata.name,
        **_present(
            description=metadata.description,
            homepage=metadata.homepage,
            contact=metadata.contact,
        ),
        "access": "public",
        "signing_keys": [
            {
                "key_id": public_key.display_id,
                "public_key": public_key.to_text(),
                "status": "active",
            }
        ],
    }
    index = {
        "protocol": MARKET_PROTOCOL_VERSION,
        "market": metadata.name,
        "generated_at": format_timestamp(now),
        "expires_at": format_timestamp(now + timedelta(days=DEFAULT_VALID_FOR_DAYS)),
        "sequence": FIRST_SEQUENCE,
        "revocations_sequence": FIRST_SEQUENCE,
        "plugins": [],
    }
    revocations = {
        "protocol": MARKET_PROTOCOL_VERSION,
        "market": metadata.name,
        "generated_at": format_timestamp(now),
        "sequence": FIRST_SEQUENCE,
        "revocations": [],
    }
    files = {
        **_signed("market", market, secret_key),
        **_signed_publication(secret_key, index, revocations),
    }
    directory.mkdir(parents=True, exist_ok=True)
    _replace_all(directory, files)
    return cast(MarketDocument, validate_market_document("market", files[MARKET_FILE_NAME]))


def add_package(
    directory: Path,
    package_path: Path,
    secret_key: SecretKey,
    listing_options: ListingOptions | None = None,
) -> AddedVersion:
    """Publish a package in the market: copy it re-signed with the market's key, and list it.

    The package is read with the rules EpicStaff applies at upload (a signature it carries is
    replaced), written to `packages/<id>/<version>.esplugin` signed with `secret_key`, and its
    version entry, copied from the manifest, is added to `index.json` with the final file's
    `sha256` and `size`. The plugin's name and publisher are refreshed from the manifest when
    this is its newest version, and so is its description while the listed one is the previous
    newest version's manifest description: a Markdown description set with `set_listing` stays.
    The index's `sequence` goes up by one, its
    `revocations_sequence` becomes the sequence of the folder's `revocations.json`, and
    `generated_at` and `expires_at` (`listing_options.valid_for_days` from now) are set anew.

    Raises:
        MarketFolderError: `directory` is not a market, `secret_key` is not one of its active
            signing keys, the version is already listed or its file exists, `valid_for_days`
            is out of range, or the index names a newer `revocations.json` than the folder holds.
        MarketFileError: A market file of the folder does not verify, or the new index breaks a
            protocol rule (`invalid`, with problems; `listing_options` most likely).
        PackageProblemsError: The package breaks a package rule, or declares more `access`
            entries than a market lists (`MAX_ACCESS_DECLARATIONS`).
    """
    options = listing_options or ListingOptions()
    folder = _read_for_publishing(directory, secret_key, options.valid_for_days)
    index, revocations = folder.index_document, folder.revocations

    package = read_package_file(package_path, ignore_signature=True)
    manifest = package.manifest
    if len(manifest.access) > MAX_ACCESS_DECLARATIONS:
        # The manifest has no cap of its own here; a market index does.
        raise PackageProblemsError(
            [
                Problem(
                    "manifest.access",
                    f"declares {len(manifest.access)} resource types; a market lists at most "
                    f"{MAX_ACCESS_DECLARATIONS}",
                )
            ]
        )
    relative_path = f"{PACKAGES_DIRECTORY}{manifest.id}/{manifest.version}{PACKAGE_EXTENSION}"
    target = directory / relative_path
    entry = _entry(index, manifest.id)
    if entry is not None and any(
        version_key(version["version"]) == version_key(manifest.version)
        for version in entry["versions"]
    ):
        raise MarketFolderError(f"{manifest.id} {manifest.version} is already listed")
    if target.exists():
        raise MarketFolderError(f"{relative_path} already exists")

    now = _now()
    listed_description_from_manifest = _description_came_from_a_manifest(
        directory, entry, manifest.version
    )
    # Checked once with a stand-in for the package's hash and size, to refuse options the index
    # cannot hold before a large package is copied. A failure later still writes nothing.
    _updated_index(
        index,
        revocations,
        manifest,
        options,
        relative_path,
        "0" * 64,
        1,
        now,
        refresh_description=listed_description_from_manifest,
    )

    with _created_directories(target.parent) as created:
        staged = target.with_name(f".{target.name}.{secrets.token_hex(4)}.pending")
        try:
            signature = sign_package(package.contents, manifest.id, manifest.version, secret_key)
            write_signed_copy(package_path, package, signature, staged)
            sha256, size = _hash_file(staged)
            updated = _updated_index(
                index,
                revocations,
                manifest,
                options,
                relative_path,
                sha256,
                size,
                now,
                refresh_description=listed_description_from_manifest,
            )
            index_files = _signed_publication(secret_key, updated)
            os.replace(staged, target)
            try:
                _replace_all(directory, index_files)
            except BaseException:
                target.unlink(missing_ok=True)
                raise
        except BaseException:
            staged.unlink(missing_ok=True)
            raise
        created.clear()
        return AddedVersion(
            plugin_id=manifest.id,
            version=manifest.version,
            package_path=relative_path,
            sha256=sha256,
            size=size,
            index_sequence=updated["sequence"],
        )


def set_listing(
    directory: Path, plugin_id: str, secret_key: SecretKey, details: ListingDetails
) -> UpdatedListing:
    """Set what the store shows about a listed plugin, and publish the index.

    The fields `details` gives replace the entry's, the ones it clears are removed, and the rest
    stay. The icon and each screenshot are checked with the rules EpicStaff applies when it
    downloads them (`market_media.media_problem`), then copied to
    `packages/<id>/media/<sha256><extension>` and named in the index by path, `sha256` and
    `size`. Image files the entry no longer names stay in the folder: an EpicStaff still
    syncing the previous index may yet download them. The index's `sequence` goes up by one, its
    `revocations_sequence` becomes the sequence of the folder's `revocations.json`, and
    `generated_at` and `expires_at` (`details.valid_for_days` from now) are set anew.

    Raises:
        MarketFolderError: `directory` is not a market, `secret_key` is not one of its active
            signing keys, the plugin is not listed, a field is both given and cleared or is
            `summary` cleared, an image file cannot be read or breaks an image rule,
            `valid_for_days` is out of range, or the index names a newer `revocations.json`
            than the folder holds.
        MarketFileError: A market file of the folder does not verify, or the new index breaks a
            protocol rule (`invalid`, with problems; `details` most likely).
    """
    folder = _read_for_publishing(directory, secret_key, details.valid_for_days)
    index, revocations = folder.index_document, folder.revocations
    _check_cleared_fields(details)
    if _entry(index, plugin_id) is None:
        raise MarketFolderError(
            f"{plugin_id} is not listed in this market; publish a version with market add first"
        )
    media_directory = f"{PACKAGES_DIRECTORY}{plugin_id}/{MEDIA_DIRECTORY}"
    images: dict[str, bytes] = {}
    icon = None
    if details.icon is not None:
        icon = _media_reference("icon", details.icon, None, media_directory, images)
    screenshots = [
        _media_reference("screenshot", shot.path, shot.caption, media_directory, images)
        for shot in details.screenshots
    ]

    given = _given_fields(details)
    if icon is not None:
        given["icon"] = icon
    if screenshots:
        given["screenshots"] = screenshots

    updated = json.loads(json.dumps(index))
    entry = _entry(updated, plugin_id)
    if entry is None:
        raise AssertionError("the entry was found in the index this is a copy of")
    versions = entry.pop("versions")
    for name in details.clear:
        entry.pop(name, None)
    entry.update(given)
    # Put back last, so a plugin's own fields come before its versions.
    entry["versions"] = versions
    _advance_index(updated, revocations.sequence, _now(), details.valid_for_days)
    validate_market_document("index", _serialise(updated))

    new_images = {path: data for path, data in images.items() if not _holds(directory / path, data)}
    with _created_directories(directory / media_directory) as created:
        written: list[Path] = []
        try:
            for path, data in new_images.items():
                _write_replacing(directory / path, data)
                written.append(directory / path)
            _replace_all(directory, _signed_publication(secret_key, updated))
        except BaseException:
            for path in written:
                path.unlink(missing_ok=True)
            raise
        if new_images:
            created.clear()
    return UpdatedListing(
        plugin_id=plugin_id,
        index_sequence=updated["sequence"],
        copied_images=tuple(new_images),
    )


def revoke(
    directory: Path, plugin_id: str, secret_key: SecretKey, request: RevocationRequest
) -> PublishedRevocation:
    """Revoke versions of a plugin: add an entry to `revocations.json`, and publish both lists.

    The entry names `plugin_id`, the versions (or `*`), the reason, the replacement and the time
    of revoking. `revocations.json`'s `sequence` goes up by one and its `generated_at` is set
    anew. The index's `sequence` goes up by one, its `revocations_sequence` becomes the new
    revocations sequence, and `generated_at` and `expires_at` (`request.valid_for_days` from now)
    are set anew. `revocations.json` is written before the index that names it.

    A plugin or version the index does not list may still be revoked: it may have been removed
    from the index while installs of it remain. The result notes each one. Nothing is removed
    from the index or the folder; EpicStaff refuses to install a revoked version and warns where
    one is installed.

    Raises:
        MarketFolderError: `directory` is not a market, `secret_key` is not one of its active
            signing keys, `valid_for_days` is out of range, or the index names a newer
            `revocations.json` than the folder holds; the request names neither or both of
            `versions` and `all_versions`, a version twice, a version an earlier entry already
            revokes (or every version, when one revokes `*`), or a replacement with
            `all_versions`, or one that is not a listed stable version or is revoked.
        MarketFileError: A market file of the folder does not verify, or the new entry breaks a
            protocol rule (`invalid`, with problems: a version that is not SemVer, a reason
            longer than 200 characters or with a control character).
    """
    _check_revocation_shape(request)
    folder = _read_for_publishing(directory, secret_key, request.valid_for_days)
    now = _now()
    revocations = json.loads(json.dumps(folder.revocations_document))
    revocations["revocations"].append(
        {
            "plugin_id": plugin_id,
            "versions": ALL_VERSIONS if request.all_versions else list(request.versions),
            "reason": request.reason,
            "revoked_at": format_timestamp(now),
            **_present(replacement_version=request.replacement_version),
        }
    )
    revocations["sequence"] += 1
    revocations["generated_at"] = format_timestamp(now)
    # Checked first, so every version below is SemVer and compares with `version_key`.
    validate_market_document("revocations", _serialise(revocations))

    _check_not_yet_revoked(folder.revocations, plugin_id, request)
    listed = next((plugin for plugin in folder.index.plugins if plugin.id == plugin_id), None)
    _check_replacement(listed, folder.revocations, plugin_id, request)

    index = json.loads(json.dumps(folder.index_document))
    _advance_index(index, revocations["sequence"], now, request.valid_for_days)
    validate_market_document("index", _serialise(index))
    _replace_all(directory, _signed_publication(secret_key, index, revocations))
    return PublishedRevocation(
        plugin_id=plugin_id,
        versions=request.versions,
        all_versions=request.all_versions,
        revocations_sequence=revocations["sequence"],
        index_sequence=index["sequence"],
        notes=_unlisted_notes(listed, plugin_id, request),
    )


def _check_revocation_shape(request: RevocationRequest) -> None:
    if request.all_versions == bool(request.versions):
        raise MarketFolderError("name the versions to revoke, or all versions, but not both")
    if request.all_versions and request.replacement_version is not None:
        raise MarketFolderError(
            "a replacement cannot go with all versions: it would be revoked as well"
        )


def _check_not_yet_revoked(
    revocations: RevocationList, plugin_id: str, request: RevocationRequest
) -> None:
    """Refuse a version given twice or already revoked: EpicStaff shows the first entry that
    revokes a version, so a second one would never be seen.

    Revoking every version when some are already revoked is allowed: the earlier entries keep
    their reasons, and the new one covers the rest.
    """
    earlier = [entry for entry in revocations.revocations if entry.plugin_id == plugin_id]
    if any(entry.versions == ALL_VERSIONS for entry in earlier):
        raise MarketFolderError(f"every version of {plugin_id} is already revoked")
    given: set[Any] = set()
    for version in request.versions:
        key = version_key(version)
        if key in given:
            raise MarketFolderError(f"{version} is given twice (build metadata aside)")
        if any(_revokes(entry, version) for entry in earlier):
            raise MarketFolderError(f"{plugin_id} {version} is already revoked")
        given.add(key)


def _check_replacement(
    listed: IndexPlugin | None,
    revocations: RevocationList,
    plugin_id: str,
    request: RevocationRequest,
) -> None:
    replacement = request.replacement_version
    if replacement is None:
        return
    entry = listed.find_version(replacement) if listed is not None else None
    if entry is None or entry.channel != "stable":
        raise MarketFolderError(
            f"the replacement {replacement} is not a stable version of {plugin_id} this market "
            "lists"
        )
    revoked_earlier = any(
        revocation.plugin_id == plugin_id and _revokes(revocation, replacement)
        for revocation in revocations.revocations
    )
    revoked_now = version_key(replacement) in {version_key(given) for given in request.versions}
    if revoked_earlier or revoked_now:
        raise MarketFolderError(f"the replacement {replacement} is revoked")


def _revokes(revocation: Revocation, version: str) -> bool:
    """Whether `revocation` revokes `version`, as EpicStaff matches them: build metadata
    aside."""
    if revocation.versions == ALL_VERSIONS:
        return True
    return any(version_key(revoked) == version_key(version) for revoked in revocation.versions)


def _unlisted_notes(
    listed: IndexPlugin | None, plugin_id: str, request: RevocationRequest
) -> tuple[str, ...]:
    """A note for the plugin, or for each version, that the index does not list."""
    if listed is None:
        unlisted = [plugin_id]
    else:
        unlisted = [
            f"{plugin_id} {version}"
            for version in request.versions
            if listed.find_version(version) is None
        ]
    return tuple(
        f"{name} is not listed in the index; revoked all the same, for the deployments that "
        "installed it before it was removed"
        for name in unlisted
    )


def _given_fields(details: ListingDetails) -> dict[str, Any]:
    """The listing fields `details` gives, as the index writes them; the icon and screenshots
    are still the files given."""
    return _present(
        summary=details.summary,
        description=details.description,
        data_disclosure=details.data_disclosure,
        categories=list(details.categories) if details.categories is not None else None,
        tags=list(details.tags) if details.tags is not None else None,
        homepage=details.homepage,
        support_url=details.support_url,
        privacy_policy_url=details.privacy_policy_url,
        repository=details.repository,
        icon=details.icon,
        screenshots=list(details.screenshots) or None,
    )


def _check_cleared_fields(details: ListingDetails) -> None:
    unknown = sorted(set(details.clear) - set(LISTING_FIELDS))
    if unknown:
        raise MarketFolderError(f"cannot clear {', '.join(unknown)}: not a listing field")
    required = sorted(set(details.clear) & _REQUIRED_LISTING_FIELDS)
    if required:
        raise MarketFolderError(f"cannot clear {', '.join(required)}: a listing needs it")
    both = sorted(set(details.clear) & set(_given_fields(details)))
    if both:
        raise MarketFolderError(f"{', '.join(both)} is both given and cleared")


def _holds(path: Path, data: bytes) -> bool:
    """Whether `path` is a regular file of exactly `data`, so it need not be written again."""
    return path.is_file() and not path.is_symlink() and path.read_bytes() == data


def _media_reference(
    kind: MediaKind,
    source: Path,
    caption: str | None,
    media_directory: str,
    images: dict[str, bytes],
) -> dict[str, Any]:
    """Read an image file, check it as EpicStaff will, and return its index reference.

    Its bytes are added to `images` under the path the index names.
    """
    rules = MEDIA_KINDS[kind]
    extension = source.suffix.lower()
    if extension not in rules.media_types:
        raise MarketFolderError(
            f"{source}: is not an allowed {kind} format ({', '.join(rules.extensions)})"
        )
    try:
        if not source.is_file():
            raise MarketFolderError(f"{source}: is missing or not a regular file")
        if source.stat().st_size > rules.max_bytes:
            raise MarketFolderError(
                f"{source}: is larger than {rules.max_bytes} bytes, the cap on a {kind}"
            )
        data = source.read_bytes()
    except OSError as error:
        raise MarketFolderError(f"{source}: cannot be read: {error}") from None
    if not data:
        raise MarketFolderError(f"{source}: is empty")
    sha256 = hashlib.sha256(data).hexdigest()
    path = f"{media_directory}{sha256}{extension}"
    reference = MediaReference(path=path, sha256=sha256, size=len(data))
    if problem := media_problem(kind, reference, data):
        raise MarketFolderError(f"{source}: {problem}")
    images[path] = data
    # The caption is checked with the whole index, as every other listing field is.
    return {"path": path, "sha256": sha256, "size": len(data), **_present(caption=caption)}


def _write_replacing(target: Path, data: bytes) -> None:
    staged = target.with_name(f".{target.name}.{secrets.token_hex(4)}.pending")
    try:
        staged.write_bytes(data)
        os.replace(staged, target)
    finally:
        staged.unlink(missing_ok=True)


def check(directory: Path, public_key: PublicKey | None = None) -> MarketCheck:
    """Check a market folder the way EpicStaff checks a market, and every package it lists.

    `market.json` must verify with an active key it lists, or, given `public_key`, with that
    key (as EpicStaff, which pins the key, does). `index.json` and `revocations.json` must verify
    with the same key set and name the market (`market`), `revocations.json` must not be older
    than the one the index names (`revocations_sequence`), and every listed package must exist
    with the index's `sha256` and `size`, be the plugin and version the index says, and be
    signed with a market key. Every image the index names must exist and pass the checks
    EpicStaff applies when it downloads it (`market_media.media_problem`). Stricter than EpicStaff in two ways: an index entry this SDK
    cannot read, which EpicStaff would leave out, is a problem, and so is an index that names an
    older `revocations.json` than the folder holds (published before the current revocations).
    """
    try:
        market_raw, market_signature = _read_pair(directory, "market")
        if public_key is None:
            verified_market = read_market_self_signed(market_raw, market_signature)
        else:
            verified_market = read_market_file("market", market_raw, market_signature, [public_key])
    except MarketFileError as error:
        return MarketCheck(problems=_file_problems("market", error))
    except MarketFolderError as error:
        return MarketCheck(problems=(Problem(MARKET_FILE_NAME, str(error)),))
    market = verified_market.document
    keys = [public_key] if public_key is not None else _listed_keys(market)
    problems: list[Problem] = []

    index = _checked(directory, "index", keys, problems)
    revocations = _checked(directory, "revocations", keys, problems)
    for kind, document in (("index", index), ("revocations", revocations)):
        if document is not None and document.market != market.name:
            problems.append(
                Problem(
                    f"{kind}.market", f"is {document.market!r}, but the market is {market.name!r}"
                )
            )
    if isinstance(index, MarketIndex) and isinstance(revocations, RevocationList):
        problems.extend(_revocations_sequence_problems(index, revocations))
    if isinstance(index, MarketIndex):
        for plugin in index.plugins:
            problems.extend(_image_problems(directory, plugin))
            for version in plugin.versions:
                problems.extend(
                    _package_problems(directory, plugin.id, version.version, version.package, keys)
                )
    return MarketCheck(
        market=market,
        index=index if isinstance(index, MarketIndex) else None,
        revocations=revocations if isinstance(revocations, RevocationList) else None,
        signed_by=verified_market.signed_by,
        problems=tuple(problems),
    )


def _checked(
    directory: Path, kind: MarketFileKind, keys: list[PublicKey], problems: list[Problem]
) -> MarketIndex | RevocationList | None:
    try:
        _, verified = _read_refusing_skipped_entries(directory, kind, keys)
        return cast(MarketIndex | RevocationList, verified.document)
    except MarketFileError as error:
        problems.extend(_file_problems(kind, error))
    except MarketFolderError as error:
        problems.append(Problem(MARKET_FILES[kind].name, str(error)))
    return None


def _revocations_sequence_problems(
    index: MarketIndex, revocations: RevocationList
) -> list[Problem]:
    if revocations.rolled_back_for(index):
        return [Problem("index.revocations_sequence", _older_revocations(index, revocations))]
    if index.revocations_sequence < revocations.sequence:
        return [
            Problem(
                "index.revocations_sequence",
                f"is {index.revocations_sequence}, but revocations.json is sequence "
                f"{revocations.sequence}: the index was signed before the current revocations. "
                "Publish an index that names the current revocations.json",
            )
        ]
    return []


def _older_revocations(index: MarketIndex, revocations: RevocationList) -> str:
    return (
        f"index.json names revocations sequence {index.revocations_sequence}, but "
        f"revocations.json is sequence {revocations.sequence}: EpicStaff refuses this "
        "revocations.json as rolled back. Copy in the revocations.json the index names"
    )


def _image_problems(directory: Path, plugin: IndexPlugin) -> list[Problem]:
    named: list[tuple[MediaKind, MediaReference]] = [
        *((("icon", plugin.icon),) if plugin.icon is not None else ()),
        *(("screenshot", screenshot) for screenshot in plugin.screenshots),
    ]
    problems = []
    for kind, reference in named:
        path = directory / reference.path
        if path.is_symlink() or not path.is_file():
            problems.append(Problem(reference.path, "is missing or not a regular file"))
            continue
        size = path.stat().st_size
        if size != reference.size:
            # Not read: the index caps `size`, not the file.
            problems.append(
                Problem(reference.path, f"is {size} bytes, but the index lists {reference.size}")
            )
        elif problem := media_problem(kind, reference, path.read_bytes()):
            problems.append(Problem(reference.path, problem))
    return problems


def _package_problems(
    directory: Path,
    plugin_id: str,
    version: str,
    reference: PackageReference,
    keys: list[PublicKey],
) -> list[Problem]:
    loc = reference.path
    path = directory / reference.path
    if path.is_symlink() or not path.is_file():
        return [Problem(loc, "is missing or not a regular file")]
    sha256, size = _hash_file(path)
    if size != reference.size or sha256 != reference.sha256:
        return [Problem(loc, "does not match the sha256 and size the index lists")]
    try:
        package = read_package_file(path)
    except PackageProblemsError as error:
        return [Problem(f"{loc}:{problem.loc}", problem.message) for problem in error.problems]
    if (package.manifest.id, package.manifest.version) != (plugin_id, version):
        return [
            Problem(
                loc,
                f"holds {package.manifest.id} {package.manifest.version}, "
                f"but the index lists it as {plugin_id} {version}",
            )
        ]
    trusted = [TrustedKey(name=_MARKET_KEY_NAME, public_key=key) for key in keys]
    try:
        verdict = evaluate_package_signature(
            package.contents, plugin_id, version, package.signature, trusted
        )
    except (InvalidPackageSignatureError, SignatureFormatError) as error:
        return [Problem(loc, f"has an invalid signature: {error}")]
    if verdict.trust != "trusted":
        return [Problem(loc, "is not signed with a market key")]
    return []


def _file_problems(kind: MarketFileKind, error: MarketFileError) -> tuple[Problem, ...]:
    if error.problems:
        return error.problems
    market_file = MARKET_FILES[kind]
    loc = market_file.name if error.code == "invalid" else market_file.signature_name
    return (Problem(loc, error.message),)


@dataclass(frozen=True)
class _PublishedFolder:
    """The index and the revocations a folder holds, each as read and as its raw document.

    A publication edits the raw documents rather than rebuilding them from the models, so
    fields this SDK does not know (written by hand or by a newer tool) survive.
    """

    index_document: dict[str, Any]
    index: MarketIndex
    revocations_document: dict[str, Any]
    revocations: RevocationList


def _read_for_publishing(
    directory: Path, secret_key: SecretKey, valid_for_days: int
) -> _PublishedFolder:
    """Read the folder a publication will change: the index and the revocations.

    Raises:
        MarketFolderError: `valid_for_days` is out of range, `directory` is not a market,
            `secret_key` is not one of its active signing keys, or the index names a newer
            `revocations.json` than the folder holds.
        MarketFileError: A market file does not verify, or lists an entry this SDK cannot read.
    """
    if not 1 <= valid_for_days <= MAX_VALID_FOR_DAYS:
        raise MarketFolderError(f"valid_for_days must be 1 to {MAX_VALID_FOR_DAYS}")
    market = _read_own_market(directory, secret_key.public_key)
    keys = _listed_keys(market)
    index_raw, verified_index = _read_refusing_skipped_entries(directory, "index", keys)
    revocations_raw, verified_revocations = _read_refusing_skipped_entries(
        directory, "revocations", keys
    )
    index, revocations = verified_index.document, verified_revocations.document
    if revocations.rolled_back_for(index):
        # Publishing under this index would publish a pair EpicStaff refuses.
        raise MarketFolderError(_older_revocations(index, revocations))
    return _PublishedFolder(
        index_document=load_json_object(index_raw, "index", INDEX_FILE_NAME),
        index=index,
        revocations_document=load_json_object(
            revocations_raw, "revocations", REVOCATIONS_FILE_NAME
        ),
        revocations=revocations,
    )


def _read_own_market(directory: Path, public_key: PublicKey) -> MarketDocument:
    raw, signature = _read_pair(directory, "market")
    market = read_market_self_signed(raw, signature).document
    if market.active_key(public_key.display_id) != public_key:
        raise MarketFolderError(
            f"key {public_key.display_id} is not an active signing key of this market"
        )
    return market


def _read_refusing_skipped_entries(
    directory: Path, kind: MarketFileKind, keys: Iterable[PublicKey]
) -> tuple[bytes, Verified[Any]]:
    """Read a market file as EpicStaff does, refusing an index entry or an image reference
    EpicStaff would leave out.

    A market checks what it publishes against the SDK it builds with: an entry that SDK cannot
    read would be missing for every deployment of the same EpicStaff version.
    """
    raw, signature = _read_pair(directory, kind)
    verified = read_market_file(kind, raw, signature, keys)
    if verified.skipped_entry_count:
        problems = [problem for entry in verified.skipped_entries for problem in entry.problems]
        unlisted = verified.skipped_entry_count - len(verified.skipped_entries)
        if unlisted:
            problems.append(Problem(kind, f"and {unlisted} more entries this SDK cannot read"))
        raise MarketFileError(
            "invalid",
            f"{MARKET_FILES[kind].name} lists {verified.skipped_entry_count} entries this SDK "
            "cannot read.",
            problems,
        )
    if verified.dropped_image_count:
        # EpicStaff would list those plugins without the images; a market publishes none such.
        # The strict read locates each one.
        validate_market_document(kind, raw)
        raise AssertionError("the strict read refuses every image reference a reader drops")
    return raw, verified


def _read_pair(directory: Path, kind: MarketFileKind) -> tuple[bytes, bytes]:
    market_file = MARKET_FILES[kind]
    try:
        raw = (directory / market_file.name).read_bytes()
        signature = (directory / market_file.signature_name).read_bytes()
    except FileNotFoundError as error:
        raise MarketFolderError(
            f"{directory} is not a market folder: {Path(error.filename).name} is missing"
        ) from None
    return raw, signature


def _listed_keys(market: MarketDocument) -> list[PublicKey]:
    # A retiring key still verifies what it signed before the new key took over.
    return [key.parsed_public_key for key in market.signing_keys]


def _entry(index: dict[str, Any], plugin_id: str) -> dict[str, Any] | None:
    return next((plugin for plugin in index["plugins"] if plugin["id"] == plugin_id), None)


def _updated_index(
    index: dict[str, Any],
    revocations: RevocationList,
    manifest: PluginManifest,
    options: ListingOptions,
    package_path: str,
    sha256: str,
    size: int,
    now: datetime,
    *,
    refresh_description: bool,
) -> dict[str, Any]:
    """Return a copy of `index` with the version listed, validated against the protocol.

    When the version is the plugin's newest, its name and publisher are taken from `manifest`,
    and so is its description when `refresh_description` says the listed one came from a
    manifest. An entry without a description takes the manifest's.

    The raw document is edited rather than rebuilt from the models, so fields this SDK does not
    know (written by hand or by a newer tool) survive.
    """
    updated = json.loads(json.dumps(index))
    version = {
        "version": manifest.version,
        "channel": options.channel,
        "released_at": format_timestamp(now),
        "package": {"path": package_path, "sha256": sha256, "size": size},
        **_present(source=_source(options)),
        "platform": manifest.platform.model_dump(mode="json"),
        "access": [declaration.model_dump(mode="json") for declaration in manifest.access],
        "user_permissions": [
            permission.model_dump(mode="json") for permission in manifest.user_permissions
        ],
        "outbound_hosts": [host.model_dump(mode="json") for host in manifest.outbound_hosts],
        **({"database": {}} if manifest.database is not None else {}),
        **_present(changelog=options.changelog),
    }
    entry = _entry(updated, manifest.id)
    if entry is None:
        entry = {"id": manifest.id, "versions": []}
        updated["plugins"].append(entry)
    # Taken out and put back last, so a plugin's own fields come before its versions.
    previous_versions = entry.pop("versions")
    newest = all(
        version_key(manifest.version) > version_key(existing["version"])
        for existing in previous_versions
    )
    if newest:
        entry["name"] = manifest.name
        if refresh_description:
            entry["description"] = manifest.description
        publisher = entry.setdefault("publisher", {})
        publisher["name"] = manifest.publisher.name
        if manifest.publisher.url is not None:
            publisher["url"] = manifest.publisher.url
        else:
            publisher.pop("url", None)
    entry.setdefault("description", manifest.description)
    entry["summary"] = (
        options.summary
        or entry.get("summary")
        or _shorten(manifest.description, MAX_SUMMARY_LENGTH)
    )
    if options.repository is not None:
        entry["repository"] = options.repository
    entry["versions"] = sorted(
        [*previous_versions, version], key=lambda item: version_key(item["version"]), reverse=True
    )
    _advance_index(updated, revocations.sequence, now, options.valid_for_days)
    validate_market_document("index", _serialise(updated))
    return updated


def _description_came_from_a_manifest(
    directory: Path, entry: dict[str, Any] | None, adding: str
) -> bool:
    """Whether the entry's description is its newest version's manifest description, so the
    manifest of `adding`, a newer version, may replace it; one set with `set_listing` differs
    from it and stays.

    True for an entry without a description. False when `adding` is not newer than every listed
    version (only the newest version's manifest counts), or when the newest listed package
    cannot be read: the description might be the market's own, so it is kept.
    """
    if entry is None or "description" not in entry:
        return True
    newest = max(entry["versions"], key=lambda version: version_key(version["version"]))
    if version_key(adding) <= version_key(newest["version"]):
        return False
    try:
        package = read_package_file(directory / newest["package"]["path"], ignore_signature=True)
    except (OSError, PackageProblemsError):
        return False
    return bool(entry["description"] == package.manifest.description)


def _advance_index(
    index: dict[str, Any], revocations_sequence: int, now: datetime, valid_for_days: int
) -> None:
    """Make `index` the next publication, published with revocations `revocations_sequence`."""
    index["sequence"] += 1
    index["revocations_sequence"] = revocations_sequence
    index["generated_at"] = format_timestamp(now)
    index["expires_at"] = format_timestamp(now + timedelta(days=valid_for_days))


def _source(options: ListingOptions) -> dict[str, str] | None:
    if options.commit is None:
        if options.tag is not None:
            raise MarketFolderError("a tag needs the commit it names")
        return None
    if options.repository is None:
        raise MarketFolderError("a commit needs the repository it is in")
    return {
        "repository": options.repository,
        "commit": options.commit,
        **_present(tag=options.tag),
    }


def _shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[: limit - len(_ELLIPSIS)]
    if " " in cut:
        cut = cut[: cut.rindex(" ")]
    return cut.rstrip(" ,.;:") + _ELLIPSIS


def _present(**values: Any) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value is not None}


def _serialise(document: dict[str, Any]) -> bytes:
    return (json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _signed(
    kind: MarketFileKind, document: dict[str, Any], secret_key: SecretKey
) -> dict[str, bytes]:
    raw = _serialise(document)
    market_file = MARKET_FILES[kind]
    return {
        market_file.name: raw,
        market_file.signature_name: sign_market_file(kind, raw, secret_key).encode("utf-8"),
    }


def _signed_publication(
    secret_key: SecretKey, index: dict[str, Any], revocations: dict[str, Any] | None = None
) -> dict[str, bytes]:
    """Sign a publication: `index.json`, and `revocations.json` when it changed, that one first.

    The only place `revocations.json` is signed: a new one is signed only with an index that
    names its sequence (`_advance_index`), so a publication cannot leave the index naming an
    older list, which would let an old list be served next to it. `_replace_all` writes the
    files in this order, so a reader that sees the new index also sees the list it names.

    Raises:
        ValueError: `index` does not name `revocations`' sequence.
    """
    files: dict[str, bytes] = {}
    if revocations is not None:
        if index["revocations_sequence"] != revocations["sequence"]:
            raise ValueError(
                f"the index names revocations sequence {index['revocations_sequence']}, but it is "
                f"published with sequence {revocations['sequence']}"
            )
        files.update(_signed("revocations", revocations, secret_key))
    files.update(_signed("index", index, secret_key))
    return files


def _replace_all(directory: Path, files: dict[str, bytes]) -> None:
    """Stage every file next to its target, then move each over its target."""
    staged: dict[Path, Path] = {}
    try:
        for name, data in files.items():
            temporary = directory / f".{name}.{secrets.token_hex(4)}.tmp"
            temporary.write_bytes(data)
            staged[temporary] = directory / name
        # In the order given, except that signatures go last: until it is replaced, the old one
        # fails on the new file, and a reader refuses the pair rather than trusting a
        # half-written publication.
        for temporary, target in sorted(
            staged.items(), key=lambda item: item[1].suffix == ".minisig"
        ):
            os.replace(temporary, target)
    finally:
        for temporary in staged:
            temporary.unlink(missing_ok=True)


@contextmanager
def _created_directories(directory: Path) -> Iterator[list[Path]]:
    """Make `directory` and its missing parents; remove the ones made here unless the caller
    empties the yielded list to keep them."""
    created: list[Path] = []
    missing = directory
    while not missing.exists():
        created.append(missing)
        missing = missing.parent
    directory.mkdir(parents=True, exist_ok=True)
    try:
        yield created
    finally:
        for path in created:
            # Only an empty directory goes; one something else wrote into meanwhile stays.
            with suppress(OSError):
                path.rmdir()


def _hash_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(_HASH_CHUNK_BYTES):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)
