"""The verdict `market dev upload --wait` prints when the market has decided a build, after the
status lines, on standard error (never with `--json`):

    ✓ Ready for a version · checks passed under check policy v2
      Checks reduced: all 6 steps report only
      Findings: 0 blocking · 507 reported  (static analysis 412 · hidden code 165 · ...)
      A person reviews it: first release · code-running access · uploaded package
      Next: epicstaff-plugin market dev versions create <plugin> <version> --build <id>
      Details: https://<market>/plugins/<plugin>/builds/<id>?tab=checks

    ✗ Check failed · 105 blocking findings
      Blocking: static analysis 60 · hidden code 8 · ...
      Fix and upload a new build. Details: https://<market>/plugins/<plugin>/builds/<id>?tab=checks

The upload's status (`GET /uploads/<id>`) names the state, the failure and the blocking findings
per check; the build's detail (`GET /developer/releases/<id>`, read once at the end) adds the
check policy version, the steps that did not block, and every finding per check. Without the
detail the verdict says what the status says.
"""

from typing import Any
from urllib.parse import quote

from epicstaff_plugin.cli.market_service.progress import (
    CHECK_FAILED,
    GREEN,
    RED,
    Segment,
    Symbols,
)
from epicstaff_plugin.cli.market_service.render import shown

CHECK_KIND_NAMES = {
    "secrets": "secrets",
    "static_analysis": "static analysis",
    "vulnerable_dependencies": "vulnerable dependencies",
    "licences": "licences",
    "hidden_code": "hidden code",
    "lockfiles": "lockfiles",
}
STEP_MODE_NAMES = {"report_only": "report only", "off": "off"}
REVIEW_REASON_NAMES = {"code_running_access": "code-running access"}
_PASSED = {
    "ready": "Ready for a version",
    "in_review": "In review",
    "approved": "Approved",
    "published": "Published",
}
_INDENT = "  "


def verdict_lines(
    status: dict[str, Any], release: Any, origin: str, symbols: Symbols
) -> list[list[Segment]]:
    """The verdict of a decided build, a line per list; none while the market has not decided."""
    state = shown(status.get("state"))
    checks = _checks(release)
    if state in _PASSED:
        return _passed(state, status, checks, origin, symbols)
    if state == "failed":
        return _failed(status, checks, origin, symbols)
    if state == "rejected":
        details = _details_url(origin, status, "overview")
        return [
            [(symbols.failed, RED), (" Rejected", RED)],
            _plain(f"Upload a new build. Details: {details}"),
        ]
    return []


def ready_command(status: dict[str, Any]) -> str:
    """The command that makes a ready build a version: `market dev versions create <plugin>
    <version> --build <id>`, the version's name the build's without its `+build` part."""
    plugin = shown(status.get("plugin_id")) or "<plugin>"
    version = shown(status.get("version")).split("+", 1)[0] or "<version>"
    identifier = shown(status.get("release_id"))
    return f"market dev versions create {plugin} {version} --build {identifier}"


def _passed(
    state: str,
    status: dict[str, Any],
    checks: dict[str, Any] | None,
    origin: str,
    symbols: Symbols,
) -> list[list[Segment]]:
    version = checks.get("policy_version") if checks is not None else None
    passed = "checks passed"
    if _is_count(version):
        passed += f" under check policy v{version}"
    lines: list[list[Segment]] = [
        [(symbols.done, GREEN), (f" {_PASSED[state]}{symbols.separator}{passed}", None)]
    ]
    reduced = _reduced_text(checks, symbols)
    if reduced:
        lines.append(_plain(f"Checks reduced: {reduced}"))
    lines.append(_plain(f"Findings: {_findings_text(status, checks, symbols)}"))
    review = status.get("review")
    reasons = review.get("reasons") if isinstance(review, dict) else None
    if isinstance(reasons, list) and reasons:
        named = symbols.separator.join(
            REVIEW_REASON_NAMES.get(reason, shown(reason).replace("_", " "))
            for reason in reasons
            if isinstance(reason, str)
        )
        lines.append(_plain(f"A person reviews it: {named}"))
    if state == "ready":
        lines.append(_plain(f"Next: epicstaff-plugin {ready_command(status)}"))
    lines.append(_plain(f"Details: {_details_url(origin, status, 'checks')}"))
    return lines


def _failed(
    status: dict[str, Any], checks: dict[str, Any] | None, origin: str, symbols: Symbols
) -> list[list[Segment]]:
    failure = status.get("failure")
    code = shown(failure.get("code")) if isinstance(failure, dict) else ""
    message = shown(failure.get("message")) if isinstance(failure, dict) else ""
    if code == CHECK_FAILED:
        blocking = _blocking_by_kind(status, checks)
        total = sum(count for _, count in blocking)
        # No counts to tell: the market's own words say how many blocked.
        summary = f"{total} blocking finding{'' if total == 1 else 's'}" if blocking else message
        lines: list[list[Segment]] = [
            [(symbols.failed, RED), (" Check failed", RED)]
            + ([(f"{symbols.separator}{summary}", None)] if summary else [])
        ]
        if blocking:
            lines.append(_plain(f"Blocking: {_by_kind(blocking, symbols)}"))
        details = _details_url(origin, status, "checks")
        lines.append(_plain(f"Fix and upload a new build. Details: {details}"))
        return lines
    reason = message or code or "the market names no reason"
    return [
        [(symbols.failed, RED), (" Failed", RED), (f"{symbols.separator}{reason}", None)],
        _plain(f"Fix and upload a new build. Details: {_details_url(origin, status, 'log')}"),
    ]


def _plain(text: str) -> list[Segment]:
    """An indented line of the verdict, below its first."""
    return [(f"{_INDENT}{text}", None)]


def _checks(release: Any) -> dict[str, Any] | None:
    checks = release.get("checks") if isinstance(release, dict) else None
    return checks if isinstance(checks, dict) else None


def _kinds(checks: dict[str, Any] | None) -> list[dict[str, Any]]:
    kinds = checks.get("kinds") if checks is not None else None
    if not isinstance(kinds, list):
        return []
    return [kind for kind in kinds if isinstance(kind, dict) and isinstance(kind.get("kind"), str)]


def _blocking_by_kind(
    status: dict[str, Any], checks: dict[str, Any] | None
) -> list[tuple[str, int]]:
    kinds = _kinds(checks)
    if kinds:
        counted = [(kind["kind"], kind.get("blocking")) for kind in kinds]
    else:
        status_checks = status.get("checks")
        counts = status_checks.get("counts") if isinstance(status_checks, dict) else None
        counted = list(counts.items()) if isinstance(counts, dict) else []
    return _largest_first(counted)


def _findings_text(status: dict[str, Any], checks: dict[str, Any] | None, symbols: Symbols) -> str:
    kinds = _kinds(checks)
    if not kinds:
        blocking = sum(count for _, count in _blocking_by_kind(status, None))
        return f"{blocking} blocking"
    blocking = sum(_count(kind.get("blocking")) for kind in kinds)
    reported = _largest_first(
        [
            (
                kind["kind"],
                sum(
                    _count(kind.get(field))
                    for field in ("blocking", "advisory", "excepted", "omitted")
                ),
            )
            for kind in kinds
        ]
    )
    total = sum(count for _, count in reported)
    text = f"{blocking} blocking{symbols.separator}{total} reported"
    return f"{text}  ({_by_kind(reported, symbols)})" if reported else text


def _reduced_text(checks: dict[str, Any] | None, symbols: Symbols) -> str:
    reduced = checks.get("reduced") if checks is not None else None
    if not isinstance(reduced, list):
        return ""
    steps = [
        (shown(step.get("kind")), shown(step.get("mode")))
        for step in reduced
        if isinstance(step, dict)
    ]
    if not steps:
        return ""
    modes = {mode for _, mode in steps}
    if len(steps) == len(CHECK_KIND_NAMES) and len(modes) == 1:
        return f"all {len(steps)} steps {_mode_name(modes.pop())}"
    return symbols.separator.join(f"{_kind_name(kind)} {_mode_name(mode)}" for kind, mode in steps)


def _by_kind(counted: list[tuple[str, int]], symbols: Symbols) -> str:
    return symbols.separator.join(f"{_kind_name(kind)} {count}" for kind, count in counted)


def _largest_first(counted: list[tuple[Any, Any]]) -> list[tuple[str, int]]:
    kept = [
        (kind, count)
        for kind, count in counted
        if isinstance(kind, str) and _is_count(count) and count > 0
    ]
    return sorted(kept, key=lambda pair: -pair[1])


def _details_url(origin: str, status: dict[str, Any], tab: str) -> str:
    """The build's page in the market's console; by its release id alone without a plugin id."""
    identifier = quote(shown(status.get("release_id")), safe="")
    plugin = shown(status.get("plugin_id"))
    if plugin:
        return f"{origin}/plugins/{quote(plugin, safe='')}/builds/{identifier}?tab={tab}"
    return f"{origin}/releases/{identifier}?tab={tab}"


def _kind_name(kind: str) -> str:
    return CHECK_KIND_NAMES.get(kind, shown(kind).replace("_", " "))


def _mode_name(mode: str) -> str:
    return STEP_MODE_NAMES.get(mode, shown(mode).replace("_", " "))


def _is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _count(value: Any) -> int:
    return value if _is_count(value) and value > 0 else 0
