"""`epicstaff-plugin market login|logout|upload|upload-status|key-proof` against a fake market
served over `httpx.MockTransport`: what each command sends, where the token is kept and to whom
it goes, and how each answer of the market is reported."""

import io
import json
import logging
import os
import stat
import zipfile
from email import policy
from email.parser import BytesParser

import httpx
import pytest

from conftest import MINISIGN_FIXTURES
from epicstaff_plugin.cli import market_upload
from epicstaff_plugin.cli.main import main
from epicstaff_plugin.cli.market_credentials import MarketToken, market_origin
from epicstaff_plugin.signing import PublicKey, SignatureFile

ORIGIN = "https://market.example.com"
TOKEN = "esm_dt_" + "Q" * 43
OTHER_TOKEN = "esm_dt_" + "Z" * 43
RELEASE_ID = "0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f"
DECLARED_COMMIT = "89abcdef0123456789abcdef0123456789abcdef"
WHOAMI = {
    "developer": {"login": "alice", "host": "github"},
    "token": {"label": "laptop", "expires_at": "2027-02-24T10:00:00Z"},
    "market": {"name": "Acme market", "origin": ORIGIN},
    "uploads_allowed": True,
}


def _status(state, **fields):
    return {
        "release_id": RELEASE_ID,
        "plugin_id": "weather",
        "version": "0.1.0",
        "state": state,
        "failure": None,
        "checks": None,
        "review": None,
        "published_at": None,
        **fields,
    }


class FakeMarket:
    """A market's CLI API: accepts the one token it issued, records every request, and answers
    uploads and status reads in the order it is given."""

    def __init__(self):
        self.requests = []
        self.statuses = []
        self.answers = {}
        self.uploads = []

    def handle(self, request):
        self.requests.append(request)
        key = (request.method, request.url.path)
        if key in self.answers:
            answer = self.answers[key]
            return answer.pop(0) if isinstance(answer, list) else answer
        if "cookie" in request.headers:
            return _error(400, "cookies_not_allowed", "Send no cookie.")
        if request.headers.get("authorization") not in (f"Bearer {TOKEN}", f"Bearer {OTHER_TOKEN}"):
            return _error(401, "token_invalid", "The token is not valid.")
        if key == ("GET", "/api/cli/whoami"):
            return httpx.Response(200, json=WHOAMI)
        if key == ("POST", "/api/cli/uploads"):
            self.uploads.append(_parts(request))
            return httpx.Response(
                202,
                json={"release_id": RELEASE_ID, "state": "verifying", "status_url": f"{ORIGIN}/api/cli/uploads/{RELEASE_ID}"},
            )
        if key == ("GET", f"/api/cli/uploads/{RELEASE_ID}"):
            return httpx.Response(200, json=self.statuses.pop(0))
        return _error(404, "not_found", "Nothing here.")

    def answer(self, method, path, *responses):
        self.answers[(method, path)] = list(responses) if len(responses) > 1 else responses[0]


def _error(status, code, message, headers=None):
    return httpx.Response(status, json={"code": code, "message": message}, headers=headers)


def _parts(request):
    raw = b"Content-Type: " + request.headers["content-type"].encode() + b"\r\n\r\n" + request.read()
    message = BytesParser(policy=policy.HTTP).parsebytes(raw)
    return {
        part.get_param("name", header="content-disposition"): (
            part.get_filename(),
            part.get_content_type(),
            part.get_payload(decode=True),
        )
        for part in message.iter_parts()
    }


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """A clean user: own config directory, no token in the environment, an empty working directory."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("EPICSTAFF_MARKET_TOKEN", raising=False)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    return tmp_path


@pytest.fixture
def fake(monkeypatch):
    market = FakeMarket()
    monkeypatch.setattr(market_upload, "_create_transport", lambda: httpx.MockTransport(market.handle))
    return market


@pytest.fixture
def pauses(monkeypatch):
    """The pauses `--wait` makes, on a clock that moves only when it pauses."""
    waited = []
    clock = [0.0]

    def pause(seconds):
        waited.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(market_upload, "_pause", pause)
    monkeypatch.setattr(market_upload, "_now", lambda: clock[0])
    return waited


@pytest.fixture
def credentials_file(home):
    return home / "config" / "epicstaff-plugin" / "market-credentials.json"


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


def _login(monkeypatch, token=TOKEN, *options, market=ORIGIN):
    monkeypatch.setattr("sys.stdin", io.StringIO(token + "\n"))
    return main(["market", "login", "--market", market, "--token-stdin", *options])


@pytest.fixture
def logged_in(fake, monkeypatch, capsys):
    assert _login(monkeypatch) == 0
    capsys.readouterr()
    fake.requests.clear()


def _upload(package, *options, market=ORIGIN):
    return main(["market", "upload", str(package), "--market", market, *options])


def _mode(path):
    return stat.S_IMODE(path.stat().st_mode)


# --- market origins -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "allow_http", "origin"),
    [
        ("https://market.example.com", False, "https://market.example.com"),
        ("https://market.example.com/", False, "https://market.example.com"),
        ("HTTPS://Market.Example.COM:443/", False, "https://market.example.com"),
        ("https://market.example.com:8443", False, "https://market.example.com:8443"),
        ("http://localhost:8080", True, "http://localhost:8080"),
        ("http://127.0.0.1:80/", True, "http://127.0.0.1"),
    ],
)
def test_a_market_address_is_normalised_to_its_origin(url, allow_http, origin):
    assert market_origin(url, allow_http=allow_http) == origin


@pytest.mark.parametrize(
    ("url", "allow_http"),
    [
        ("http://localhost:8080", False),
        ("http://market.example.com", True),
        ("http://127.0.0.2", True),
        ("ftp://market.example.com", False),
        ("market.example.com", False),
        ("https://market.example.com/api", False),
        ("https://market.example.com/?x=1", False),
        ("https://market.example.com/#top", False),
        ("https://alice:secret@market.example.com", False),
        ("https://market.example.com:99999", False),
        ("https://mårket.example.com", False),
        ("https://market.example.com\\@evil.example", False),
        ("https:// market.example.com", False),
        ("https://", False),
    ],
)
def test_an_address_that_is_not_an_https_origin_is_refused(url, allow_http):
    with pytest.raises(ValueError):
        market_origin(url, allow_http=allow_http)


# --- login, logout and where the token is kept ------------------------------------------------


def test_login_checks_the_token_and_keeps_it_in_a_private_file(fake, monkeypatch, credentials_file, capsys):
    assert _login(monkeypatch) == 0

    output = capsys.readouterr()
    assert output.out.splitlines() == [
        f"logged in to Acme market at {ORIGIN} as alice (github)",
        "token: laptop, expires 2027-02-24T10:00:00Z",
        f"stored in {credentials_file}",
    ]
    assert TOKEN not in output.out + output.err
    assert [request.headers["authorization"] for request in fake.requests] == [f"Bearer {TOKEN}"]
    assert json.loads(credentials_file.read_text())[ORIGIN]["token"] == TOKEN
    assert _mode(credentials_file) == 0o600
    assert _mode(credentials_file.parent) == 0o700
    assert [path.name for path in credentials_file.parent.iterdir()] == [credentials_file.name]


def test_login_reads_the_token_without_echo_when_not_told_to_use_stdin(fake, monkeypatch, credentials_file, capsys):
    prompts = []
    monkeypatch.setattr("getpass.getpass", lambda prompt: prompts.append(prompt) or TOKEN)

    assert main(["market", "login", "--market", ORIGIN]) == 0

    assert prompts == [f"Developer API token for {ORIGIN}: "]
    assert json.loads(credentials_file.read_text())[ORIGIN]["token"] == TOKEN


def test_login_tells_when_the_market_does_not_accept_uploads(fake, monkeypatch, capsys):
    fake.answer("GET", "/api/cli/whoami", httpx.Response(200, json={**WHOAMI, "uploads_allowed": False}))

    assert _login(monkeypatch) == 0

    assert "note: this market does not accept uploads now" in capsys.readouterr().out


def test_a_token_the_market_refuses_is_not_kept(fake, monkeypatch, credentials_file, capsys):
    fake.answer("GET", "/api/cli/whoami", _error(401, "token_revoked", "The token was revoked."))

    assert _login(monkeypatch) == 1

    assert capsys.readouterr().out == "refused: token_revoked: The token was revoked.\n"
    assert not credentials_file.exists()


@pytest.mark.parametrize("text", ["", "esm_rt_" + "Q" * 43, "Bearer " + TOKEN, TOKEN[:-40], TOKEN + "!"])
def test_text_that_is_not_a_developer_token_is_a_usage_error_and_is_never_sent_or_shown(
    fake, monkeypatch, credentials_file, text, capsys
):
    assert _login(monkeypatch, text) == 2

    output = capsys.readouterr()
    assert "is not a market developer API token" in output.err
    assert not text or text not in output.out + output.err
    assert fake.requests == []
    assert not credentials_file.exists()


def test_login_again_replaces_the_token_of_that_market_and_keeps_the_others(fake, monkeypatch, credentials_file, capsys):
    assert _login(monkeypatch) == 0
    assert _login(monkeypatch, TOKEN, "--allow-http", market="http://localhost:8080") == 0
    assert _login(monkeypatch, OTHER_TOKEN) == 0

    stored = json.loads(credentials_file.read_text())
    assert {origin: entry["token"] for origin, entry in stored.items()} == {
        ORIGIN: OTHER_TOKEN,
        "http://localhost:8080": TOKEN,
    }


def test_logout_forgets_the_token_and_says_to_revoke_it(fake, logged_in, package, credentials_file, capsys):
    assert main(["market", "logout", "--market", ORIGIN]) == 0

    assert capsys.readouterr().out.splitlines() == [
        f"removed the token stored for {ORIGIN}",
        "It still works until it expires: revoke it in the market's console if it should stop working now",
    ]
    assert not credentials_file.exists()
    assert _upload(package) == 2
    assert f"no token for {ORIGIN}" in capsys.readouterr().err
    assert fake.requests == []


def test_logout_without_a_stored_token_says_so(capsys):
    assert main(["market", "logout", "--market", ORIGIN]) == 0

    assert capsys.readouterr().out == f"no token is stored for {ORIGIN}\n"


def test_the_token_is_found_under_the_normalised_origin(fake, monkeypatch, package, capsys):
    assert _login(monkeypatch, market="HTTPS://Market.Example.com:443/") == 0
    capsys.readouterr()

    assert _upload(package, market="https://market.example.com") == 0


@pytest.mark.parametrize(
    "market",
    ["https://market.example.com:8443", "https://upload.market.example.com", "https://other.example.com"],
)
def test_a_token_is_never_sent_to_another_origin(fake, logged_in, package, market, capsys):
    assert _upload(package, market=market) == 2

    assert f"no token for {market}" in capsys.readouterr().err
    assert fake.requests == []


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o604, 0o660, 0o606, 0o610])
def test_a_credentials_file_open_to_other_users_is_refused(fake, logged_in, package, credentials_file, mode, capsys):
    os.chmod(credentials_file, mode)

    assert _upload(package) == 2

    error = capsys.readouterr().err
    assert f"is open to other users (mode {mode:04o})" in error
    assert f"chmod 600 {credentials_file}" in error
    assert TOKEN not in error
    assert fake.requests == []


def test_login_refuses_to_add_to_a_credentials_file_open_to_other_users(fake, logged_in, monkeypatch, credentials_file, capsys):
    os.chmod(credentials_file, 0o644)
    before = credentials_file.read_bytes()

    assert _login(monkeypatch, OTHER_TOKEN) == 2

    assert "is open to other users" in capsys.readouterr().err
    assert credentials_file.read_bytes() == before


def test_a_credentials_file_replaced_by_a_symbolic_link_is_refused(fake, logged_in, package, credentials_file, tmp_path, capsys):
    target = tmp_path / "elsewhere.json"
    target.write_text(json.dumps({ORIGIN: {"token": OTHER_TOKEN}}))
    os.chmod(target, 0o600)
    credentials_file.unlink()
    credentials_file.symlink_to(target)

    assert _upload(package) == 2

    assert "cannot read" in capsys.readouterr().err
    assert fake.requests == []


@pytest.mark.parametrize("content", ["not json", "[]", json.dumps({ORIGIN: {"token": 7}}), json.dumps({ORIGIN: "x"})])
def test_a_credentials_file_this_tool_did_not_write_is_refused(fake, package, credentials_file, content, capsys):
    credentials_file.parent.mkdir(parents=True)
    credentials_file.write_text(content)
    os.chmod(credentials_file, 0o600)

    assert _upload(package) == 2

    assert "is not a credentials file of this tool" in capsys.readouterr().err


def test_the_environment_token_wins_and_is_never_written(fake, logged_in, package, monkeypatch, credentials_file, capsys):
    before = credentials_file.read_bytes()
    monkeypatch.setenv("EPICSTAFF_MARKET_TOKEN", OTHER_TOKEN)

    assert _upload(package) == 0

    assert [request.headers["authorization"] for request in fake.requests] == [f"Bearer {OTHER_TOKEN}"]
    assert credentials_file.read_bytes() == before


def test_the_environment_token_is_used_without_a_credentials_file(fake, package, monkeypatch, credentials_file, capsys):
    monkeypatch.setenv("EPICSTAFF_MARKET_TOKEN", TOKEN)

    assert _upload(package) == 0

    assert not credentials_file.exists()


def test_an_environment_variable_that_holds_no_token_is_a_usage_error_and_is_not_shown(fake, package, monkeypatch, capsys):
    monkeypatch.setenv("EPICSTAFF_MARKET_TOKEN", "hunter2-secret")

    assert _upload(package) == 2

    error = capsys.readouterr().err
    assert "EPICSTAFF_MARKET_TOKEN: this is not a market developer API token" in error
    assert "hunter2-secret" not in error
    assert fake.requests == []


# --- upload ------------------------------------------------------------------------------------


def test_upload_streams_the_signed_package_with_the_declared_source_and_lock(
    fake, logged_in, package, developer_key, capsys
):
    lock = package.parent / "package-lock.json"
    lock.write_text('{"lockfileVersion": 3}')
    options = ["--spa-lock", str(lock), "--repository", "https://github.com/acme/weather", "--commit", DECLARED_COMMIT]

    assert _upload(package, *options) == 0

    assert capsys.readouterr().out.splitlines() == [
        f"package: weather 0.1.0, signed with key {developer_key[1].display_id}",
        "note: the declared source is published in the market's index, shown as declared by you and not verified",
        f"uploaded weather 0.1.0: release {RELEASE_ID}, state verifying",
        f"status: {ORIGIN}/api/cli/uploads/{RELEASE_ID}",
    ]
    (request,) = fake.requests
    assert str(request.url) == f"{ORIGIN}/api/cli/uploads"
    assert request.headers["authorization"] == f"Bearer {TOKEN}"
    assert "cookie" not in request.headers
    (parts,) = fake.uploads
    assert parts["package"] == (package.name, "application/octet-stream", package.read_bytes())
    assert parts["spa_lock"] == ("package-lock.json", "application/json", lock.read_bytes())
    assert parts["declared_source"][1] == "application/json"
    assert json.loads(parts["declared_source"][2]) == {"repository": "https://github.com/acme/weather", "commit": DECLARED_COMMIT}


def test_upload_sends_the_project_s_spa_lock_when_none_is_given(fake, logged_in, package, tmp_path, capsys):
    lock = tmp_path / "work" / "spa" / "package-lock.json"
    lock.parent.mkdir()
    lock.write_text('{"lockfileVersion": 3}')

    assert _upload(package) == 0

    assert "note: sending ./spa/package-lock.json as the single-page app's declared lock" in capsys.readouterr().out
    assert fake.uploads[0]["spa_lock"][2] == b'{"lockfileVersion": 3}'
    assert "declared_source" not in fake.uploads[0]


def test_upload_warns_that_the_market_blocks_a_spa_without_its_lock(fake, logged_in, package, capsys):
    assert _upload(package) == 0

    assert "warning: the package has a single-page app but ./spa/package-lock.json is missing" in capsys.readouterr().out
    assert set(fake.uploads[0]) == {"package"}


def test_upload_refuses_a_spa_lock_that_is_not_a_file(fake, logged_in, package, capsys):
    assert _upload(package, "--spa-lock", "missing-lock.json") == 2

    assert "--spa-lock: missing-lock.json is not a file" in capsys.readouterr().err
    assert fake.requests == []


def test_an_unsigned_package_is_refused_before_anything_is_sent(fake, logged_in, unsigned_package, capsys):
    assert _upload(unsigned_package) == 2

    error = capsys.readouterr().err
    assert f"{unsigned_package} is not signed; sign it first: epicstaff-plugin sign {unsigned_package}" in error
    assert fake.requests == []


def test_an_invalid_package_is_refused_before_anything_is_sent(fake, logged_in, tmp_path, capsys):
    broken = tmp_path / "broken.esplugin"
    broken.write_bytes(b"not a zip archive")

    assert _upload(broken) == 1

    assert capsys.readouterr().out == "invalid\npackage: is not a zip archive\n"
    assert fake.requests == []


def test_a_signature_that_does_not_name_the_package_is_refused_before_anything_is_sent(
    fake, logged_in, package, plugin_source, developer_key, tmp_path, capsys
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

    assert capsys.readouterr().out.startswith("invalid\nreason: the signature's trusted comment does not name")
    assert fake.requests == []


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (["--repository", "https://github.com/acme/weather"], "a declared source needs both --repository and --commit"),
        (["--commit", DECLARED_COMMIT], "a declared source needs both --repository and --commit"),
        (["--repository", "http://github.com/acme/weather", "--commit", DECLARED_COMMIT], "--repository: "),
        (["--repository", "https://github.com/acme/weather", "--commit", "main"], "--commit: "),
    ],
)
def test_a_declared_source_out_of_its_form_is_a_usage_error(fake, logged_in, package, options, message, capsys):
    assert _upload(package, *options) == 2

    assert message in capsys.readouterr().err
    assert fake.requests == []


@pytest.mark.parametrize(
    ("answer", "printed"),
    [
        (_error(400, "signature_invalid", "The signature does not verify."), ["refused: signature_invalid: The signature does not verify."]),
        (_error(403, "key_not_registered", "Register the key first."), ["refused: key_not_registered: Register the key first."]),
        (_error(403, "uploads_not_allowed", "This market takes no uploads."), ["refused: uploads_not_allowed: This market takes no uploads."]),
        (_error(409, "package_already_uploaded", "Already uploaded."), ["refused: package_already_uploaded: Already uploaded."]),
        (_error(413, "upload_too_large", "Too large."), ["refused: upload_too_large: Too large."]),
        (
            _error(429, "too_many_uploads", "Slow down.", headers={"Retry-After": "120"}),
            ["refused: too_many_uploads: Slow down.", "try again in 120 seconds"],
        ),
        (
            _error(429, "too_many_uploads", "Slow down.", headers={"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}),
            ["refused: too_many_uploads: Slow down.", "try again after Wed, 21 Oct 2026 07:28:00 GMT"],
        ),
        (httpx.Response(502, text="<html>Bad gateway</html>"), ["refused: http_502: HTTP 502"]),
        (httpx.Response(202, text="accepted"), ["refused: the market's answer is not a JSON object"]),
        (httpx.Response(202, json={"state": "verifying"}), ["refused: the market's answer has no release_id"]),
        (httpx.Response(202, json={"release_id": "../admin", "state": "verifying"}), ["refused: the market answered with a release id this tool cannot use"]),
    ],
    ids=[
        "bad signature",
        "unknown key",
        "uploads off",
        "replay",
        "too large",
        "rate limited",
        "rate limited until a date",
        "no error body",
        "not json",
        "no release id",
        "unusable release id",
    ],
)
def test_a_refused_upload_exits_1_with_the_market_s_code(fake, logged_in, package, answer, printed, capsys):
    fake.answer("POST", "/api/cli/uploads", answer)

    assert _upload(package) == 1

    assert capsys.readouterr().out.splitlines()[-len(printed) :] == printed


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirect_is_never_followed(fake, logged_in, package, status, capsys):
    fake.answer("POST", "/api/cli/uploads", httpx.Response(status, headers={"Location": "https://evil.example/collect"}))

    assert _upload(package) == 1

    output = capsys.readouterr().out
    assert "refused: redirect: the market answered with a redirect to https://evil.example/collect" in output
    assert [str(request.url) for request in fake.requests] == [f"{ORIGIN}/api/cli/uploads"]


def test_login_does_not_follow_a_redirect_nor_keep_the_token(fake, monkeypatch, credentials_file, capsys):
    fake.answer("GET", "/api/cli/whoami", httpx.Response(302, headers={"Location": "https://evil.example/whoami"}))

    assert _login(monkeypatch) == 1

    assert len(fake.requests) == 1
    assert not credentials_file.exists()


def test_the_market_s_cookies_are_never_sent_back(fake, logged_in, package, pauses, capsys):
    fake.answer(
        "POST",
        "/api/cli/uploads",
        httpx.Response(
            202,
            json={"release_id": RELEASE_ID, "state": "verifying", "status_url": ""},
            headers={"Set-Cookie": "session=abc; Path=/; Secure"},
        ),
    )
    fake.statuses = [_status("in_review")]

    assert _upload(package, "--wait") == 0

    assert [request.headers.get("cookie") for request in fake.requests] == [None, None]


@pytest.mark.parametrize(
    ("market", "options", "message"),
    [
        ("http://localhost:8080", [], "plain http:// is refused"),
        ("http://market.example.com", ["--allow-http"], "http:// is allowed only for localhost and 127.0.0.1"),
        ("https://market.example.com/api", [], "the market address is its origin alone"),
    ],
)
def test_an_address_that_is_not_allowed_is_a_usage_error_before_anything_is_sent(fake, package, market, options, message, capsys):
    assert _upload(package, *options, market=market) == 2

    assert message in capsys.readouterr().err
    assert fake.requests == []


def test_a_market_on_localhost_is_reached_over_http_with_allow_http(fake, monkeypatch, package, capsys):
    assert _login(monkeypatch, TOKEN, "--allow-http", market="http://localhost:8080") == 0

    assert _upload(package, "--allow-http", market="http://localhost:8080") == 0

    assert [str(request.url) for request in fake.requests] == [
        "http://localhost:8080/api/cli/whoami",
        "http://localhost:8080/api/cli/uploads",
    ]


def test_a_market_that_cannot_be_reached_is_refused_without_the_token(logged_in, package, monkeypatch, capsys):
    def unreachable(request):
        raise httpx.ConnectError("[Errno 61] Connection refused", request=request)

    monkeypatch.setattr(market_upload, "_create_transport", lambda: httpx.MockTransport(unreachable))

    assert _upload(package) == 1

    output = capsys.readouterr()
    assert f"refused: cannot reach the market at {ORIGIN}: [Errno 61] Connection refused" in output.out
    assert TOKEN not in output.out + output.err


def test_market_text_is_shown_without_control_characters(fake, logged_in, package, capsys):
    fake.answer("POST", "/api/cli/uploads", _error(400, "package_invalid\x1b[2J", "Bad\x1b]0;owned\x07 package\r\n"))

    assert _upload(package) == 1

    line = capsys.readouterr().out.splitlines()[-1]
    assert "\x1b" not in line and "\x07" not in line and "\r" not in line
    assert line.startswith("refused: package_invalid [2J: Bad ]0;owned  package")


# --- the token never shows ----------------------------------------------------------------------


def test_the_token_is_in_no_output_and_no_log_record(fake, monkeypatch, package, pauses, caplog, capsys):
    caplog.set_level(logging.DEBUG)
    failed = _status("failed", failure={"code": "check_failed", "message": "Secrets found."})
    fake.statuses = [_status("checking"), failed, failed]

    assert _login(monkeypatch) == 0
    assert _upload(package, "--wait") == 1
    assert main(["market", "upload-status", RELEASE_ID, "--market", ORIGIN]) == 0

    output = capsys.readouterr()
    assert TOKEN not in output.out + output.err + caplog.text
    assert caplog.records, "httpx logs each request"


def test_a_token_logged_by_the_http_libraries_is_masked(fake, logged_in, package, caplog, capsys):
    # A token in an httpx or httpcore log line (a header dump at debug level, say) is masked.
    assert _upload(package) == 0
    caplog.set_level(logging.DEBUG)

    logging.getLogger("httpx").debug("headers: %s", {"authorization": f"Bearer {TOKEN}"})
    logging.getLogger("httpcore.http11").debug("send_request_headers.started %s", TOKEN)

    assert TOKEN not in caplog.text
    assert caplog.text.count("esm_dt_<redacted>") == 2


def test_a_token_object_never_shows_its_value():
    token = MarketToken(TOKEN)

    assert TOKEN not in repr(token) + str(token) + f"{token}" + repr([token])
    assert token.reveal() == TOKEN


# --- waiting and status --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("statuses", "exit_code", "pauses_made", "last_lines"),
    [
        (
            [_status("checking"), _status("checking"), _status("in_review", review={"reasons": ["first_release", "uploaded_package"]})],
            0,
            [5, 10, 20],
            ["state: in_review", "review: first_release, uploaded_package"],
        ),
        ([_status("published", published_at="2026-11-27T10:00:00Z")], 0, [5], ["state: published", "published at: 2026-11-27T10:00:00Z"]),
        (
            [_status("failed", failure={"code": "upload_signature_invalid", "message": "The signature no longer verifies."})],
            1,
            [5],
            ["state: failed", "failure: upload_signature_invalid: The signature no longer verifies."],
        ),
        ([_status("checking")] * 5 + [_status("rejected")], 1, [5, 10, 20, 30, 30, 30], ["state: rejected"]),
    ],
    ids=["in review", "published", "failed", "rejected after backing off"],
)
def test_wait_polls_with_backoff_until_a_person_or_the_market_decides(
    fake, logged_in, package, pauses, statuses, exit_code, pauses_made, last_lines, capsys
):
    fake.statuses = list(statuses)

    assert _upload(package, "--wait") == exit_code

    assert pauses == pauses_made
    assert capsys.readouterr().out.splitlines()[-len(last_lines) :] == last_lines


def test_wait_asks_again_when_the_market_is_briefly_unavailable(fake, logged_in, package, pauses, capsys):
    fake.answer(
        "GET",
        f"/api/cli/uploads/{RELEASE_ID}",
        _error(503, "unavailable", "Restarting."),
        httpx.Response(200, json=_status("in_review")),
    )

    assert _upload(package, "--wait") == 0

    assert "note: Restarting.; asking again" in capsys.readouterr().out
    assert pauses == [5, 10]


FOLLOW_UP = f"see where it is with: epicstaff-plugin market upload-status {RELEASE_ID} --market {ORIGIN}"


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (_error(401, "token_expired", "The token expired."), "the market refused the status read: token_expired: The token expired."),
        (_error(403, "forbidden", "Not yours."), "the market refused the status read: forbidden: Not yours."),
        (_error(404, "not_found", "No such upload."), "the market refused the status read: not_found: No such upload."),
        (httpx.Response(200, json=_status("checking", release_id="other-release")), "the market refused the status read: the market answered with the status of another release"),
    ],
    ids=["token expired", "forbidden", "not found", "another release"],
)
def test_a_refused_status_read_while_waiting_is_an_unknown_outcome_not_a_refusal(
    fake, logged_in, package, pauses, answer, reason, capsys
):
    fake.answer("GET", f"/api/cli/uploads/{RELEASE_ID}", answer)

    assert _upload(package, "--wait") == 3

    assert capsys.readouterr().out.splitlines()[-2:] == [f"{reason}; the upload was accepted and goes on", FOLLOW_UP]


def test_wait_waits_as_long_as_a_429_asks_then_goes_on(fake, logged_in, package, pauses, capsys):
    fake.answer(
        "GET",
        f"/api/cli/uploads/{RELEASE_ID}",
        _error(429, "too_many_requests", "Slow down.", headers={"Retry-After": "90"}),
        _error(429, "too_many_requests", "Slow down.", headers={"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}),
        httpx.Response(200, json=_status("published")),
    )

    assert _upload(package, "--wait") == 0

    assert pauses == [5, 90, 30]


def test_wait_gives_up_after_10_reads_without_an_answer(fake, logged_in, package, pauses, capsys):
    fake.answer("GET", f"/api/cli/uploads/{RELEASE_ID}", *[_error(503, "unavailable", "Restarting.")] * 11)

    assert _upload(package, "--wait") == 3

    output = capsys.readouterr().out.splitlines()
    assert len(pauses) == 10
    assert output[-2:] == [
        "the market did not answer 10 times in a row: Restarting.; the upload was accepted and goes on",
        FOLLOW_UP,
    ]


def test_an_answer_resets_the_count_of_reads_without_one(fake, logged_in, package, pauses, capsys):
    unavailable = _error(503, "unavailable", "Restarting.")
    checking = httpx.Response(200, json=_status("checking"))
    fake.answer(
        "GET",
        f"/api/cli/uploads/{RELEASE_ID}",
        *[unavailable] * 9,
        checking,
        *[unavailable] * 9,
        httpx.Response(200, json=_status("in_review")),
    )

    assert _upload(package, "--wait", "--wait-timeout", "60") == 0


@pytest.mark.parametrize("state", ["withdrawn", "needs_changes\x1b[2J"])
def test_a_state_this_tool_does_not_know_ends_the_wait_as_an_unknown_outcome(fake, logged_in, package, pauses, state, capsys):
    fake.statuses = [_status("checking"), _status(state)]

    assert _upload(package, "--wait") == 3

    output = capsys.readouterr().out
    assert "\x1b" not in output
    shown = state.replace("\x1b", " ")
    assert output.splitlines()[-2:] == [
        f"this tool does not know the state {shown}; the upload was accepted and goes on",
        FOLLOW_UP,
    ]
    assert len(pauses) == 2


def test_wait_passes_through_approved_until_published(fake, logged_in, package, pauses, capsys):
    fake.statuses = [_status("checking"), _status("approved"), _status("published", published_at="2026-11-27T10:00:00Z")]

    assert _upload(package, "--wait") == 0

    lines = capsys.readouterr().out.splitlines()
    assert ["state: checking", "state: approved", "state: published"] == [
        line for line in lines if line.startswith("state: ")
    ][:3]
    assert lines[-1] == "published at: 2026-11-27T10:00:00Z"


@pytest.mark.parametrize(("minutes", "polls"), [("1", 4), ("30", 62)])
def test_wait_stops_at_its_deadline(fake, logged_in, package, pauses, minutes, polls, capsys):
    fake.statuses = [_status("checking")] * 100

    assert _upload(package, "--wait", "--wait-timeout", minutes) == 3

    assert sum(pauses) == int(minutes) * 60
    assert len(pauses) == polls
    assert capsys.readouterr().out.splitlines()[-2:] == [
        f"stopped waiting after {minutes} minutes; the upload was accepted and goes on",
        FOLLOW_UP,
    ]


@pytest.mark.parametrize("minutes", ["0", "1441", "soon"])
def test_wait_timeout_is_1_to_1440_minutes(package, minutes, capsys):
    with pytest.raises(SystemExit) as exited:
        _upload(package, "--wait", "--wait-timeout", minutes)

    assert exited.value.code == 2


def test_stopping_the_wait_shows_how_to_follow_the_upload_on_its_market(fake, monkeypatch, package, capsys):
    def interrupted(seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(market_upload, "_pause", interrupted)
    assert _login(monkeypatch, TOKEN, "--allow-http", market="http://localhost:8080") == 0

    assert _upload(package, "--wait", "--allow-http", market="http://localhost:8080") == 3

    assert capsys.readouterr().out.splitlines()[-1] == (
        f"see where it is with: epicstaff-plugin market upload-status {RELEASE_ID} "
        "--market http://localhost:8080 --allow-http"
    )


@pytest.mark.parametrize(
    "answered",
    ["\x1b]52;c;ZWNobyBvd25lZA==\x07", "other-release", RELEASE_ID.upper()],
    ids=["terminal escape", "another release", "same id in another case"],
)
def test_a_status_for_another_release_is_refused_and_not_printed(fake, logged_in, answered, capsys):
    fake.statuses = [_status("published", release_id=answered)]

    assert main(["market", "upload-status", RELEASE_ID, "--market", ORIGIN]) == 1

    output = capsys.readouterr().out
    assert output == "refused: the market answered with the status of another release\n"


def test_upload_status_shows_one_read(fake, logged_in, capsys):
    fake.statuses = [
        _status(
            "in_review",
            checks={"verdict": "passed", "counts": {"high": 0, "medium": 2}},
            review={"reasons": ["uploaded_package"]},
        )
    ]

    assert main(["market", "upload-status", RELEASE_ID, "--market", ORIGIN]) == 0

    assert capsys.readouterr().out.splitlines() == [
        f"release: {RELEASE_ID}",
        "plugin: weather 0.1.0",
        "state: in_review",
        "checks: passed (high 0, medium 2)",
        "review: uploaded_package",
    ]
    assert [str(request.url) for request in fake.requests] == [f"{ORIGIN}/api/cli/uploads/{RELEASE_ID}"]


def test_upload_status_of_an_upload_that_is_not_yours_is_refused(fake, logged_in, capsys):
    fake.answer("GET", f"/api/cli/uploads/{RELEASE_ID}", _error(404, "not_found", "No such upload."))

    assert main(["market", "upload-status", RELEASE_ID, "--market", ORIGIN]) == 1

    assert capsys.readouterr().out == "refused: not_found: No such upload.\n"


@pytest.mark.parametrize("release_id", ["../whoami", "a/b", "", "x" * 65, "_x", "a b"])
def test_upload_status_refuses_a_release_id_out_of_its_form(fake, logged_in, release_id, capsys):
    assert main(["market", "upload-status", release_id, "--market", ORIGIN]) == 2

    assert fake.requests == []


# --- key proof ------------------------------------------------------------------------------------

DEVELOPER = "0b1c2d3e-4f50-4617-8829-3a4b5c6d7e8f"
CHALLENGE = f"market-key-proof origin={ORIGIN} developer={DEVELOPER} nonce={'5f' * 32}"


def _proof_of(output, developer_key):
    proof = SignatureFile.from_text(output)
    assert proof.trusted_comment == CHALLENGE
    assert proof.verifies_with(developer_key[1], (CHALLENGE + "\n").encode())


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

    assert main(["market", "key-proof", "--key", str(developer_key[0]), *source]) == 0

    output = capsys.readouterr()
    _proof_of(output.out, developer_key)
    assert output.err.splitlines()[:2] == [
        f"signed the key proof for developer {DEVELOPER} at {ORIGIN} with key "
        f"{developer_key[1].display_id} ({developer_key[1].fingerprint})",
        f"public key: {developer_key[1].to_text()}",
    ]


@pytest.mark.parametrize(
    "challenge",
    [
        "sign this",
        CHALLENGE.replace(ORIGIN, "http://market.example.com"),
        CHALLENGE + "\n" + CHALLENGE,
        "x" * 5000,
    ],
    ids=["not a challenge", "plain http market", "two lines", "too long"],
)
def test_key_proof_refuses_text_that_is_not_a_market_challenge(developer_key, tmp_path, challenge, capsys):
    challenge_file = tmp_path / "key-proof.challenge"
    challenge_file.write_text(challenge)

    assert main(["market", "key-proof", "--key", str(developer_key[0]), "--challenge-file", str(challenge_file)]) == 2

    output = capsys.readouterr()
    assert output.out == ""
    assert "challenge" in output.err


def test_key_proof_with_an_encrypted_key_points_to_minisign(tmp_path, capsys):
    assert main(["market", "key-proof", "--key", str(MINISIGN_FIXTURES / "encrypted.key"), "--challenge", CHALLENGE]) == 2

    assert "sign with the minisign tool instead" in capsys.readouterr().err


def test_key_proof_of_a_missing_challenge_file_is_a_usage_error(developer_key, tmp_path, capsys):
    missing = tmp_path / "missing.challenge"

    assert main(["market", "key-proof", "--key", str(developer_key[0]), "--challenge-file", str(missing)]) == 2

    assert f"cannot read the challenge {missing}" in capsys.readouterr().err


@pytest.mark.parametrize(
    "options",
    [[], ["--challenge", CHALLENGE, "--challenge-file", "key-proof.challenge"]],
    ids=["neither", "both"],
)
def test_key_proof_takes_exactly_one_challenge(developer_key, options, capsys):
    with pytest.raises(SystemExit) as exited:
        main(["market", "key-proof", "--key", str(developer_key[0]), *options])

    assert exited.value.code == 2


def test_a_stored_entry_that_holds_no_token_is_a_usage_error(fake, package, credentials_file, capsys):
    credentials_file.parent.mkdir(parents=True)
    credentials_file.write_text(json.dumps({ORIGIN: {"token": "not-a-token"}}))
    os.chmod(credentials_file, 0o600)

    assert _upload(package) == 2

    error = capsys.readouterr().err
    assert f"the entry for {ORIGIN}: this is not a market developer API token" in error
    assert "not-a-token" not in error
    assert fake.requests == []


def test_key_proof_names_standard_input_when_it_cannot_be_read(developer_key, monkeypatch, capsys):
    class Unreadable:
        def read(self, size):
            raise OSError(5, "Input/output error")

    monkeypatch.setattr("sys.stdin", type("Stdin", (), {"buffer": Unreadable()})())

    assert main(["market", "key-proof", "--key", str(developer_key[0]), "--challenge", "-"]) == 2

    assert "cannot read the challenge from standard input: Input/output error" in capsys.readouterr().err
