"""Signatures on a market's JSON files, and the one way to read such a file.

Each of `market.json`, `index.json` and `revocations.json` has a minisign signature next to it
(`<file>.minisig`, pre-hashed Ed25519, the format of `epicstaff_plugin.signing`). Its signed
trusted comment ties the signature to the file's kind and, for the files that change with every
publication, to the file's sequence and SHA-256:

    market.json       market protocol=1
    index.json        index sequence=<n> sha256=<hex>
    revocations.json  revocations sequence=<n> sha256=<hex>

so a signature cannot be moved onto another kind of file or another publication.

Every file is signed with a key `market.json` lists, active or retiring, and `market.json`'s own
signer must be listed in the `market.json` it signs. A market rotating its key lists the old key
as `retiring`, still signing, and the new one as `active`; once the rotation finishes, the new key
signs and the old one leaves `market.json`. So a reader that trusts a key and reads a
`market.json` signed with it always ends up trusting a key that file lists.

`read_market_file` is the only check of these signatures; EpicStaff and `epicstaff-plugin market`
both use it. It verifies before it parses: the signature and its trusted comment are checked
against the raw bytes first, and only bytes signed by a trusted key are decoded as JSON. Rules that
need what was accepted before (a sequence that must not go down, pinned keys) are the caller's.

It reads `index.json` entry by entry, so one plugin or version made for a newer EpicStaff does not
stop an older one from reading the rest: such an entry is left out and reported in
`Verified.skipped_entries`. A market's own tools treat a skipped entry as a problem.

Images are the one part of an entry read in part: an icon or screenshot reference this EpicStaff
cannot use (a format it does not know, over its cap, not a reference) is left out of its plugin,
which stays listed, and counted in `Verified.dropped_image_count`. An image shows nothing about
what a plugin may do, so leaving one out hides nothing a SuperAdmin approves. The market's own
tools refuse such a reference.
"""

import hashlib
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Literal, cast, overload

from pydantic import BaseModel, TypeAdapter, ValidationError

from epicstaff_plugin.contracts.market import (
    MARKET_FILES,
    MARKET_MODELS,
    MARKET_PROTOCOL_VERSION,
    MAX_MARKET_SIGNATURE_BYTES,
    MAX_SCREENSHOTS,
    IconReference,
    IndexPlugin,
    IndexPluginDetails,
    IndexVersion,
    MarketDocument,
    MarketFileKind,
    MarketIndex,
    MarketModel,
    RevocationList,
    ScreenshotReference,
    SkippedIndexEntry,
)
from epicstaff_plugin.contracts.versions import version_key
from epicstaff_plugin.json_documents import load_json_object
from epicstaff_plugin.problems import PackageProblemsError, Problem, format_loc
from epicstaff_plugin.signing import (
    PublicKey,
    SecretKey,
    SignatureFile,
    SignatureFormatError,
    display_key_id,
    sign,
)

MARKET_SIGNATURE_COMMENT = "signature from epicstaff-plugin market"

MarketFileErrorCode = Literal["invalid", "signature_invalid", "unknown_key", "unsupported_protocol"]
"""Why a market file was refused:

- `invalid`: the file is too large, not a JSON object, or breaks a protocol rule; `problems`
  lists each rule, located under the file's kind (`index.plugins[0].summary`);
- `signature_invalid`: the signature file is malformed, does not verify, or its trusted comment
  does not name this file;
- `unknown_key`: the signature is by a key the caller does not trust (`key_id` names it);
- `unsupported_protocol`: the file is written for a market protocol other than the one this SDK
  reads (`MARKET_PROTOCOL_VERSION`): its `protocol` is another integer (`problems` names
  `<kind>.protocol`), or the signed trusted comment of `market.json` names another protocol. A
  newer reader may accept it. A `protocol` that is missing or not an integer is `invalid`.
"""

_SEQUENCE = r"(0|[1-9][0-9]{0,18})"
_SHA256 = r"([0-9a-f]{64})"
_MARKET_COMMENT = re.compile(r"^market protocol=(0|[1-9][0-9]*)$")
_SEQUENCED_COMMENT = {
    "index": re.compile(rf"^index sequence={_SEQUENCE} sha256={_SHA256}$"),
    "revocations": re.compile(rf"^revocations sequence={_SEQUENCE} sha256={_SHA256}$"),
}


# JSON can carry any character escaped, a NUL or a lone surrogate among them. PostgreSQL text
# and jsonb refuse both, and a person may be shown the text, so market text that leaves this
# module is either escaped (problems, messages) or dropped (`SkippedIndexEntry` names).
_UNPRINTABLE_CATEGORIES = frozenset({"Cc", "Cs"})
_MAX_REPORTED_TEXT_LENGTH = 255

# What a reader is told about a file that breaks rules is bounded, however many it breaks.
MAX_REFUSAL_PROBLEMS = 50
"""Problems a refused file lists; one more, `and <n> more`, counts the rest."""
MAX_PROBLEMS_PER_ENTRY = 10
"""Problems a `SkippedIndexEntry` lists; one more, `and <n> more`, counts the rest."""
MAX_DETAILED_SKIPPED_ENTRIES = 50
"""Skipped index entries `Verified.skipped_entries` details; `skipped_entry_count` counts all."""
MAX_SKIPPED_INDEX_ENTRIES = 1000
"""Index entries a reader leaves out before it refuses the whole index instead.

Each unreadable entry costs a validation, so an index made mostly of entries this EpicStaff
cannot read (or of junk) is refused early rather than read to the end; the deployment keeps its
last good copy. An unreadable version counts as soon as it is read, even when its plugin is
then left out whole, so one plugin with millions of versions is refused early too."""
_ICON_REFERENCE: TypeAdapter[Any] = TypeAdapter(IconReference)
_SCREENSHOT_REFERENCE: TypeAdapter[Any] = TypeAdapter(ScreenshotReference)
# Past this many errors, pydantic's `errors()` alone takes seconds and hundreds of megabytes; such
# an error is reported by its count.
_MAX_ERRORS_TO_LIST = 1000


def _is_unprintable(character: str) -> bool:
    return unicodedata.category(character) in _UNPRINTABLE_CATEGORIES


def _escape_unprintable(text: str) -> str:
    """Return `text` with each control character and lone surrogate written out as `\\uXXXX`."""
    if text.isprintable():
        # No Cc or Cs character: `isprintable` is False for every one of them.
        return text
    return "".join(
        f"\\u{ord(character):04x}" if _is_unprintable(character) else character
        for character in text
    )


def _printable_problems(problems: Iterable[Problem]) -> tuple[Problem, ...]:
    return tuple(
        Problem(
            _escape_unprintable(problem.loc), _escape_unprintable(problem.message), problem.code
        )
        for problem in problems
    )


class MarketFileError(Exception):
    """A market file that may not be used; `code` says why (`MarketFileErrorCode`).

    `message` and every problem are printable: a control character or lone surrogate from the
    file is written out as `\\uXXXX`.
    """

    def __init__(
        self,
        code: MarketFileErrorCode,
        message: str,
        problems: Iterable[Problem] = (),
        *,
        key_id: str | None = None,
    ):
        self.code = code
        self.message = _escape_unprintable(message)
        self.problems = _printable_problems(problems)
        self.key_id = key_id
        super().__init__(self.message)


@dataclass(frozen=True)
class Verified[DocumentT: MarketModel]:
    """A market file whose signature verified, and the document it holds."""

    document: DocumentT
    """For `index`, only the plugins this EpicStaff can read, each with only such versions."""
    signed_by: PublicKey
    sha256: str
    """SHA-256 of the file's bytes, lower-case hex."""
    skipped_entries: tuple[SkippedIndexEntry, ...] = ()
    """The first `MAX_DETAILED_SKIPPED_ENTRIES` `index` entries left out of `document`, in file
    order. Always empty for the others."""
    skipped_entry_count: int = 0
    """How many `index` entries were left out in all; `len(skipped_entries)` when that is no more
    than `MAX_DETAILED_SKIPPED_ENTRIES`. Always 0 for the others."""
    dropped_image_count: int = 0
    """How many icon and screenshot references of the plugins in `document` were left out because
    this EpicStaff cannot use them; their plugins are listed without them. Always 0 for the
    others."""


@dataclass(frozen=True)
class TrustedComment:
    """What a market file's trusted comment says. `sequence` and `sha256` are None for market.json."""

    kind: MarketFileKind
    sequence: int | None
    sha256: str | None


def market_trusted_comment() -> str:
    """Return the trusted comment of a `market.json` signature."""
    return f"market protocol={MARKET_PROTOCOL_VERSION}"


def index_trusted_comment(sequence: int, raw: bytes) -> str:
    """Return the trusted comment of an `index.json` signature over `raw`."""
    return f"index sequence={sequence} sha256={hashlib.sha256(raw).hexdigest()}"


def revocations_trusted_comment(sequence: int, raw: bytes) -> str:
    """Return the trusted comment of a `revocations.json` signature over `raw`."""
    return f"revocations sequence={sequence} sha256={hashlib.sha256(raw).hexdigest()}"


class _UnsupportedProtocolCommentError(ValueError):
    """A `market.json` trusted comment of the right form that names another market protocol."""

    def __init__(self, protocol: str):
        super().__init__(f"names market protocol {protocol}")
        self.protocol = protocol


def parse_trusted_comment(kind: MarketFileKind, comment: str) -> TrustedComment:
    """Read a market file's trusted comment.

    Raises:
        ValueError: The comment is not the form `kind` takes, or, for `market`, names a market
            protocol other than `MARKET_PROTOCOL_VERSION`.
    """
    if kind == "market":
        if comment == market_trusted_comment():
            return TrustedComment(kind=kind, sequence=None, sha256=None)
        match = _MARKET_COMMENT.fullmatch(comment)
        if match is not None:
            raise _UnsupportedProtocolCommentError(match.group(1))
        raise ValueError(f"is not {market_trusted_comment()!r}")
    match = _SEQUENCED_COMMENT[kind].fullmatch(comment)
    if match is None:
        raise ValueError(f"is not '{kind} sequence=<n> sha256=<hex>'")
    return TrustedComment(kind=kind, sequence=int(match.group(1)), sha256=match.group(2))


def validate_market_document(kind: MarketFileKind, raw: bytes) -> MarketModel:
    """Decode and validate the bytes of a market file, without looking at any signature.

    For a producer checking what it is about to sign, so every entry must be readable: an index
    entry `read_market_file` would skip is a problem here. A consumer reads with
    `read_market_file`.

    Raises:
        MarketFileError: `invalid`, with every problem located under `kind`; or
            `unsupported_protocol`, the document's `protocol` being another integer.
    """
    _check_size(kind, raw)
    document = _decoded(kind, raw)
    _check_protocol(kind, document)
    return _validated(kind, document)


_SUPPORTED = f"this reader supports protocol {MARKET_PROTOCOL_VERSION} only"
_MAX_SHOWN_PROTOCOL_DIGITS = 19


def _check_protocol(kind: MarketFileKind, document: dict[str, Any]) -> None:
    """Refuse a document whose `protocol` is an integer other than the one this SDK reads, before
    its other rules: those of another protocol are not this one's. A `protocol` that is missing
    or not an integer is left to validation, which reports it as `invalid`."""
    protocol = document.get("protocol")
    if isinstance(protocol, bool) or not isinstance(protocol, int):
        return
    if protocol != MARKET_PROTOCOL_VERSION:
        shown = _shown_protocol(protocol)
        raise MarketFileError(
            "unsupported_protocol",
            _unsupported_protocol_message(kind, shown),
            [
                Problem(
                    f"{kind}.protocol", f"is {shown or 'a number too large to show'}; {_SUPPORTED}"
                )
            ],
        )


def _shown_protocol(protocol: int | str) -> str | None:
    """`protocol` written out, or None past `_MAX_SHOWN_PROTOCOL_DIGITS` digits: a refusal stays
    short, and `str` of an integer over 4300 digits raises."""
    if isinstance(protocol, int):
        return str(protocol) if abs(protocol) < 10**_MAX_SHOWN_PROTOCOL_DIGITS else None
    return protocol if len(protocol) <= _MAX_SHOWN_PROTOCOL_DIGITS else None


def _unsupported_protocol_message(kind: MarketFileKind, shown: str | None) -> str:
    protocol = (
        f"market protocol {shown}"
        if shown is not None
        else "a market protocol number too large to show"
    )
    return f"{MARKET_FILES[kind].name} uses {protocol}; {_SUPPORTED}."


def _decoded(kind: MarketFileKind, raw: bytes) -> dict[str, Any]:
    name = MARKET_FILES[kind].name
    try:
        return load_json_object(raw, kind, name)
    except PackageProblemsError as error:
        raise MarketFileError("invalid", f"{name} is not valid JSON", error.problems) from None


def _validated(kind: MarketFileKind, document: dict[str, Any]) -> MarketModel:
    try:
        return MARKET_MODELS[kind].model_validate(document)
    except ValidationError as error:
        report = _ProblemReport(kind, MAX_REFUSAL_PROBLEMS)
        report.add_error(kind, error)
        raise _broken(kind, report) from None


def _broken(kind: MarketFileKind, report: "_ProblemReport") -> MarketFileError:
    return MarketFileError(
        "invalid",
        f"{MARKET_FILES[kind].name} breaks the market protocol. {report.total} problems found.",
        report.problems(),
    )


class _ProblemReport:
    """The first `limit` problems found at `location`, and how many there were in all.

    A signed file can still break a million rules (a list of a million wrong items, an object
    with a million unknown keys). pydantic counts them cheaply, but listing them costs seconds
    and hundreds of megabytes, so only the first few are ever turned into `Problem`s.
    """

    def __init__(self, location: str, limit: int):
        self._location = location
        self._limit = limit
        self._listed: list[Problem] = []
        self._accounted_for = 0
        self.total = 0

    def add(self, problem: Problem) -> None:
        self.total += 1
        if len(self._listed) < self._limit:
            self._listed.append(problem)
            self._accounted_for += 1

    def add_error(self, location: str, error: ValidationError) -> None:
        count = error.error_count()
        self.total += count
        room = self._limit - len(self._listed)
        if room <= 0:
            return
        if count > _MAX_ERRORS_TO_LIST:
            self._listed.append(Problem(location, f"breaks {count} rules, too many to list"))
        else:
            details = error.errors(include_url=False, include_context=False, include_input=False)
            # A field name in `loc` may be the file's own: an unknown key of a part that refuses
            # unknown keys.
            self._listed.extend(
                Problem(format_loc(location, detail["loc"]), detail["msg"])
                for detail in details[:room]
            )
            count = min(count, room)
        self._accounted_for += count

    def problems(self) -> tuple[Problem, ...]:
        more = self.total - self._accounted_for
        summary = [Problem(self._location, f"and {more} more")] if more > 0 else []
        return _printable_problems([*self._listed, *summary])


def _read_document(kind: MarketFileKind, raw: bytes) -> tuple[MarketModel, "_SkippedEntries"]:
    document = _decoded(kind, raw)
    _check_protocol(kind, document)
    if kind == "index":
        return _read_index(document)
    # market.json and revocations.json are read whole or refused. Leaving out a revocation would
    # hide it and keep a pulled-back version installable; leaving out a signing key would change
    # which keys the market trusts.
    return _validated(kind, document), _SkippedEntries()


@dataclass
class _SkippedEntries:
    """The details of the first `MAX_DETAILED_SKIPPED_ENTRIES` entries left out of an index, and
    how many were left out in all."""

    detailed: list[SkippedIndexEntry] = field(default_factory=list)
    count: int = 0
    dropped_images: int = 0
    """Image references left out of the plugins that were read."""

    def wants_details(self, pending: int = 0) -> bool:
        """Whether details of one more entry are kept, after `pending` not yet added."""
        return len(self.detailed) + pending < MAX_DETAILED_SKIPPED_ENTRIES

    def add(self, details: list[SkippedIndexEntry], count: int) -> None:
        """Count `count` skipped entries, keeping the details of the first ones wanted."""
        self.detailed.extend(details[: MAX_DETAILED_SKIPPED_ENTRIES - len(self.detailed)])
        self.count += count
        self.stop_if_too_many()

    def stop_if_too_many(
        self, pending: int = 0, pending_details: list[SkippedIndexEntry] | None = None
    ) -> None:
        """Stop reading once more than `MAX_SKIPPED_INDEX_ENTRIES` entries cannot be read,
        counting `pending` ones (detailed in `pending_details`) not yet added."""
        if self.count + pending > MAX_SKIPPED_INDEX_ENTRIES:
            first = next(iter([*self.detailed, *(pending_details or [])]), None)
            raise _TooManySkippedEntriesError(first)


class _TooManySkippedEntriesError(Exception):
    """More index entries cannot be read than a reader leaves out; the index is refused.

    `first` is the first entry left out, if its details were kept: most likely the others were
    left out for the same reason."""

    def __init__(self, first: SkippedIndexEntry | None):
        super().__init__()
        self.first = first


def _read_index(document: dict[str, Any]) -> tuple[MarketIndex, _SkippedEntries]:
    """Read an index entry by entry: leave out each plugin or version that breaks a rule.

    The top-level fields, `plugins` being a list, and plugin ids and versions each listed once
    are rules of the whole file; breaking one refuses it. An id or a version counts for that even
    in an entry that is left out, so leaving one out cannot make a repeated one look single.
    """
    plugins = document.get("plugins", [])
    report = _ProblemReport("index", MAX_REFUSAL_PROBLEMS)
    # Validated without its entries, which are read one by one below.
    header = _validate(
        MarketIndex, {**document, "plugins": [] if isinstance(plugins, list) else plugins}
    )
    if isinstance(header, ValidationError):
        report.add_error("index", header)
    if isinstance(plugins, list):
        _report_repeated_ids_and_versions(plugins, report)
    if isinstance(header, ValidationError) or report.total:
        raise _broken("index", report)
    readable: list[IndexPlugin] = []
    skipped = _SkippedEntries()
    try:
        for position, entry in enumerate(plugins):
            plugin = _read_index_plugin(f"index.plugins[{position}]", entry, skipped)
            if plugin is not None:
                readable.append(plugin)
    except _TooManySkippedEntriesError as error:
        first_problems = error.first.problems if error.first is not None else ()
        raise MarketFileError(
            "invalid",
            f"index.json lists more than {MAX_SKIPPED_INDEX_ENTRIES} entries this EpicStaff "
            "cannot read; the index is refused.",
            [
                Problem(
                    "index",
                    f"more than {MAX_SKIPPED_INDEX_ENTRIES} entries cannot be read by this "
                    "EpicStaff; the index is refused",
                ),
                *first_problems,
            ],
        ) from None
    # Each plugin is validated and their ids are distinct, so the index needs no new validation.
    return header.model_copy(update={"plugins": readable}), skipped


def _read_index_plugin(location: str, entry: Any, skipped: _SkippedEntries) -> IndexPlugin | None:
    """Return the plugin with its readable versions, or None; add what is left out to `skipped`.

    Each part is validated once: the plugin's own fields, then each version on its own.
    """
    plugin_id = _text(entry, "id")
    entry, dropped_images = _with_usable_images(entry)
    # Every problem of the plugin, its own fields first: what it is skipped with, if it is.
    plugin_report = _ProblemReport(
        location, MAX_PROBLEMS_PER_ENTRY if skipped.wants_details() else 0
    )
    versions = entry.get("versions") if isinstance(entry, dict) else None
    if not isinstance(versions, list) or not versions:
        plugin = _validate(IndexPlugin, entry)
        if not isinstance(plugin, ValidationError):
            return plugin
        plugin_report.add_error(location, plugin)
        skipped.add(_skipped_plugin(plugin_id, plugin_report, skipped), 1)
        return None
    details = _validate(IndexPluginDetails, entry)
    if isinstance(details, ValidationError):
        plugin_report.add_error(location, details)
    readable: list[IndexVersion] = []
    version_details: list[SkippedIndexEntry] = []
    skipped_versions = 0
    for position, version_entry in enumerate(versions):
        version = _validate(IndexVersion, version_entry)
        if not isinstance(version, ValidationError):
            readable.append(version)
            continue
        version_location = f"{location}.versions[{position}]"
        plugin_report.add_error(version_location, version)
        skipped_versions += 1
        if skipped.wants_details(pending=len(version_details)):
            version_report = _ProblemReport(version_location, MAX_PROBLEMS_PER_ENTRY)
            version_report.add_error(version_location, version)
            version_details.append(
                SkippedIndexEntry(
                    plugin_id=plugin_id,
                    version=_text(version_entry, "version"),
                    whole_plugin=False,
                    problems=version_report.problems(),
                )
            )
        skipped.stop_if_too_many(pending=skipped_versions, pending_details=version_details)
    if not isinstance(details, ValidationError) and readable:
        # The fields and each version were read, and the versions are distinct, so this holds.
        plugin = _validate(IndexPlugin, {**entry, "versions": readable})
        if not isinstance(plugin, ValidationError):
            skipped.add(version_details, skipped_versions)
            skipped.dropped_images += dropped_images
            return plugin
        plugin_report.add_error(location, plugin)
    skipped.add(_skipped_plugin(plugin_id, plugin_report, skipped), 1)
    return None


def _with_usable_images(entry: Any) -> tuple[Any, int]:
    """Return the entry without the image references this EpicStaff cannot use, and how many
    were left out.

    Only the first `MAX_SCREENSHOTS` screenshots are looked at, so a long list costs no more than
    a full one; the rest are left out. An entry that is not an object is returned as it is.
    """
    if not isinstance(entry, dict):
        return entry, 0
    usable = dict(entry)
    dropped = 0
    icon = entry.get("icon")
    if icon is not None and isinstance(_validate_as(_ICON_REFERENCE, icon), ValidationError):
        del usable["icon"]
        dropped += 1
    if "screenshots" in entry:
        screenshots = entry["screenshots"]
        if isinstance(screenshots, list):
            usable["screenshots"] = [
                screenshot
                for screenshot in screenshots[:MAX_SCREENSHOTS]
                if not isinstance(_validate_as(_SCREENSHOT_REFERENCE, screenshot), ValidationError)
            ]
            dropped += len(screenshots) - len(usable["screenshots"])
        else:
            del usable["screenshots"]
            dropped += 1
    return usable, dropped


def _validate_as(adapter: TypeAdapter[Any], value: Any) -> Any:
    try:
        return adapter.validate_python(value)
    except ValidationError as error:
        return error


def _skipped_plugin(
    plugin_id: str | None, report: _ProblemReport, skipped: _SkippedEntries
) -> list[SkippedIndexEntry]:
    """The details of a skipped plugin, or none when no more details are wanted."""
    if not skipped.wants_details():
        return []
    return [
        SkippedIndexEntry(
            plugin_id=plugin_id, version=None, whole_plugin=True, problems=report.problems()
        )
    ]


def _validate[ModelT: BaseModel](model: type[ModelT], entry: Any) -> ModelT | ValidationError:
    try:
        return model.model_validate(entry)
    except ValidationError as error:
        return error


def _report_repeated_ids_and_versions(plugins: list[Any], report: _ProblemReport) -> None:
    seen_ids: set[str] = set()
    for position, entry in enumerate(plugins):
        plugin_id = _text(entry, "id")
        if plugin_id is not None:
            if plugin_id in seen_ids:
                report.add(Problem("index.plugins", f"lists plugin '{plugin_id}' more than once"))
            seen_ids.add(plugin_id)
        versions = entry.get("versions") if isinstance(entry, dict) else None
        if not isinstance(versions, list):
            continue
        # Versions that differ only in build metadata are the same version; one that is not
        # SemVer cannot be compared, and is only left out with its entry.
        seen_versions: set[Any] = set()
        for version_entry in versions:
            version = _text(version_entry, "version")
            if version is None:
                continue
            try:
                key = version_key(version)
            except ValueError:
                continue
            if key in seen_versions:
                report.add(
                    Problem(
                        f"index.plugins[{position}].versions",
                        f"lists version '{version}' more than once (build metadata aside)",
                    )
                )
            seen_versions.add(key)


def _text(entry: Any, field: str) -> str | None:
    """Return the entry's `field` when it is text fit to report, else None: a string of at most
    `_MAX_REPORTED_TEXT_LENGTH` characters without a control character or lone surrogate."""
    value = entry.get(field) if isinstance(entry, dict) else None
    if not isinstance(value, str) or len(value) > _MAX_REPORTED_TEXT_LENGTH:
        return None
    if value.isprintable() or not any(_is_unprintable(character) for character in value):
        return value
    return None


def sign_market_file(kind: MarketFileKind, raw: bytes, secret_key: SecretKey) -> str:
    """Return the `.minisig` text for a market file, after checking the file is valid.

    Raises:
        MarketFileError: `invalid`: `raw` is not a valid file of this kind;
            `unsupported_protocol`: its `protocol` is not the one this SDK writes.
    """
    document = validate_market_document(kind, raw)
    return sign(
        raw,
        secret_key,
        trusted_comment=_trusted_comment_for(kind, document, raw),
        untrusted_comment=MARKET_SIGNATURE_COMMENT,
    )


def _trusted_comment_for(kind: MarketFileKind, document: MarketModel, raw: bytes) -> str:
    if isinstance(document, MarketIndex):
        return index_trusted_comment(document.sequence, raw)
    if isinstance(document, RevocationList):
        return revocations_trusted_comment(document.sequence, raw)
    return market_trusted_comment()


@overload
def read_market_file(
    kind: Literal["market"],
    raw: bytes,
    signature_text: str | bytes,
    trusted_keys: Iterable[PublicKey],
) -> Verified[MarketDocument]: ...
@overload
def read_market_file(
    kind: Literal["index"],
    raw: bytes,
    signature_text: str | bytes,
    trusted_keys: Iterable[PublicKey],
) -> Verified[MarketIndex]: ...
@overload
def read_market_file(
    kind: Literal["revocations"],
    raw: bytes,
    signature_text: str | bytes,
    trusted_keys: Iterable[PublicKey],
) -> Verified[RevocationList]: ...
def read_market_file(
    kind: MarketFileKind,
    raw: bytes,
    signature_text: str | bytes,
    trusted_keys: Iterable[PublicKey],
) -> Verified[Any]:
    """Verify a market file with one of `trusted_keys`, then read it.

    In this order: the size cap; the signature file's form; a trusted key with the signature's key
    id (`unknown_key` otherwise); both signatures over `raw`; the trusted comment's form and, for
    `index` and `revocations`, its SHA-256 against `raw`; only then the JSON and the protocol
    rules, the document's `protocol` (`unsupported_protocol`) first; then the comment's sequence
    against the document's; last, for `market`, that the signing key is one the document lists, in
    any status (`signature_invalid` otherwise).

    `market` and `revocations` are read whole or refused. An `index` plugin or version entry that
    breaks a rule is left out of the document and listed in `skipped_entries`; a plugin with no
    readable version is left out whole. An icon or screenshot reference this EpicStaff cannot use
    is left out of its plugin, which is kept, and counted in `dropped_image_count`. A rule of the whole index (its top-level fields, `plugins`
    a list, ids and versions each listed once) still refuses the file.

    Raises:
        MarketFileError: The file may not be used; `code` says why.
    """
    _check_size(kind, raw)
    signature = _parse_signature(kind, signature_text)
    key_id = signature.display_key_id
    candidates = [key for key in trusted_keys if key.key_id == signature.key_id]
    if not candidates:
        raise MarketFileError(
            "unknown_key",
            f"{MARKET_FILES[kind].name} is signed with key {key_id}, which is not trusted",
            key_id=key_id,
        )
    # Key ids are random, so two trusted keys may share one: the signature must verify with one.
    public_key = next(
        (key for key in candidates if signature.verifies_with(key, raw)), candidates[0]
    )
    comment = _verified_comment(kind, raw, signature, public_key)
    document, skipped = _read_document(kind, raw)
    _check_sequence(kind, comment, document, key_id)
    if isinstance(document, MarketDocument) and document.listed_key(public_key) is None:
        raise MarketFileError(
            "signature_invalid",
            f"market.json is signed with key {key_id}, which it does not list as a signing key",
            key_id=key_id,
        )
    return Verified(
        document=document,
        signed_by=public_key,
        sha256=hashlib.sha256(raw).hexdigest(),
        skipped_entries=tuple(skipped.detailed),
        skipped_entry_count=skipped.count,
        dropped_image_count=skipped.dropped_images,
    )


def read_market_self_signed(raw: bytes, signature_text: str | bytes) -> Verified[MarketDocument]:
    """Read a `market.json` that verifies with a key it lists itself, active or retiring.

    A market rotating its key signs `market.json` with the retiring key until the rotation
    finishes, so a retiring signer is accepted.

    This shows only that the file is consistent with itself, not who wrote it: anyone can sign
    a `market.json` listing their own key. Use it to show a market's name and key before a
    person decides to trust that key; once trusted, read every file with `read_market_file`.

    Raises:
        MarketFileError: The file is invalid or of another market protocol
            (`unsupported_protocol`, found before the signature is checked: this read trusts no
            key yet), or its signature is malformed, by a key the file does not list
            (`unknown_key`), or does not verify.
    """
    _check_size("market", raw)
    signature = _parse_signature("market", signature_text)
    document = cast(MarketDocument, validate_market_document("market", raw))
    key_id = signature.display_key_id
    # Key ids are distinct within one market.json, so at most one entry has this one.
    listed = next((key for key in document.signing_keys if key.key_id == key_id), None)
    if listed is None:
        raise MarketFileError(
            "unknown_key",
            f"market.json is signed with key {key_id}, which it does not list",
            key_id=key_id,
        )
    public_key = listed.parsed_public_key
    _verified_comment("market", raw, signature, public_key)
    return Verified(document=document, signed_by=public_key, sha256=hashlib.sha256(raw).hexdigest())


def _check_size(kind: MarketFileKind, raw: bytes) -> None:
    market_file = MARKET_FILES[kind]
    if len(raw) > market_file.max_bytes:
        raise MarketFileError(
            "invalid",
            f"{market_file.name} is larger than {market_file.max_bytes} bytes",
            [Problem(kind, f"is larger than {market_file.max_bytes} bytes")],
        )


def _parse_signature(kind: MarketFileKind, signature_text: str | bytes) -> SignatureFile:
    name = MARKET_FILES[kind].signature_name
    raw = signature_text if isinstance(signature_text, bytes) else signature_text.encode("utf-8")
    if len(raw) > MAX_MARKET_SIGNATURE_BYTES:
        raise MarketFileError(
            "signature_invalid", f"{name} is larger than {MAX_MARKET_SIGNATURE_BYTES} bytes"
        )
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise MarketFileError("signature_invalid", f"{name} is not UTF-8") from None
    try:
        return SignatureFile.from_text(text)
    except SignatureFormatError as error:
        raise MarketFileError("signature_invalid", f"{name}: {error}") from None


def _verified_comment(
    kind: MarketFileKind, raw: bytes, signature: SignatureFile, public_key: PublicKey
) -> TrustedComment:
    name = MARKET_FILES[kind].name
    key_id = display_key_id(public_key.key_id)
    if not signature.verifies_with(public_key, raw):
        raise MarketFileError(
            "signature_invalid",
            f"the signature of {name} does not verify with key {key_id}",
            key_id=key_id,
        )
    try:
        comment = parse_trusted_comment(kind, signature.trusted_comment)
    except _UnsupportedProtocolCommentError as error:
        raise MarketFileError(
            "unsupported_protocol",
            _unsupported_protocol_message(kind, _shown_protocol(error.protocol)),
            key_id=key_id,
        ) from None
    except ValueError as error:
        raise MarketFileError(
            "signature_invalid", f"the trusted comment of {name} {error}", key_id=key_id
        ) from None
    if comment.sha256 is not None and comment.sha256 != hashlib.sha256(raw).hexdigest():
        raise MarketFileError(
            "signature_invalid",
            f"the trusted comment of {name} names another file (its sha256 differs)",
            key_id=key_id,
        )
    return comment


def _check_sequence(
    kind: MarketFileKind, comment: TrustedComment, document: MarketModel, key_id: str
) -> None:
    if not isinstance(document, MarketIndex | RevocationList):
        return
    if comment.sequence != document.sequence:
        raise MarketFileError(
            "signature_invalid",
            f"the trusted comment of {MARKET_FILES[kind].name} names sequence {comment.sequence}, "
            f"the file {document.sequence}",
            key_id=key_id,
        )
