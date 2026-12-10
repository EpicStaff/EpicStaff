"""A market service's CLI API (`/api/cli/*`) in memory, and the person at the terminal, for the
`epicstaff-store market ...` tests.

`FakeMarket` serves an `httpx.MockTransport` put in place of the client's transport. It records
every request, refuses a bearer it did not issue (401 `token_invalid`) on every route but sign-in,
and answers each route with the responses a test queued for it, in order (the last one repeats).

`FakeTerminal` stands in for `/dev/tty`: it hands out the answers a test gives it and records
each prompt; with no answers left, or `present=False`, there is no terminal.

`FakeClock` stands in for the `time` module of the polling code and of the client's 429 holds: a
pause moves the clock.

The view cache, what is known of each market's views and every 429 hold live for the process:
`install` starts each test without them.
"""

from email import policy
from email.parser import BytesParser
from types import SimpleNamespace

import httpx

from epicstaff_store.cli import prompts as prompts_module
from epicstaff_store.cli.market_service import call as call_module
from epicstaff_store.cli.market_service import client as client_module
from epicstaff_store.cli.market_service import uploads as uploads_module
from epicstaff_store.cli.market_service import views as views_module

ORIGIN = "https://market.example.com"
SESSION = "esm_cs_" + "S" * 43
DEVELOPER_TOKEN = "esm_dt_" + "D" * 43
ADMIN_TOKEN = "esm_at_" + "A" * 43
PASSWORD = "correct horse battery staple"
CODE = "123456"
ACCOUNT = {"id": "acc-1", "email": "alice@example.com"}
# Routes a person calls before they hold a credential.
UNAUTHENTICATED = {("POST", "/api/cli/session"), ("POST", "/api/cli/session/two-factor")}


def error(status, code, message, headers=None, details=None):
    body = {"code": code, "message": message}
    if details is not None:
        body["details"] = details
    return httpx.Response(status, json=body, headers=headers)


def whoami(kind, secret_kind):
    return {
        "account": {**ACCOUNT, "kind": kind},
        "credential": {"kind": secret_kind, "label": "laptop", "expires_at": "2099-01-01T00:00:00Z"},
    }


class FakeMarket:
    def __init__(self):
        self.requests = []
        self.routes = {}
        self.secrets = {SESSION, DEVELOPER_TOKEN, ADMIN_TOKEN}

    def answer(self, method, path, *responses):
        self.routes[(method, f"/api/cli{path}")] = list(responses)

    def handle(self, request):
        self.requests.append(request)
        key = (request.method, request.url.path)
        if key not in UNAUTHENTICATED:
            bearer = request.headers.get("authorization", "").removeprefix("Bearer ")
            if bearer not in self.secrets:
                return error(401, "token_invalid", "The token is not valid.")
        queued = self.routes.get(key)
        if not queued:
            return error(404, "not_found", "Nothing here.")
        response = queued.pop(0) if len(queued) > 1 else queued[0]
        return response(request) if callable(response) else response


def multipart_parts(request):
    """A multipart request's parts by name, as (file name, media type, bytes)."""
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


class FakeTerminal:
    def __init__(self):
        self.answers = []
        self.prompts = []
        self.present = True

    def read(self, prompt, *, echo, paths=False):
        if not self.present or not self.answers:
            return None
        self.prompts.append(prompt)
        return self.answers.pop(0)

    def open(self):
        return None


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.pauses = []

    def sleep(self, seconds):
        self.pauses.append(seconds)
        self.now += seconds

    def monotonic(self):
        return self.now


def install(monkeypatch):
    """Put a fake market, a fake terminal and a fake clock in place; returns the three.

    The fake terminal is a person at an interactive terminal, so a command may ask them (no `CI`,
    standard input a terminal); `terminal.present = False` takes the terminal away."""
    market, terminal, clock = FakeMarket(), FakeTerminal(), FakeClock()
    monkeypatch.setattr(client_module, "_create_transport", lambda: httpx.MockTransport(market.handle))
    monkeypatch.setattr(prompts_module, "read_answer", terminal.read)
    monkeypatch.setattr(prompts_module, "open_terminal", terminal.open)
    monkeypatch.setattr(prompts_module, "stdin_is_terminal", lambda: True)
    monkeypatch.delenv("CI", raising=False)
    # Looked up at each call, so a test may replace `clock.sleep`.
    fake_time = SimpleNamespace(sleep=lambda seconds: clock.sleep(seconds), monotonic=lambda: clock.monotonic())
    monkeypatch.setattr(call_module, "time", fake_time)
    monkeypatch.setattr(uploads_module, "time", fake_time)
    monkeypatch.setattr(client_module, "time", fake_time)
    views_module.reset()
    client_module.NETWORK.reset()
    return market, terminal, clock


def clean_user(tmp_path, monkeypatch):
    """A user with their own config directory and no market variables set; returns where the
    credentials file belongs."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for name in ("EPICSTAFF_MARKET_TOKEN", "EPICSTAFF_MARKET_URL", "EPICSTAFF_MARKET_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path / "config" / "epicstaff-store" / "market-credentials.json"
