"""`epicstaff-plugin market dev upload`, `market dev builds status` and `market dev keys proof`
against a fake market: what an upload sends (the signed package, with its SPA lock inside it, and
an optional declared source), what is refused before anything is sent, how `--wait` follows the
build to its exit code and the verdict it ends with, what a terminal is shown live, and how a
key-proof challenge is signed offline."""

import io
import json
import zipfile

import httpx
import pytest

from conftest import MINISIGN_FIXTURES
from epicstaff_plugin.cli.main import main
from epicstaff_plugin.cli.market_service import progress
from epicstaff_plugin.cli.market_service.progress import SHOW_CURSOR, UNICODE_SYMBOLS, LiveTerminal
from epicstaff_plugin.signing import PublicKey, SignatureFile
from fake_market import DEVELOPER_TOKEN, ORIGIN, clean_user, error, install, multipart_parts

RELEASE_ID = "0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f"
DECLARED_COMMIT = "89abcdef0123456789abcdef0123456789abcdef"
STATUS_PATH = f"/uploads/{RELEASE_ID}"
ACCEPTED = {"release_id": RELEASE_ID, "state": "verifying", "status_url": f"{ORIGIN}/api/cli{STATUS_PATH}"}
FOLLOW_UP = f"see where it is with: epicstaff-plugin market dev builds status {RELEASE_ID} --market {ORIGIN}"


def _status(state, **fields):
    return httpx.Response(
        200,
        json={
            "release_id": RELEASE_ID,
            "plugin_id": "weather",
            "version": "0.1.0",
            "state": state,
            "failure": None,
            "checks": None,
            "review": None,
            "published_at": None,
            **fields,
        },
    )


@pytest.fixture
def fake(tmp_path, monkeypatch):
    clean_user(tmp_path, monkeypatch)
    monkeypatch.setenv("EPICSTAFF_MARKET_TOKEN", DEVELOPER_TOKEN)
    market, _, clock = install(monkeypatch)
    market.answer("POST", "/uploads", httpx.Response(202, json=ACCEPTED))
    return market, clock


@pytest.fixture
def developer_key(tmp_path, capsys):
    prefix = tmp_path / "keys" / "developer"
    prefix.parent.mkdir()
    assert main(["keygen", "--out", str(prefix)]) == 0
    capsys.readouterr()
    return prefix.with_suffix(".key"), PublicKey.from_text(prefix.with_suffix(".pub").read_text())


@pytest.fixture
def unsigned_package(plugin_source, tmp_path, capsys):
    source, spa = plugin_source
    output = tmp_path / "weather-0.1.0.esplugin"
    assert main(["pack", str(source), "--spa-dir", str(spa), "--out", str(output)]) == 0
    capsys.readouterr()
    return output


@pytest.fixture
def package(unsigned_package, developer_key, capsys):
    assert main(["sign", str(unsigned_package), "--key", str(developer_key[0])]) == 0
    capsys.readouterr()
    return unsigned_package


def _upload(package, *options, market=ORIGIN):
    return main(["market", "dev", "upload", str(package), "--market", market, *options])


def _build_status(release_id=RELEASE_ID, *options):
    return main(["market", "dev", "builds", "status", release_id, "--market", ORIGIN, *options])


# --- what an upload sends --------------------------------------------------------------------------


def test_upload_streams_the_signed_package_and_the_declared_source_and_nothing_else(
    fake, plugin_source, developer_key, tmp_path, capsys
):
    source, spa = plugin_source
    (source / "spa").mkdir()
    (source / "spa" / "package-lock.json").write_text('{"lockfileVersion": 3}')
    package = tmp_path / "weather.esplugin"
    assert main(["pack", str(source), "--spa-dir", str(spa), "--key", str(developer_key[0]), "--out", str(package)]) == 0
    capsys.readouterr()

    assert _upload(package, "--repository", "https://github.com/acme/weather", "--commit", DECLARED_COMMIT, "--json") == 0

    output = capsys.readouterr()
    assert json.loads(output.out) == {"ok": True, "data": ACCEPTED}
    assert "warning" not in output.err
    (request,) = fake[0].requests
    assert str(request.url) == f"{ORIGIN}/api/cli/uploads"
    assert request.headers["authorization"] == f"Bearer {DEVELOPER_TOKEN}"
    parts = multipart_parts(request)
    assert set(parts) == {"declared_source", "package"}
    assert parts["package"] == (package.name, "application/octet-stream", package.read_bytes())
    assert json.loads(parts["declared_source"][2]) == {"repository": "https://github.com/acme/weather", "commit": DECLARED_COMMIT}


def test_upload_warns_that_the_market_blocks_an_spa_packed_without_its_lock(fake, package, capsys):
    assert _upload(package) == 0

    assert "the package has a single-page app but no locks/spa/package-lock.json" in capsys.readouterr().err
    assert set(multipart_parts(fake[0].requests[0])) == {"package"}


# --- refused before anything is sent --------------------------------------------------------------


def test_an_unsigned_package_is_refused_before_anything_is_sent(fake, unsigned_package, capsys):
    assert _upload(unsigned_package) == 2

    assert f"{unsigned_package} is not signed; sign it first" in capsys.readouterr().err
    assert fake[0].requests == []


def test_an_invalid_package_is_refused_before_anything_is_sent(fake, tmp_path, capsys):
    broken = tmp_path / "broken.esplugin"
    broken.write_bytes(b"not a zip archive")

    assert _upload(broken) == 1

    assert capsys.readouterr().out == f"✗ {broken} — 1 problem\npackage: is not a zip archive\n"
    assert fake[0].requests == []


def test_a_signature_that_does_not_name_the_package_is_refused_before_anything_is_sent(
    fake, package, plugin_source, developer_key, tmp_path, capsys
):
    # The signature of version 0.2.0, moved onto the 0.1.0 package: its trusted comment names
    # another version and CONTENTS.json.
    source, spa = plugin_source
    manifest = json.loads((source / "manifest.json").read_text())
    (source / "manifest.json").write_text(json.dumps({**manifest, "version": "0.2.0"}))
    other = tmp_path / "weather-0.2.0.esplugin"
    assert main(["pack", str(source), "--spa-dir", str(spa), "--key", str(developer_key[0]), "--out", str(other)]) == 0
    with zipfile.ZipFile(other) as archive:
        other_signature = archive.read("CONTENTS.json.minisig")
    moved = tmp_path / "moved.esplugin"
    with zipfile.ZipFile(package) as original, zipfile.ZipFile(moved, "w") as target:
        for entry in original.infolist():
            data = other_signature if entry.filename == "CONTENTS.json.minisig" else original.read(entry)
            target.writestr(entry, data)
    capsys.readouterr()

    assert _upload(moved) == 1

    assert capsys.readouterr().out.startswith("✗ the signature does not belong to it: the signature's trusted comment does not name")
    assert fake[0].requests == []


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (["--repository", "https://github.com/acme/weather"], "a declared source needs both --repository and --commit"),
        (["--commit", DECLARED_COMMIT], "a declared source needs both --repository and --commit"),
        (["--repository", "http://github.com/acme/weather", "--commit", DECLARED_COMMIT], "--repository: "),
        (["--repository", "https://github.com/acme/weather", "--commit", "main"], "--commit: "),
    ],
)
def test_a_declared_source_out_of_its_form_is_a_usage_error(fake, package, options, message, capsys):
    assert _upload(package, *options) == 2

    assert message in capsys.readouterr().err
    assert fake[0].requests == []


# --- the market's answer ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "exit_code", "code"),
    [
        (error(400, "signature_invalid", "The signature does not verify."), 1, "signature_invalid"),
        (error(403, "plugin_not_in_token", "Not this plugin."), 5, "plugin_not_in_token"),
        (error(429, "too_many_uploads", "Slow down.", headers={"Retry-After": "120"}), 7, "too_many_uploads"),
        (httpx.Response(502, text="<html>Bad gateway</html>"), 7, "http_502"),
        (httpx.Response(202, text="accepted"), 1, "answer_not_json"),
        (httpx.Response(202, json={"release_id": "../admin", "state": "verifying"}), 1, "answer_invalid"),
    ],
    ids=["refused", "not permitted", "rate limited", "no error body", "not json", "unusable release id"],
)
def test_a_refused_upload_ends_with_the_exit_code_of_the_market_s_answer(fake, package, answer, exit_code, code, capsys):
    fake[0].answer("POST", "/uploads", answer)

    assert _upload(package, "--json") == exit_code

    assert json.loads(capsys.readouterr().out)["error"]["code"] == code


@pytest.mark.parametrize("status", [302, 307])
def test_a_redirect_is_never_followed(fake, package, status, capsys):
    fake[0].answer("POST", "/uploads", httpx.Response(status, headers={"Location": "https://evil.example/collect"}))

    assert _upload(package) == 1

    assert "redirect: the market answered with a redirect to https://evil.example/collect" in capsys.readouterr().err
    assert [str(request.url) for request in fake[0].requests] == [f"{ORIGIN}/api/cli/uploads"]


def test_the_market_s_cookies_are_never_sent_back(fake, package, capsys):
    fake[0].answer("POST", "/uploads", httpx.Response(202, json=ACCEPTED, headers={"Set-Cookie": "session=abc; Path=/; Secure"}))
    fake[0].answer("GET", STATUS_PATH, _status("ready"))

    assert _upload(package, "--wait") == 0

    # The upload, the status read, and the build's detail the verdict reads.
    assert [request.headers.get("cookie") for request in fake[0].requests] == [None, None, None]


def test_a_market_that_cannot_be_reached_is_exit_7_without_the_token(fake, package, monkeypatch, capsys):
    def unreachable(request):
        raise httpx.ConnectError("[Errno 61] Connection refused", request=request)

    monkeypatch.setattr(
        "epicstaff_plugin.cli.market_service.client._create_transport", lambda: httpx.MockTransport(unreachable)
    )

    assert _upload(package) == 7

    output = capsys.readouterr()
    assert f"unreachable: cannot reach the market at {ORIGIN}: [Errno 61] Connection refused" in output.err
    assert DEVELOPER_TOKEN not in output.out + output.err


def test_market_text_is_shown_without_control_characters(fake, package, capsys):
    fake[0].answer("POST", "/uploads", error(400, "package_invalid\x1b[2J", "Bad\x1b]0;owned\x07 package\r\n"))

    assert _upload(package) == 1

    line = capsys.readouterr().err.splitlines()[-1]
    assert "\x1b" not in line and "\x07" not in line and "\r" not in line
    assert line.startswith("epicstaff-plugin: package_invalid [2J: Bad ]0;owned  package")


# --- --wait ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("statuses", "exit_code", "pauses", "last_lines"),
    [
        (
            [_status("checking"), _status("ready")],
            0,
            [5, 10],
            ["state: ready"],
        ),
        (
            [_status("checking"), _status("checking"), _status("in_review", review={"reasons": ["first_release"]})],
            0,
            [5, 10, 20],
            ["state: in_review", "review: first_release"],
        ),
        ([_status("published", published_at="2026-11-27T10:00:00Z")], 0, [5], ["state: published", "published at: 2026-11-27T10:00:00Z"]),
        (
            [_status("failed", failure={"code": "upload_signature_invalid", "message": "No longer verifies."})],
            1,
            [5],
            ["state: failed", "failure: upload_signature_invalid: No longer verifies."],
        ),
        ([_status("checking")] * 5 + [_status("rejected")], 1, [5, 10, 20, 30, 30, 30], ["state: rejected"]),
    ],
    ids=["ready", "in review", "published", "failed", "rejected after backing off"],
)
def test_wait_polls_with_backoff_until_the_build_is_decided(fake, package, statuses, exit_code, pauses, last_lines, capsys):
    fake[0].answer("GET", STATUS_PATH, *statuses)

    assert _upload(package, "--wait") == exit_code

    assert fake[1].pauses == pauses
    assert capsys.readouterr().out.splitlines()[-len(last_lines) :] == last_lines


def test_wait_passes_through_approved_until_published(fake, package, capsys):
    fake[0].answer("GET", STATUS_PATH, _status("checking"), _status("approved"), _status("published"))

    assert _upload(package, "--wait") == 0

    assert [line for line in capsys.readouterr().err.splitlines() if line.startswith("state: ")] == [
        "state: checking",
        "state: approved",
        "state: published",
    ]


def test_wait_asks_again_when_the_market_is_briefly_unavailable(fake, package, capsys):
    fake[0].answer("GET", STATUS_PATH, error(503, "unavailable", "Restarting."), _status("in_review"))

    assert _upload(package, "--wait") == 0

    assert "note: Restarting.; asking again" in capsys.readouterr().err
    assert fake[1].pauses == [5, 10]


def test_wait_waits_as_long_as_a_429_asks_then_goes_on(fake, package, capsys):
    fake[0].answer(
        "GET",
        STATUS_PATH,
        error(429, "too_many_requests", "Slow down.", headers={"Retry-After": "90"}),
        error(429, "too_many_requests", "Slow down.", headers={"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}),
        _status("published"),
    )

    assert _upload(package, "--wait") == 0

    assert fake[1].pauses == [5, 90, 30]


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (error(401, "token_expired", "The token expired."), "the market refused the status read: token_expired: The token expired."),
        (error(404, "not_found", "No such upload."), "the market refused the status read: not_found: No such upload."),
        (
            _status("checking", release_id="other-release"),
            "the market refused the status read: answer_invalid: the market answered with the status of another release",
        ),
    ],
    ids=["token expired", "not found", "another release"],
)
def test_a_refused_status_read_while_waiting_is_an_unknown_outcome_not_a_refusal(fake, package, answer, reason, capsys):
    fake[0].answer("GET", STATUS_PATH, answer)

    assert _upload(package, "--wait") == 3

    assert capsys.readouterr().err.splitlines()[-3:-1] == [f"{reason}; the upload was accepted and goes on", FOLLOW_UP]


def test_wait_gives_up_after_10_reads_without_an_answer(fake, package, capsys):
    fake[0].answer("GET", STATUS_PATH, error(503, "unavailable", "Restarting."))

    assert _upload(package, "--wait") == 3

    assert len(fake[1].pauses) == 10
    assert capsys.readouterr().err.splitlines()[-3:-1] == [
        "the market did not answer 10 times in a row: Restarting.; the upload was accepted and goes on",
        FOLLOW_UP,
    ]


def test_an_answer_resets_the_count_of_reads_without_one(fake, package, capsys):
    unavailable = error(503, "unavailable", "Restarting.")
    fake[0].answer("GET", STATUS_PATH, *[unavailable] * 9, _status("checking"), *[unavailable] * 9, _status("in_review"))

    assert _upload(package, "--wait", "--wait-timeout", "60") == 0


@pytest.mark.parametrize("state", ["withdrawn", "needs_changes\x1b[2J"])
def test_a_state_this_tool_does_not_know_ends_the_wait_as_an_unknown_outcome(fake, package, state, capsys):
    fake[0].answer("GET", STATUS_PATH, _status("checking"), _status(state))

    assert _upload(package, "--wait") == 3

    output = capsys.readouterr()
    assert "\x1b" not in output.out + output.err
    shown = state.replace("\x1b", " ")
    assert output.err.splitlines()[-3:-1] == [f"this tool does not know the state {shown}; the upload was accepted and goes on", FOLLOW_UP]
    assert len(fake[1].pauses) == 2


@pytest.mark.parametrize(("minutes", "polls"), [("1", 4), ("30", 62)])
def test_wait_stops_at_its_deadline(fake, package, minutes, polls, capsys):
    fake[0].answer("GET", STATUS_PATH, _status("checking"))

    assert _upload(package, "--wait", "--wait-timeout", minutes) == 3

    assert sum(fake[1].pauses) == int(minutes) * 60
    assert len(fake[1].pauses) == polls
    assert capsys.readouterr().err.splitlines()[-3:-1] == [
        f"stopped waiting after {minutes} minutes; the upload was accepted and goes on",
        FOLLOW_UP,
    ]


@pytest.mark.parametrize("minutes", ["0", "1441", "soon"])
def test_wait_timeout_is_1_to_1440_minutes(package, minutes, capsys):
    with pytest.raises(SystemExit) as exited:
        _upload(package, "--wait", "--wait-timeout", minutes)

    assert exited.value.code == 2


def test_stopping_the_wait_shows_how_to_follow_the_upload_on_its_market(fake, package, monkeypatch, capsys):
    def interrupted(seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(fake[1], "sleep", interrupted)

    assert _upload(package, "--wait", market="http://localhost:8080") == 3

    assert (
        "see where it is with: epicstaff-plugin market dev builds status "
        f"{RELEASE_ID} --market http://localhost:8080"
    ) in capsys.readouterr().err.splitlines()


# --- the live display and the verdict ------------------------------------------------------------------------


def _check_kinds(**counts):
    return [
        {"kind": kind, "result": "passed", "blocking": blocking, "advisory": advisory, "excepted": 0, "omitted": 0}
        for kind, (blocking, advisory) in counts.items()
    ]


BUILD_PAGE = f"{ORIGIN}/plugins/weather/builds/{RELEASE_ID}"


PLAIN_READY = [
    "package: weather 0.1.0, signed with key ",
    "warning: the package has a single-page app but no locks/spa/package-lock.json; the market blocks an SPA without its lock (pack it again with --spa-lock)",
    f"uploaded weather 0.1.0: release {RELEASE_ID}, state verifying",
    f"status: {ORIGIN}/api/cli{STATUS_PATH}",
    "state: checking",
    "state: ready",
]
DETAIL = {"release_id": RELEASE_ID, "checks": {"policy_version": 2, "reduced": [], "kinds": _check_kinds(static_analysis=(0, 4))}}
VERDICT = [
    "✓ Ready for a version · checks passed under check policy v2",
    "  Findings: 0 blocking · 4 reported  (static analysis 4)",
    f"  Next: epicstaff-plugin market dev versions create weather 0.1.0 --build {RELEASE_ID}",
    f"  Details: {BUILD_PAGE}?tab=checks",
]


def test_without_a_terminal_the_verdict_only_follows_today_s_lines(fake, package, capsys):
    fake[0].answer("GET", STATUS_PATH, _status("checking"), _status("ready"))
    fake[0].answer("GET", f"/developer/releases/{RELEASE_ID}", httpx.Response(200, json=DETAIL))

    assert _upload(package, "--wait") == 0

    output = capsys.readouterr()
    assert "\x1b" not in output.err
    lines = output.err.splitlines()
    assert lines[0].startswith(PLAIN_READY[0])
    assert lines[1:] == PLAIN_READY[1:] + VERDICT
    assert output.out.splitlines()[-1] == "state: ready"


def test_with_json_there_is_no_verdict_and_no_detail_read(fake, package, capsys):
    fake[0].answer("GET", STATUS_PATH, _status("ready"))

    assert _upload(package, "--wait", "--json") == 0

    output = capsys.readouterr()
    assert json.loads(output.out)["data"]["state"] == "ready"
    assert "Ready for a version ·" not in output.err
    assert [request.url.path for request in fake[0].requests] == ["/api/cli/uploads", f"/api/cli{STATUS_PATH}"]


def test_with_json_the_upload_and_the_wait_are_events_on_standard_error(fake, package, capsys):
    fake[0].answer("GET", STATUS_PATH, _status("checking"), _status("checking"), _status("ready"))

    assert _upload(package, "--wait", "--json") == 0

    output = capsys.readouterr()
    assert json.loads(output.out)["data"]["state"] == "ready"
    events = [event for event in map(json.loads, output.err.splitlines()) if event["event"] != "note"]
    names = [event["event"] for event in events]
    assert names[0] == "upload_started" and events[0]["size"] == package.stat().st_size
    assert "upload_progress" in names
    assert names[names.index("uploaded") :] == ["uploaded", "build_state", "build_state", "build_verdict"]
    assert [event["state"] for event in events if event["event"] == "build_state"] == ["checking", "ready"]
    assert events[-1] == {"event": "build_verdict", "release_id": RELEASE_ID, "state": "ready"}


def test_with_json_a_wait_that_runs_out_is_a_wait_stopped_event(fake, package, capsys):
    fake[0].answer("GET", STATUS_PATH, *[_status("checking")] * 20)

    assert _upload(package, "--wait", "--wait-timeout", "1", "--json") == 3

    output = capsys.readouterr()
    assert json.loads(output.out)["error"]["code"] == "outcome_unknown"
    names = [json.loads(line)["event"] for line in output.err.splitlines()]
    assert "wait_stopped" in names and "build_verdict" not in names


def test_on_a_terminal_the_upload_and_the_wait_are_drawn_live_and_the_package_is_sent_unchanged(fake, package, monkeypatch, capsys):
    screen = io.StringIO()
    monkeypatch.setattr(progress, "live_terminal", lambda stream, **_: LiveTerminal(stream=screen, color=False, symbols=UNICODE_SYMBOLS))
    fake[0].answer("GET", STATUS_PATH, _status("checking"), _status("failed", failure={"code": "check_failed", "message": "x"}))

    assert _upload(package, "--wait") == 1

    drawn = screen.getvalue()
    size = progress.size_text(package.stat().st_size)
    assert f"✓ Uploaded  {size} in 0s\n" in drawn
    assert "✓ Uploaded ─── ✓ Verifying ─── ✗ Checking ─── ○ Ready  Check failed\n" in drawn
    assert drawn.endswith(SHOW_CURSOR)
    assert "state: " not in capsys.readouterr().err
    upload_request = fake[0].requests[0]
    assert multipart_parts(upload_request)["package"][2] == package.read_bytes()


# --- builds status ------------------------------------------------------------------------------------------


def test_builds_status_shows_one_read(fake, capsys):
    fake[0].answer(
        "GET",
        STATUS_PATH,
        _status("in_review", checks={"verdict": "passed", "counts": {"high": 0, "medium": 2}}, review={"reasons": ["uploaded_package"]}),
    )

    assert _build_status() == 0

    assert capsys.readouterr().out.splitlines() == [
        f"release: {RELEASE_ID}",
        "plugin: weather 0.1.0",
        "state: in_review",
        "checks: passed (high 0, medium 2)",
        "review: uploaded_package",
    ]
    assert [str(request.url) for request in fake[0].requests] == [f"{ORIGIN}/api/cli{STATUS_PATH}"]


@pytest.mark.parametrize(
    "answered",
    ["\x1b]52;c;ZWNobyBvd25lZA==\x07", "other-release", RELEASE_ID.upper()],
    ids=["terminal escape", "another release", "same id in another case"],
)
def test_a_status_for_another_release_is_refused_and_not_printed(fake, answered, capsys):
    fake[0].answer("GET", STATUS_PATH, _status("published", release_id=answered))

    assert _build_status() == 1

    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == "epicstaff-plugin: answer_invalid: the market answered with the status of another release\n"


def test_builds_status_of_an_upload_that_is_not_yours_is_refused(fake, capsys):
    fake[0].answer("GET", STATUS_PATH, error(404, "not_found", "No such upload."))

    assert _build_status() == 1

    assert capsys.readouterr().err == "epicstaff-plugin: not_found: No such upload.\n"


@pytest.mark.parametrize("release_id", ["../whoami", "a/b", "", "x" * 65, "_x", "a b"])
def test_builds_status_refuses_a_release_id_out_of_its_form(fake, release_id, capsys):
    assert _build_status(release_id) == 2

    assert fake[0].requests == []


# --- keys proof ------------------------------------------------------------------------------------------------

DEVELOPER = "0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f"
CHALLENGE = f"market-key-proof origin={ORIGIN} developer={DEVELOPER} nonce={'5f' * 32}"


def _key_proof(*options):
    return main(["market", "dev", "keys", "proof", *options])


@pytest.mark.parametrize("how", ["file", "argument", "stdin"])
def test_key_proof_prints_a_proof_of_the_challenge_and_says_what_it_binds(developer_key, tmp_path, monkeypatch, how, capsys):
    challenge_file = tmp_path / "key-proof.challenge"
    challenge_file.write_text(CHALLENGE + "\n")
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO((CHALLENGE + "\n").encode())))
    source = {
        "file": ["--challenge-file", str(challenge_file)],
        "argument": ["--challenge", CHALLENGE],
        "stdin": ["--challenge", "-"],
    }[how]

    assert _key_proof("--key", str(developer_key[0]), *source) == 0

    output = capsys.readouterr()
    proof = SignatureFile.from_text(output.out)
    assert proof.trusted_comment == CHALLENGE
    assert proof.verifies_with(developer_key[1], (CHALLENGE + "\n").encode())
    assert output.err.splitlines()[:2] == [
        f"signed the key proof for developer {DEVELOPER} at {ORIGIN} with key "
        f"{developer_key[1].display_id} ({developer_key[1].fingerprint})",
        f"public key: {developer_key[1].to_text()}",
    ]


@pytest.mark.parametrize(
    "challenge",
    ["sign this", CHALLENGE.replace(ORIGIN, "http://market.example.com"), CHALLENGE + "\n" + CHALLENGE, "x" * 5000],
    ids=["not a challenge", "plain http market", "two lines", "too long"],
)
def test_key_proof_refuses_text_that_is_not_a_market_challenge(developer_key, tmp_path, challenge, capsys):
    challenge_file = tmp_path / "key-proof.challenge"
    challenge_file.write_text(challenge)

    assert _key_proof("--key", str(developer_key[0]), "--challenge-file", str(challenge_file)) == 2

    output = capsys.readouterr()
    assert output.out == ""
    assert "challenge" in output.err


def test_key_proof_with_an_encrypted_key_points_to_minisign(capsys):
    assert _key_proof("--key", str(MINISIGN_FIXTURES / "encrypted.key"), "--challenge", CHALLENGE) == 2

    assert "sign with the minisign tool instead" in capsys.readouterr().err


def test_key_proof_of_a_missing_challenge_file_is_a_usage_error(developer_key, tmp_path, capsys):
    missing = tmp_path / "missing.challenge"

    assert _key_proof("--key", str(developer_key[0]), "--challenge-file", str(missing)) == 2

    assert f"cannot read the challenge {missing}" in capsys.readouterr().err


def test_key_proof_names_standard_input_when_it_cannot_be_read(developer_key, monkeypatch, capsys):
    class Unreadable:
        def read(self, size):
            raise OSError(5, "Input/output error")

    monkeypatch.setattr("sys.stdin", type("Stdin", (), {"buffer": Unreadable()})())

    assert _key_proof("--key", str(developer_key[0]), "--challenge", "-") == 2

    assert "cannot read the challenge from standard input: Input/output error" in capsys.readouterr().err


@pytest.mark.parametrize(
    "options",
    [[], ["--challenge", CHALLENGE, "--challenge-file", "key-proof.challenge"]],
    ids=["neither", "both"],
)
def test_key_proof_takes_exactly_one_challenge(developer_key, options, capsys):
    with pytest.raises(SystemExit) as exited:
        _key_proof("--key", str(developer_key[0]), *options)

    assert exited.value.code == 2
