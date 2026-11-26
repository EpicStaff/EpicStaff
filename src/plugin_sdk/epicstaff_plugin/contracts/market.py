"""Market protocol version 1: the signed static files a plugin market publishes.

A market is a folder of static files served over HTTPS, a bucket or a copied bundle:

    market.json       + market.json.minisig        who the market is and its signing keys
    index.json        + index.json.minisig         the plugins it lists, with every version
    revocations.json  + revocations.json.minisig   versions it pulled back
    packages/<plugin id>/<version>.esplugin        the packages, signed with the market's key

These models are the one definition of the three JSON files. EpicStaff reads a market with them
(through `epicstaff_plugin.market_signing`), `epicstaff-plugin market` writes and checks a market
folder with them, and `docs/plugins/reference/market/*.schema.json` are generated from them.

Every top-level and entry model ignores fields it does not know, so an older EpicStaff keeps
reading a newer market that only added optional fields. A `protocol` other than 1 is refused.
The parts copied from a plugin's manifest (`platform`, `access`, `user_permissions`,
`outbound_hosts`, `database`) are the manifest's own models and follow its rules.

Those rules are not loosened for an older reader: a plugin or version entry of `index.json` made
for a newer EpicStaff (`hook_api: 2`, a new field in an `access` item) is either read in full or
left out, never read in part, so nobody is shown less than the plugin asks for. EpicStaff leaves
such an entry out and reports it as a `SkippedIndexEntry`; a market's own tools refuse it.
Images are the exception: an icon or screenshot reference a reader cannot use (a newer format, a
larger cap) is left out of the plugin, which stays listed, since an image says nothing about what
the plugin may do. These models stay strict, for a market's own tools; the lenient reading is in
`epicstaff_plugin.market_signing`.
"""

import json
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePosixPath
from types import MappingProxyType
from typing import Annotated, Any, Literal, get_args

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    Strict,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic.types import AwareDatetime
from pydantic_core import PydanticCustomError

from epicstaff_plugin.contracts.manifest import (
    ACTIONS,
    JSON_SCHEMA_DIALECT,
    MAX_OUTBOUND_HOSTS,
    AccessDeclaration,
    Database,
    HttpsUrl,
    Identifier,
    LongText,
    OutboundHost,
    Platform,
    Reason,
    ShortText,
    UserPermission,
    Version,
    plain_text,
)
from epicstaff_plugin.contracts.versions import version_key
from epicstaff_plugin.package_layout import MAX_ICON_BYTES, MAX_SIGNATURE_BYTES
from epicstaff_plugin.paths import path_problem
from epicstaff_plugin.problems import Problem
from epicstaff_plugin.signing import PublicKey, SignatureFormatError

MARKET_PROTOCOL_VERSION = 1

MarketFileKind = Literal["market", "index", "revocations"]
MARKET_FILE_KINDS: tuple[MarketFileKind, ...] = get_args(MarketFileKind)

MARKET_FILE_NAME = "market.json"
INDEX_FILE_NAME = "index.json"
REVOCATIONS_FILE_NAME = "revocations.json"
SIGNATURE_SUFFIX = ".minisig"
PACKAGES_DIRECTORY = "packages/"

# Shared by the producer and the consumer: a market never writes a larger file, and EpicStaff
# stops reading one as soon as it passes the cap.
MAX_MARKET_FILE_BYTES = 64 * 1024
MAX_INDEX_FILE_BYTES = 16 * 1024 * 1024
MAX_REVOCATIONS_FILE_BYTES = 1024 * 1024
MAX_MARKET_SIGNATURE_BYTES = MAX_SIGNATURE_BYTES

MAX_SIGNING_KEYS = 8
MAX_SUMMARY_LENGTH = 160
MAX_DESCRIPTION_LENGTH = 20_000
MAX_CHANGELOG_LENGTH = 20_000
MAX_DATA_DISCLOSURE_LENGTH = 5_000
MAX_CONTACT_LENGTH = 254
MAX_CATEGORIES = 5
MAX_TAGS = 20
MAX_SCREENSHOTS = 10
# Images are never decoded by EpicStaff or the SDK; these caps bound what a sync downloads and
# stores. The icon cap is a package icon's.
MAX_MARKET_ICON_BYTES = MAX_ICON_BYTES
MAX_SCREENSHOT_BYTES = 1024 * 1024
MAX_TAG_NAME_LENGTH = 255
# Every list a reader validates is capped, so a list of a million items costs one `too_long`
# problem rather than a million. The parts copied from a manifest take the manifest's caps where
# it has them: `outbound_hosts` its own, `user_permissions` one per action. The manifest does not
# cap `access` (one declaration per resource type); this cap is far above EpicStaff's catalog,
# and `epicstaff-plugin market add` refuses a manifest above it.
MAX_ACCESS_DECLARATIONS = 100
MAX_USER_PERMISSIONS = len(ACTIONS)
MAX_REVOCATIONS = 10_000
MAX_REVOKED_VERSIONS = 1_000
# Sequences and sizes fit a signed 64-bit database column.
MAX_SEQUENCE = 2**63 - 1

KEY_ID_PATTERN = r"^[0-9A-F]{16}$"
# base64 of "Ed" | key id (8 bytes) | Ed25519 key (32 bytes): always "RW" and 54 more characters.
PUBLIC_KEY_PATTERN = r"^RW[A-Za-z0-9+/]{54}$"
SHA256_PATTERN = r"^[0-9a-f]{64}$"
# A git object id: SHA-1 or SHA-256, lower case.
COMMIT_PATTERN = r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$"
SLUG_PATTERN = r"^[a-z0-9][a-z0-9-]{0,31}$"
# A path relative to the market's base URL: segments of URL-safe characters only, so joining it
# to the base URL can neither leave the market (no '..', no scheme, no leading '/') nor carry a
# query, a fragment or a percent escape. '+' appears in SemVer build metadata.
MARKET_PATH_PATTERN = r"^[A-Za-z0-9._~+-]+(?:/[A-Za-z0-9._~+-]+)*$"
MARKET_PATH_PROBLEM = (
    "must be a relative path of '/'-separated segments of letters, digits, '.', '_', '~', '+' "
    "and '-', without a '.' or '..' segment"
)
# RFC 3339 with a time zone. pydantic alone would also take a bare date or a Unix time.
TIMESTAMP_PATTERN = (
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?"
    r"(?:Z|[+-][0-9]{2}:[0-9]{2})$"
)

SigningKeyStatus = Literal["active", "retiring"]
MarketAccess = Literal["public", "token"]
MARKET_ACCESS_VALUES: tuple[str, ...] = get_args(MarketAccess)
Channel = Literal["stable", "beta"]
CHANNELS: tuple[str, ...] = get_args(Channel)
ReviewMode = Literal["automatic", "human"]
SourceVisibility = Literal["public", "private"]
SOURCE_VISIBILITIES: tuple[str, ...] = get_args(SourceVisibility)
BuildOrigin = Literal["market", "developer"]
BUILD_ORIGINS: tuple[BuildOrigin, ...] = get_args(BuildOrigin)
ALL_VERSIONS = "*"
MediaKind = Literal["icon", "screenshot"]


@dataclass(frozen=True)
class MarketFile:
    """One of the three signed JSON files of a market."""

    kind: MarketFileKind
    name: str
    max_bytes: int

    @property
    def signature_name(self) -> str:
        return self.name + SIGNATURE_SUFFIX

    @property
    def schema_file_name(self) -> str:
        return f"{self.kind}.schema.json"


@dataclass(frozen=True)
class MediaKindRules:
    """What an image of one kind may be: its formats, by file extension, and its caps."""

    kind: MediaKind
    media_types: Mapping[str, str]
    """The media type of each allowed file extension (lower case, with the dot)."""
    max_bytes: int
    max_count: int

    @property
    def extensions(self) -> tuple[str, ...]:
        return tuple(self.media_types)

    def media_type_of(self, path: str) -> str | None:
        """Return the media type of `path` by its extension, or None if this kind refuses it."""
        return self.media_types.get(PurePosixPath(path).suffix)


MEDIA_KINDS: Mapping[MediaKind, MediaKindRules] = MappingProxyType(
    {
        "icon": MediaKindRules(
            "icon",
            MappingProxyType({".png": "image/png", ".svg": "image/svg+xml"}),
            MAX_MARKET_ICON_BYTES,
            1,
        ),
        "screenshot": MediaKindRules(
            "screenshot",
            MappingProxyType(
                {
                    ".png": "image/png",
                    ".jpg": "image/jpeg",
                    ".jpeg": "image/jpeg",
                    ".webp": "image/webp",
                }
            ),
            MAX_SCREENSHOT_BYTES,
            MAX_SCREENSHOTS,
        ),
    }
)
"""The rules of each kind of image a plugin entry names. A fixed table, read by the index models,
`epicstaff_plugin.market_media` (the bytes) and the market folder tools."""


MARKET_FILES: Mapping[MarketFileKind, MarketFile] = MappingProxyType(
    {
        "market": MarketFile("market", MARKET_FILE_NAME, MAX_MARKET_FILE_BYTES),
        "index": MarketFile("index", INDEX_FILE_NAME, MAX_INDEX_FILE_BYTES),
        "revocations": MarketFile("revocations", REVOCATIONS_FILE_NAME, MAX_REVOCATIONS_FILE_BYTES),
    }
)
"""The files of a market by kind: their names, signature names and size caps."""


def _rule_error(code: str, message: str, **context: Any) -> PydanticCustomError:
    return PydanticCustomError(code, message, context or None)


def _market_path(path: str) -> str:
    # `path_problem` refuses '.' and '..' segments, a leading '/', and empty segments.
    if not re.fullmatch(MARKET_PATH_PATTERN, path) or path_problem(path) is not None:
        raise _rule_error("market_path", MARKET_PATH_PROBLEM)
    return path


def _markdown(value: str) -> str:
    # Markdown keeps its line breaks and tabs; every other control character is refused.
    if not value.strip():
        raise _rule_error("blank_text", "must not be blank")
    if any(
        unicodedata.category(character) == "Cc" and character not in "\n\t" for character in value
    ):
        raise _rule_error(
            "control_character", "must not contain control characters other than newline and tab"
        )
    return value


def _timestamp_text(value: Any) -> Any:
    if not isinstance(value, str) or not re.fullmatch(TIMESTAMP_PATTERN, value):
        raise _rule_error(
            "timestamp",
            "must be an RFC 3339 date and time with a time zone, such as 2026-01-31T12:00:00Z",
        )
    return value


def _not_a_boolean(value: Any) -> Any:
    # pydantic matches `true` to `Literal[1]`, even in strict mode, since True == 1 in Python.
    # JSON keeps booleans apart from numbers, and so does the published schema's `const`.
    if isinstance(value, bool):
        raise _rule_error("literal_error", f"Input should be {MARKET_PROTOCOL_VERSION}")
    return value


def _unique(values: list[Any], what: str) -> None:
    seen: set[Any] = set()
    for value in values:
        if value in seen:
            raise _rule_error(
                "duplicate", "lists {what} '{value}' more than once", what=what, value=value
            )
        seen.add(value)


def _markdown_text(max_length: int) -> Any:
    return Annotated[
        str, StringConstraints(min_length=1, max_length=max_length), AfterValidator(_markdown)
    ]


MarketPath = Annotated[
    str,
    StringConstraints(max_length=1024),
    AfterValidator(_market_path),
    Field(json_schema_extra={"pattern": MARKET_PATH_PATTERN}),
]
Timestamp = Annotated[
    AwareDatetime,
    Strict(False),
    BeforeValidator(_timestamp_text),
    Field(json_schema_extra={"pattern": TIMESTAMP_PATTERN}),
]
ProtocolNumber = Annotated[Literal[1], BeforeValidator(_not_a_boolean)]
"""The `protocol` of each market file: 1, the number itself (not `true`)."""
Sha256 = Annotated[str, StringConstraints(pattern=SHA256_PATTERN)]
Sequence = Annotated[int, Field(ge=1, le=MAX_SEQUENCE)]
Summary = Annotated[
    str, StringConstraints(min_length=1, max_length=MAX_SUMMARY_LENGTH), AfterValidator(plain_text)
]
Contact = Annotated[
    str, StringConstraints(min_length=1, max_length=MAX_CONTACT_LENGTH), AfterValidator(plain_text)
]
Slug = Annotated[str, StringConstraints(pattern=SLUG_PATTERN)]
Description = _markdown_text(MAX_DESCRIPTION_LENGTH)
Changelog = _markdown_text(MAX_CHANGELOG_LENGTH)
DataDisclosure = _markdown_text(MAX_DATA_DISCLOSURE_LENGTH)


class _MarketPart(BaseModel):
    # `extra="ignore"`: a newer market may add optional fields; this one reads on without them.
    model_config = ConfigDict(extra="ignore", strict=True, frozen=True)


class MarketSigningKey(_MarketPart):
    """A key the market signs its files and packages with."""

    key_id: Annotated[
        str,
        StringConstraints(pattern=KEY_ID_PATTERN),
        Field(description="16 hexadecimal digits, as minisign shows them."),
    ]
    public_key: Annotated[
        str,
        StringConstraints(pattern=PUBLIC_KEY_PATTERN),
        Field(description="The minisign public key in its one-line form."),
    ]
    status: SigningKeyStatus = Field(
        description=(
            "`active`: the market's current key; during a rotation it takes over signing when the "
            "rotation finishes. `retiring`: the key being replaced; it keeps signing until the "
            "rotation finishes, then leaves market.json."
        )
    )

    @model_validator(mode="after")
    def _key_id_is_the_key_s(self) -> "MarketSigningKey":
        if self.parsed_public_key.display_id != self.key_id:
            raise _rule_error("key_id_mismatch", "key_id is not the id of public_key")
        return self

    @property
    def parsed_public_key(self) -> PublicKey:
        try:
            return PublicKey.from_text(self.public_key)
        except SignatureFormatError as error:
            raise _rule_error("public_key", "public_key {problem}", problem=str(error)) from None


class MarketDocument(_MarketPart):
    """`market.json`: who the market is and which keys sign it."""

    model_config = ConfigDict(title="EpicStaff market, protocol 1")

    protocol: ProtocolNumber
    name: ShortText
    description: LongText | None = None
    homepage: HttpsUrl | None = None
    contact: Contact | None = Field(
        default=None,
        description="Where to reach the market's operator: an e-mail address or a URL.",
    )
    access: MarketAccess = Field(
        default="public",
        description=(
            "`token`: every request for market.json, index.json, revocations.json, their "
            "signatures and packages needs `Authorization: Bearer <token>`; images may be served "
            "without it."
        ),
    )
    signing_keys: Annotated[
        list[MarketSigningKey], Field(min_length=1, max_length=MAX_SIGNING_KEYS)
    ]

    @field_validator("signing_keys")
    @classmethod
    def _distinct_keys_and_one_active(cls, keys: list[MarketSigningKey]) -> list[MarketSigningKey]:
        _unique([key.key_id for key in keys], "key id")
        if not any(key.status == "active" for key in keys):
            raise _rule_error("active_key_required", "must list at least one active key")
        return keys

    @property
    def rotating(self) -> bool:
        """Whether the market is rotating its key: it lists a `retiring` key."""
        return any(key.status == "retiring" for key in self.signing_keys)

    def listed_key(self, public_key: PublicKey) -> MarketSigningKey | None:
        """Return the entry that lists `public_key`, in any status, if one does.

        Compared by the whole key, not by its id alone: key ids are random, so another key may
        share a listed key's id.
        """
        return next(
            (
                key
                for key in self.signing_keys
                if key.key_id == public_key.display_id and key.parsed_public_key == public_key
            ),
            None,
        )

    def active_key(self, key_id: str) -> PublicKey | None:
        """Return the active signing key with this key id (as minisign shows it), if listed."""
        return next(
            (
                key.parsed_public_key
                for key in self.signing_keys
                if key.key_id == key_id and key.status == "active"
            ),
            None,
        )


class IndexPublisher(_MarketPart):
    """Who publishes a plugin, as the market shows it."""

    name: ShortText
    url: HttpsUrl | None = None
    git_account: ShortText | None = None


class PackageReference(_MarketPart):
    """Where a version's package is, and what its bytes must hash to."""

    path: MarketPath
    sha256: Sha256
    size: Annotated[int, Field(ge=1, le=MAX_SEQUENCE)]


class MediaReference(_MarketPart):
    """An image of a plugin: where it is in the market, and what its bytes must hash to.

    Its kind is the field that names it, `icon` or `screenshots`, and that kind's rules limit the
    file extension of `path` and `size`. EpicStaff downloads the image when it syncs the index
    and uses it only if its bytes are exactly `size`, hash to `sha256` and are in that format.
    """

    path: MarketPath
    sha256: Sha256
    size: Annotated[int, Field(ge=1, le=MAX_SEQUENCE)]
    caption: Summary | None = Field(
        default=None, description="Shown with a screenshot; not shown for the icon."
    )


def _media_of_kind(kind: MediaKind) -> Any:
    rules = MEDIA_KINDS[kind]

    def check(reference: MediaReference) -> MediaReference:
        if rules.media_type_of(reference.path) is None:
            raise _rule_error(
                "media_format",
                "path must end in {extensions} for a {kind}",
                extensions=", ".join(rules.extensions),
                kind=kind,
            )
        if reference.size > rules.max_bytes:
            raise _rule_error(
                "media_too_large",
                "size must be at most {max_bytes} bytes for a {kind}",
                max_bytes=rules.max_bytes,
                kind=kind,
            )
        return reference

    return Annotated[MediaReference, AfterValidator(check)]


IconReference = _media_of_kind("icon")
ScreenshotReference = _media_of_kind("screenshot")


class VersionSource(_MarketPart):
    """The commit a version was built from."""

    repository: HttpsUrl
    commit: Annotated[str, StringConstraints(pattern=COMMIT_PATTERN)]
    tag: (
        Annotated[
            str,
            StringConstraints(min_length=1, max_length=MAX_TAG_NAME_LENGTH),
            AfterValidator(plain_text),
        ]
        | None
    ) = None
    tag_signed_by: ShortText | None = None
    visibility: SourceVisibility | None = Field(
        default=None,
        # Absent means unknown, so a dump leaves it out rather than writing `null`.
        exclude_if=lambda visibility: visibility is None,
        description=(
            "What the Git host reported when the market built the version: `public`, anyone "
            "can read the repository; `private`, the source cannot be checked by a reader of the "
            "index, who trusts the market's review instead. Absent: unknown."
        ),
    )


class DeclaredSource(_MarketPart):
    """The repository and commit a developer says they built an uploaded package from.

    Nobody checked it: the market never fetches it, and a reader shows it as declared by the
    developer, not verified. It is never a version's `source`, which older readers show as the
    source the package was built from.
    """

    repository: HttpsUrl
    commit: Annotated[str, StringConstraints(pattern=COMMIT_PATTERN)]


def _declared_source_by_builder(schema: dict[str, Any]) -> None:
    """Check `declared_source` as the model does: its shape with the developer, absent (or
    `null`) with the market, and nothing with a builder this protocol does not know, since
    `IndexVersion` reads such a `build` as not stated."""
    declared_source = schema["properties"].pop("declared_source")
    schema["allOf"] = [
        {
            "if": {"properties": {"by": {"const": "developer"}}},
            "then": {"properties": {"declared_source": declared_source}},
        },
        {
            "if": {"properties": {"by": {"const": "market"}}},
            "then": {"properties": {"declared_source": {"type": "null"}}},
        },
    ]


def _any_builder_name(schema: dict[str, Any]) -> None:
    # The schema takes any string, as a reader does; the known ones are in the description.
    schema.pop("enum", None)
    schema["type"] = "string"


class VersionBuild(_MarketPart):
    """Who built a version's package. Absent from a version: not stated."""

    model_config = ConfigDict(json_schema_extra=_declared_source_by_builder)

    by: BuildOrigin = Field(
        description=(
            "`market`: the market built the package from the version's `source`. `developer`: "
            "the developer built and uploaded it, and the market checked, reviewed and re-signed "
            "it; such a version has no `source`. A reader takes any other string as a builder a "
            "later protocol added, and reads the version as if `build` were absent."
        ),
        json_schema_extra=_any_builder_name,
    )
    declared_source: DeclaredSource | None = Field(
        default=None,
        exclude_if=lambda declared: declared is None,
        description=(
            "Only with `by: developer`: the repository and commit the developer says the package "
            "was built from. Declared by the developer, not verified."
        ),
    )

    @model_validator(mode="after")
    def _declared_only_by_the_developer(self) -> "VersionBuild":
        if self.declared_source is not None and self.by != "developer":
            raise _rule_error(
                "declared_source_needs_developer",
                "declared_source is allowed only when the developer built the package",
            )
        return self


# A version the developer built has no `source`: older readers would show a declared repository
# there as the one it was built from. `null` is accepted as absent, as the model reads it.
_NO_SOURCE_WHEN_THE_DEVELOPER_BUILT: dict[str, Any] = {
    "if": {
        "properties": {
            "build": {
                "type": "object",
                "properties": {"by": {"const": "developer"}},
                "required": ["by"],
            }
        },
        "required": ["build"],
    },
    "then": {"properties": {"source": {"type": "null"}}},
}


class Deprecation(_MarketPart):
    """Why a version should no longer be installed."""

    message: Reason


class Review(_MarketPart):
    """How the market reviewed a version."""

    mode: ReviewMode
    reviewed_at: Timestamp


class Checks(_MarketPart):
    """The outcome of the market's automatic checks."""

    passed: bool


class IndexVersion(_MarketPart):
    """One published version of a plugin."""

    model_config = ConfigDict(json_schema_extra=_NO_SOURCE_WHEN_THE_DEVELOPER_BUILT)

    version: Version
    channel: Channel = "stable"
    released_at: Timestamp
    package: PackageReference
    source: VersionSource | None = None
    platform: Platform
    access: Annotated[list[AccessDeclaration], Field(max_length=MAX_ACCESS_DECLARATIONS)] = Field(
        default_factory=list
    )
    user_permissions: Annotated[
        list[UserPermission], Field(min_length=1, max_length=MAX_USER_PERMISSIONS)
    ]
    outbound_hosts: Annotated[list[OutboundHost], Field(max_length=MAX_OUTBOUND_HOSTS)] = Field(
        default_factory=list
    )
    database: Database | None = None
    changelog: Changelog | None = None
    deprecated: Deprecation | None = None
    review: Review | None = None
    checks: Checks | None = None
    build: VersionBuild | None = Field(
        default=None,
        description=(
            "Who built the package. Absent: not stated (a market built by hand may leave it out)."
        ),
    )

    @field_validator("build", mode="before")
    @classmethod
    def _unknown_builder_is_not_stated(cls, value: Any) -> Any:
        # A builder a later protocol adds must not make the version unreadable: it is read as
        # "not stated". A `by` that is not a string at all is still refused.
        if isinstance(value, dict):
            builder = value.get("by")
            if isinstance(builder, str) and builder not in BUILD_ORIGINS:
                return None
        return value

    @model_validator(mode="after")
    def _no_source_when_the_developer_built(self) -> "IndexVersion":
        if self.build is not None and self.build.by == "developer" and self.source is not None:
            raise _rule_error(
                "source_of_a_developer_build",
                "a version the developer built has no source; a repository they name is "
                "build.declared_source",
            )
        return self


class IndexPluginDetails(_MarketPart):
    """A plugin as the market shows it, without its versions.

    `IndexPlugin` is these fields and `versions`. A reader checks them on their own to tell a
    plugin whose own fields break a rule from one whose versions do.
    """

    id: Identifier
    name: ShortText
    summary: Summary = Field(description="One line for the store; shorter than the description.")
    description: Description | None = Field(default=None, description="Markdown.")
    publisher: IndexPublisher
    categories: Annotated[list[Slug], Field(max_length=MAX_CATEGORIES)] = Field(
        default_factory=list
    )
    tags: Annotated[list[Slug], Field(max_length=MAX_TAGS)] = Field(default_factory=list)
    icon: IconReference | None = Field(
        default=None, description="A PNG or SVG of at most 64 KiB; an SVG must be inert."
    )
    screenshots: Annotated[list[ScreenshotReference], Field(max_length=MAX_SCREENSHOTS)] = Field(
        default_factory=list,
        description="PNG, JPEG or WebP images of at most 1 MiB each, in the order shown.",
    )
    homepage: HttpsUrl | None = None
    support_url: HttpsUrl | None = None
    privacy_policy_url: HttpsUrl | None = None
    data_disclosure: DataDisclosure | None = Field(default=None, description="Markdown.")
    repository: HttpsUrl | None = None
    listed: bool = Field(default=True, description="`false` keeps the plugin out of the store.")

    @field_validator("categories", "tags")
    @classmethod
    def _distinct_slugs(cls, slugs: list[str]) -> list[str]:
        _unique(slugs, "name")
        return slugs


class IndexPlugin(IndexPluginDetails):
    """A plugin the market lists, with every version it publishes."""

    versions: Annotated[list[IndexVersion], Field(min_length=1)]

    @field_validator("versions")
    @classmethod
    def _distinct_versions(cls, versions: list[IndexVersion]) -> list[IndexVersion]:
        # Versions that differ only in build metadata are the same version.
        seen: set[Any] = set()
        for entry in versions:
            key = version_key(entry.version)
            if key in seen:
                raise _rule_error(
                    "duplicate_version",
                    "lists version '{version}' more than once (build metadata aside)",
                    version=entry.version,
                )
            seen.add(key)
        return versions

    def latest_version(self, channel: Channel = "stable") -> IndexVersion | None:
        """Return the highest version (SemVer order) published on `channel`, if any."""
        candidates = [entry for entry in self.versions if entry.channel == channel]
        return max(candidates, key=lambda entry: version_key(entry.version), default=None)

    def find_version(self, version: str) -> IndexVersion | None:
        """Return the published version that is `version`, build metadata aside, on any channel.

        `1.0.0+2` finds the entry listed as `1.0.0`, as the index never lists both. The entry is
        returned whatever its channel, so a caller that offers only stable versions checks
        `channel` itself. Anything that is not a SemVer 2.0 version finds nothing.
        """
        try:
            wanted = version_key(version)
        except ValueError:
            return None
        return next(
            (entry for entry in self.versions if version_key(entry.version) == wanted), None
        )


class MarketIndex(_MarketPart):
    """`index.json`: what the market offers."""

    model_config = ConfigDict(title="EpicStaff market index, protocol 1")

    protocol: ProtocolNumber
    market: ShortText = Field(description="The `name` of the market's market.json.")
    generated_at: Timestamp
    expires_at: Timestamp
    sequence: Sequence = Field(description="Grows with every publication; never goes down.")
    revocations_sequence: Sequence = Field(
        description=(
            "The `sequence` of the revocations.json the market had published when it signed this "
            "index. EpicStaff refuses a revocations.json with a lower sequence, so an older list "
            "cannot be served next to this index."
        )
    )
    plugins: list[IndexPlugin] = Field(default_factory=list)

    @field_validator("plugins")
    @classmethod
    def _distinct_plugins(cls, plugins: list[IndexPlugin]) -> list[IndexPlugin]:
        _unique([plugin.id for plugin in plugins], "plugin")
        return plugins

    @model_validator(mode="after")
    def _expires_after_generated(self) -> "MarketIndex":
        if self.expires_at <= self.generated_at:
            raise _rule_error("expires_before_generated", "expires_at must be after generated_at")
        return self


@dataclass(frozen=True)
class SkippedIndexEntry:
    """An entry of `index.json` this EpicStaff cannot read, and so left out of the index it reads.

    Either one version of a plugin that is still listed (`whole_plugin` False), or a whole plugin
    (`whole_plugin` True): a plugin whose own fields break a rule, or none of whose versions can
    be read. `problems` are located from the top of the file
    (`index.plugins[3].versions[1].platform.hook_api`).

    Everything here is printable. Plain text is a string of at most 255 characters without a
    control character or lone surrogate; in `problems`, such a character from the file is written
    out as `\\uXXXX`.
    """

    plugin_id: str | None
    """The entry's `id` when it is plain text, else None. For display only."""
    version: str | None
    """For one skipped version, its `version` when that is plain text, else None; None for a
    whole plugin. For display only: `whole_plugin` says what was skipped."""
    whole_plugin: bool
    """True when the plugin was left out with every version; False when one version was."""
    problems: tuple[Problem, ...]


class Revocation(_MarketPart):
    """Versions of a plugin the market pulled back."""

    plugin_id: Identifier
    versions: (
        Annotated[list[Version], Field(min_length=1, max_length=MAX_REVOKED_VERSIONS)]
        | Literal["*"]
    ) = Field(description="The versions pulled back, or `*` for every version.")
    reason: Reason
    revoked_at: Timestamp
    replacement_version: Version | None = None


class RevocationList(_MarketPart):
    """`revocations.json`: what the market pulled back."""

    model_config = ConfigDict(title="EpicStaff market revocations, protocol 1")

    protocol: ProtocolNumber
    market: ShortText = Field(
        description=(
            "The `name` of the market's market.json, so the list cannot be replayed onto another "
            "market signed with the same key."
        )
    )
    generated_at: Timestamp
    sequence: Sequence = Field(description="Grows with every publication; never goes down.")
    revocations: Annotated[list[Revocation], Field(max_length=MAX_REVOCATIONS)] = Field(
        default_factory=list
    )

    def rolled_back_for(self, index: MarketIndex) -> bool:
        """Whether this list is older than the one `index` was signed with.

        Such a list is an old copy served next to a current index, which would bring back a
        version the market revoked since; a reader refuses it (`market_rolled_back`). A newer
        list is not: a market publishes revocations.json before the index that names it.
        """
        return self.sequence < index.revocations_sequence


MarketModel = MarketDocument | MarketIndex | RevocationList

MARKET_MODELS: Mapping[MarketFileKind, type[MarketModel]] = MappingProxyType(
    {"market": MarketDocument, "index": MarketIndex, "revocations": RevocationList}
)


def format_timestamp(moment: datetime) -> str:
    """Return `moment` in the form the market files use: UTC, whole seconds, `Z`."""
    if moment.tzinfo is None:
        raise ValueError("the timestamp needs a time zone")
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def market_json_schemas() -> dict[MarketFileKind, dict[str, Any]]:
    """Return the JSON Schema of each market file, as published in the plugin documentation."""
    return {
        kind: {"$schema": JSON_SCHEMA_DIALECT, **model.model_json_schema()}
        for kind, model in MARKET_MODELS.items()
    }


def render_market_json_schemas() -> dict[str, str]:
    """Return the exact text of each `<kind>.schema.json`, keyed by that file name."""
    return {
        MARKET_FILES[kind].schema_file_name: json.dumps(schema, indent=2, ensure_ascii=False) + "\n"
        for kind, schema in market_json_schemas().items()
    }
