"""The columns a person reads in a market list, declared per list command beside its `leaf`.

A column takes its text from one row of the market's answer. An id column (a release, key or
token id a person copies into the next command) is never cut; free text narrows first when the
terminal is narrow. Times are short and local: `today 14:02`, `Dec 3 18:40`, `Dec 3 2025` for
another year. A list without declared columns gets a generic table of its plain fields
(`render.listing_lines`).
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from epicstaff_plugin.cli.human import Style, cell, shown

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

Row = Mapping[str, Any]


@dataclass(frozen=True)
class Column:
    header: str
    text: Callable[[Row, Style, datetime], str]
    whole: bool = False
    """Never cut: an id a person copies."""
    free: bool = False
    """Free text, such as a label or a reason: narrowed first on a narrow terminal. Every other
    column keeps its width or is left out."""


def _value(row: Row, path: str) -> Any:
    value: Any = row
    for part in path.split("."):
        if not isinstance(value, Mapping):
            return None
        value = value.get(part)
    return value


def field(header: str, path: str) -> Column:
    return Column(header, lambda row, style, now: cell(_value(row, path)))


def free_text(header: str, path: str) -> Column:
    return Column(header, lambda row, style, now: cell(_value(row, path)), free=True)


def identifier(header: str, path: str) -> Column:
    return Column(header, lambda row, style, now: cell(_value(row, path)), whole=True)


def moment(header: str, path: str) -> Column:
    return Column(header, lambda row, style, now: moment_text(_value(row, path), now))


def flag(header: str, path: str) -> Column:
    return Column(
        header, lambda row, style, now: style.marks.ok if _value(row, path) is True else ""
    )


def moment_text(value: Any, now: datetime) -> str:
    """A market timestamp as a person reads it, in local time: `today 14:02`, `Dec 3 18:40`, and
    the year instead of the time when it is not this year's. Anything else as it came."""
    if not isinstance(value, str) or not value:
        return "-"
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return shown(value)
    if parsed.tzinfo is None:
        return shown(value)
    local = parsed.astimezone(now.tzinfo)
    time = f"{local.hour:02d}:{local.minute:02d}"
    if local.date() == now.date():
        return f"today {time}"
    day = f"{MONTHS[local.month - 1]} {local.day}"
    return f"{day} {time}" if local.year == now.year else f"{day} {local.year}"


def checks_text(checks: Any, style: Style) -> str:
    """A build's checks: `✓ 6/6` (the kinds that passed of every kind), `✗ 2 failed`. Plain
    marks, no colour: a table measures its cells."""
    if not isinstance(checks, Mapping):
        return "-"
    counts = checks.get("counts")
    counts = counts if isinstance(counts, Mapping) else {}
    numbers = [count for count in counts.values() if isinstance(count, int)]
    failing = sum(1 for count in numbers if count > 0)
    if checks.get("verdict") == "passed":
        passed = len(numbers) - failing
        return f"{style.marks.ok} " + (f"{passed}/{len(numbers)}" if numbers else "passed")
    if checks.get("verdict") == "failed":
        return f"{style.marks.failed} " + (f"{failing} failed" if failing else "failed")
    return cell(checks.get("verdict"))


def _plugin_version(row: Row, style: Style, now: datetime) -> str:
    plugin, version = _value(row, "plugin_id"), _value(row, "version")
    return " ".join(cell(part) for part in (plugin, version) if part) or "-"


def _token_state(row: Row, style: Style, now: datetime) -> str:
    if _value(row, "revoked"):
        return "revoked"
    return cell(_value(row, "state")) if _value(row, "state") else "active"


def _used_by(row: Row, style: Style, now: datetime) -> str:
    """The version a build is chosen by, and that version's state: `2.1.0 in_review`."""
    version, state = _value(row, "used_by.version"), _value(row, "used_by.state")
    if not version:
        return "-"
    return f"{cell(version)} {cell(state)}" if state else cell(version)


def _version_build(row: Row, style: Style, now: datetime) -> str:
    """A version's chosen build by its number, `(3)`, and the build's state."""
    build = _value(row, "build")
    if not isinstance(build, Mapping):
        return "-"
    number, state = build.get("number"), build.get("state")
    text = f"({cell(number)})" if number is not None else cell(build.get("release_id"))
    return f"{text} {cell(state)}" if state else text


def _version_page(row: Row, style: Style, now: datetime) -> str:
    """The Store page revision that went to review with a version, `#3 in_review`."""
    page = _value(row, "page")
    if not isinstance(page, Mapping):
        return "-"
    number, state = page.get("number"), page.get("state")
    text = f"#{cell(number)}" if number is not None else "-"
    return f"{text} {cell(state)}" if state else text


def _version_note(row: Row, style: Style, now: datetime) -> str:
    """Why a version needs a look: its rejection, revocation or deprecation, or that it can never
    be published."""
    for path in ("rejection.reason", "revoked.reason", "deprecated.message"):
        text = _value(row, path)
        if text:
            return cell(text)
    if _value(row, "state") == "cannot_be_published":
        return "never published: the key that signed its build was revoked"
    return ""


CHECKS = Column("CHECKS", lambda row, style, now: checks_text(_value(row, "checks"), style))
PLUGIN = Column("PLUGIN", _plugin_version)

BUILDS = (
    field("VERSION", "version"),
    field("NUMBER", "number"),
    field("STATE", "state"),
    moment("UPLOADED", "uploaded_at"),
    CHECKS,
    Column("USED BY", _used_by),
    identifier("RELEASE ID", "release_id"),
)
VERSIONS = (
    identifier("VERSION", "name"),
    field("STATE", "state"),
    Column("BUILD", _version_build),
    field("CHANNEL", "channel"),
    moment("PUBLISHED", "published_at"),
    Column("STORE PAGE", _version_page),
    Column("NOTE", _version_note, free=True),
)
UPLOADS = (
    PLUGIN,
    field("STATE", "state"),
    moment("UPLOADED", "uploaded_at"),
    CHECKS,
    identifier("RELEASE ID", "release_id"),
)
RELEASES = (
    PLUGIN,
    field("STATE", "state"),
    moment("UPDATED", "updated_at"),
    free_text("REVIEW", "review_reasons"),
    identifier("RELEASE ID", "id"),
)
KEYS = (
    free_text("LABEL", "label"),
    field("PURPOSE", "purpose"),
    field("STATE", "state"),
    field("UPLOADS", "uploads"),
    moment("LAST SIGNED", "last_signed_upload_at"),
    identifier("KEY ID", "key_id"),
    identifier("ID", "id"),
)
DEVELOPER_TOKENS = (
    free_text("LABEL", "label"),
    Column("STATE", _token_state),
    free_text("SCOPES", "scopes"),
    moment("EXPIRES", "expires_at"),
    moment("LAST USED", "last_used_at"),
    identifier("ID", "id"),
)
ADMIN_TOKENS = DEVELOPER_TOKENS
READ_TOKENS = (
    free_text("LABEL", "label"),
    Column("STATE", _token_state),
    moment("ISSUED", "issued_at"),
    moment("LAST USED", "last_used_at"),
    identifier("ID", "id"),
)
SESSIONS = (
    free_text("LABEL", "label"),
    moment("CREATED", "created_at"),
    moment("LAST SEEN", "last_seen_at"),
    moment("EXPIRES", "expires_at"),
    flag("THIS", "current"),
    identifier("ID", "id"),
)
PENDING_ACTIONS = (
    field("STATUS", "status"),
    free_text("SUMMARY", "summary"),
    field("TOKEN", "token.label"),
    moment("CREATED", "created_at"),
    moment("EXPIRES", "expires_at"),
    identifier("ID", "id"),
)
DEVELOPERS = (
    free_text("EMAIL", "email"),
    free_text("NAME", "display_name"),
    field("STATUS", "status"),
    field("PLUGINS", "plugin_ids"),
    moment("LAST SIGN-IN", "last_signed_in_at"),
    identifier("ID", "id"),
)
ADMINISTRATORS = (
    free_text("EMAIL", "email"),
    field("STATUS", "status"),
    flag("2FA", "two_factor"),
    flag("YOU", "you"),
    moment("LAST SIGN-IN", "last_signed_in_at"),
    identifier("ID", "id"),
)
MODERATION_LOG = (
    moment("WHEN", "at"),
    field("KIND", "kind"),
    PLUGIN,
    free_text("BY", "actor.email"),
    free_text("REASON", "reason"),
)
FINDINGS = (
    field("#", "number"),
    field("SEVERITY", "severity"),
    flag("BLOCKS", "blocking"),
    field("KIND", "kind"),
    free_text("TITLE", "title"),
    free_text("WHERE", "location.path"),
)
CHECK_EXCEPTIONS = (
    field("KIND", "kind"),
    free_text("RULE", "rule"),
    field("PLUGIN", "plugin_id"),
    free_text("REASON", "reason"),
    moment("CREATED", "created_at"),
    identifier("ID", "id"),
)


def _owner(row: Row, style: Style, now: datetime) -> str:
    return cell(_value(row, "owner.display_name") or _value(row, "owner.kind"))


PLUGIN_IDS = (
    identifier("PLUGIN", "id"),
    Column("OWNER", _owner, free=True),
    moment("CLAIMED", "claimed_at"),
)
