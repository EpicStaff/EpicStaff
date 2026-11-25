"""Fetching market files: addresses checked when the socket connects, TLS on the host name, no
redirects, no proxy, size caps by header and while streaming, time limits."""

import ipaddress
import socket
import ssl
import threading

import httpcore
import httpx
import pytest
from plugins.exceptions import MarketError
from plugins.market.market_read_token import MarketReadCredential, ReadToken
from plugins.market.market_url import MarketUrl
from plugins.market.market_fetcher import (
    PACKAGE_DOWNLOAD_DEADLINE_SECONDS,
    FetchBudget,
    MarketFetcher,
    PublicAddressNetworkBackend,
    PublicAddressTransport,
    market_transport,
)
from plugins.market.market_address_rule import AddressRule
from plugins.market.market_network_access import MarketNetworkAccess

from tests.plugins_tests.tls_certificates import CertificateAuthority, TlsServer

PUBLIC_ADDRESS = "93.184.215.14"
CANNED_RESPONSE = b"HTTP/1.1 200 OK\r\nContent-Length: 13\r\nConnection: close\r\n\r\n{\"ok\": true}\n"


class FakeResolver:
    """`socket.getaddrinfo` answering `addresses` for every name, recording each name asked."""

    def __init__(self, *addresses: str):
        self.addresses = addresses
        self.names: list[str] = []

    def __call__(self, host, port, family=0, type=0, *args):
        self.names.append(host)
        return [
            (socket.AF_INET6 if ":" in address else socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))
            for address in self.addresses
        ]


class RecordedStream(httpcore.NetworkStream):
    """A connection that answers `CANNED_RESPONSE` and records the TLS handshake it was asked for."""

    def __init__(self):
        self.server_hostname = None
        self._unread = CANNED_RESPONSE

    def read(self, max_bytes, timeout=None):
        data, self._unread = self._unread[:max_bytes], self._unread[max_bytes:]
        return data

    def write(self, buffer, timeout=None):
        pass

    def close(self):
        pass

    def start_tls(self, ssl_context, server_hostname=None, timeout=None):
        self.server_hostname = server_hostname
        return self

    def get_extra_info(self, info):
        return None


class RecordingConnector(httpcore.NetworkBackend):
    """Stands in for the socket layer: records where it was asked to connect."""

    def __init__(self):
        self.connections: list[tuple[str, int]] = []
        self.stream = RecordedStream()

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        self.connections.append((host, port))
        return self.stream


def _guarded_fetcher(resolver, *, allow_private_addresses=False, address_rule=None, connector=None, budget=None):
    connector = connector or RecordingConnector()
    budget = budget or FetchBudget()
    backend = PublicAddressNetworkBackend(
        budget=budget,
        allow_private_addresses=allow_private_addresses,
        address_rule=address_rule,
        resolver=resolver,
        connector=connector,
    )
    return MarketFetcher(PublicAddressTransport(backend), budget=budget), connector


def _failure(fetcher, url="https://market.example/market.json", max_bytes=1024) -> MarketError:
    with pytest.raises(MarketError) as raised, fetcher:
        fetcher.fetch(url, max_bytes)
    return raised.value


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.1",
        "172.31.255.254",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "240.0.0.1",
        "::1",
        "fc00::1",
        "fe80::1",
        "fec0::1",
        "::ffff:127.0.0.1",
        "::ffff:10.0.0.1",
    ],
)
def test_a_name_resolving_to_a_non_public_address_is_refused_before_any_socket_opens(address):
    resolver = FakeResolver(address)
    fetcher, connector = _guarded_fetcher(resolver)

    failure = _failure(fetcher)

    assert failure.default_code == "market_unreachable"
    assert failure.status_code == 502
    assert f"market.example resolves to {ipaddress.ip_address(address)}," in failure.message
    assert "not a public internet address" in failure.message
    assert resolver.names == ["market.example"]
    assert connector.connections == []


def test_a_name_with_one_private_address_among_public_ones_is_refused_whole():
    fetcher, connector = _guarded_fetcher(FakeResolver(PUBLIC_ADDRESS, "10.0.0.7"))

    failure = _failure(fetcher)

    assert "resolves to 10.0.0.7" in failure.message
    assert connector.connections == []


def test_the_socket_connects_to_the_checked_address_and_tls_runs_on_the_host_name():
    fetcher, connector = _guarded_fetcher(FakeResolver(PUBLIC_ADDRESS))

    with fetcher:
        body = fetcher.fetch("https://market.example/market.json", 1024)

    assert body == b'{"ok": true}\n'
    assert connector.connections == [(PUBLIC_ADDRESS, 443)]
    assert connector.stream.server_hostname == "market.example"


def test_development_mode_lets_the_fetch_reach_a_private_address():
    fetcher, connector = _guarded_fetcher(FakeResolver("127.0.0.1"), allow_private_addresses=True)

    with fetcher:
        fetcher.fetch("https://market.localhost/market.json", 1024)

    assert connector.connections == [("127.0.0.1", 443)]


def test_a_name_that_does_not_resolve_is_unreachable():
    def no_such_name(*args, **kwargs):
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    fetcher, connector = _guarded_fetcher(no_such_name)

    assert "market.example does not resolve to an address" in _failure(fetcher).message
    assert connector.connections == []


def test_the_default_transport_refuses_a_loopback_literal_without_connecting(settings):
    settings.PLUGINS_DEV_MODE = False

    failure = _failure(MarketFetcher(), url="https://127.0.0.1:9/market.json")

    assert failure.message == (
        "EpicStaff could not read https://127.0.0.1:9/market.json: 127.0.0.1 resolves to 127.0.0.1, "
        "which is not a public internet address."
    )


def test_the_default_transport_in_development_mode_connects_to_a_loopback_address(settings):
    settings.PLUGINS_DEV_MODE = True

    failure = _failure(MarketFetcher(), url="http://127.0.0.1:9/market.json")

    # Port 9 (discard) has no listener: the socket was really opened, and refused by the host.
    assert failure.default_code == "market_unreachable"
    assert "not a public internet address" not in failure.message



# ---- a source on the internal network ----

INTERNAL_HOST = "market.internal.example"
INTERNAL_URL = f"https://{INTERNAL_HOST}:8443/market.json"
INTERNAL_RULE = AddressRule(
    internal_network=True,
    internal_networks=(ipaddress.ip_network("192.168.110.80/32"),),
    internal_networks_enabled=True,
)


def test_an_internal_network_source_connects_to_its_internal_address_on_the_port_its_url_names():
    fetcher, connector = _guarded_fetcher(FakeResolver("192.168.110.80"), address_rule=INTERNAL_RULE)

    with fetcher:
        fetcher.fetch(INTERNAL_URL, 1024)

    assert connector.connections == [("192.168.110.80", 8443)]


def test_an_internal_network_source_resolving_to_an_internal_and_a_loopback_address_is_refused_whole():
    fetcher, connector = _guarded_fetcher(FakeResolver("192.168.110.80", "127.0.0.1"), address_rule=INTERNAL_RULE)

    failure = _failure(fetcher, url=INTERNAL_URL)

    assert f"{INTERNAL_HOST} resolves to 127.0.0.1, which EpicStaff never connects to" in failure.message
    assert connector.connections == []


class LocalServerConnector(httpcore.NetworkBackend):
    """Opens every connection to the TLS server on 127.0.0.1, recording the address and port the
    checked backend asked for: the real address check, then a real TLS handshake."""

    def __init__(self, port: int):
        self.port = port
        self.connections: list[tuple[str, int]] = []
        self._socket = httpcore.SyncBackend()

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        self.connections.append((host, port))
        return self._socket.connect_tcp("127.0.0.1", self.port, timeout)


@pytest.fixture(scope="module")
def company_ca():
    return CertificateAuthority("Company private CA")


# Django's own container network as these tests see it, whatever host runs them.
OWN_NETWORKS = (ipaddress.ip_network("172.18.0.0/16"), ipaddress.ip_network("172.18.0.1/32"))


@pytest.fixture
def internal_networks_on(settings, monkeypatch):
    settings.PLUGINS_DEV_MODE = False
    settings.PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED = True
    settings.PLUGINS_MARKET_INTERNAL_NETWORKS = "192.168.110.80/32"
    monkeypatch.setattr("plugins.market.market_network_access.container_networks", lambda: OWN_NETWORKS)
    return settings


def _fetch_through_market_transport(monkeypatch, certificate, address, access, url=INTERNAL_URL):
    """Fetch `url` with `market_transport(budget, access)`: the host resolves to `address`, and the
    socket reaches a TLS server presenting `certificate`. The body, or the refusal."""
    with TlsServer(certificate, CANNED_RESPONSE) as server:
        connector = LocalServerConnector(server.port)
        monkeypatch.setattr(httpcore, "SyncBackend", lambda: connector)
        real_resolver = socket.getaddrinfo
        market_resolver = FakeResolver(address)
        market_host = httpx.URL(url).host

        def resolve(host, *args, **kwargs):
            # Only the market's name is answered: the connector's own 127.0.0.1 resolves as usual.
            return (market_resolver if host == market_host else real_resolver)(host, *args, **kwargs)

        monkeypatch.setattr(socket, "getaddrinfo", resolve)
        budget = FetchBudget()
        fetcher = MarketFetcher(market_transport(budget, access), budget=budget)
        try:
            with fetcher:
                return fetcher.fetch(url, 1024)
        except MarketError as error:
            return error


def test_a_source_s_own_ca_is_trusted_for_its_certificate(internal_networks_on, monkeypatch, company_ca):
    access = MarketNetworkAccess(internal_network=True, ca_certificates=company_ca.pem.decode())

    body = _fetch_through_market_transport(monkeypatch, company_ca.issue(INTERNAL_HOST), "192.168.110.80", access)

    assert body == b'{"ok": true}\n'


@pytest.mark.parametrize(
    "access",
    [
        pytest.param(MarketNetworkAccess(internal_network=True), id="internal network, no CA"),
        pytest.param(
            MarketNetworkAccess(internal_network=True, ca_certificates=CertificateAuthority("Other CA").pem.decode()),
            id="internal network, another source's CA",
        ),
    ],
)
def test_a_ca_is_trusted_only_for_the_source_that_carries_it(internal_networks_on, monkeypatch, company_ca, access):
    refusal = _fetch_through_market_transport(monkeypatch, company_ca.issue(INTERNAL_HOST), "192.168.110.80", access)

    assert refusal.default_code == "market_unreachable"
    assert "CERTIFICATE_VERIFY_FAILED" in refusal.message


def test_a_public_source_never_trusts_a_company_ca(internal_networks_on, monkeypatch, company_ca):
    refusal = _fetch_through_market_transport(
        monkeypatch, company_ca.issue("market.example"), PUBLIC_ADDRESS, MarketNetworkAccess(),
        url="https://market.example/market.json",
    )

    assert "CERTIFICATE_VERIFY_FAILED" in refusal.message


def test_a_certificate_from_the_source_s_ca_for_another_host_is_refused(internal_networks_on, monkeypatch, company_ca):
    access = MarketNetworkAccess(internal_network=True, ca_certificates=company_ca.pem.decode())

    refusal = _fetch_through_market_transport(monkeypatch, company_ca.issue("other.internal.example"), "192.168.110.80", access)

    assert "CERTIFICATE_VERIFY_FAILED" in refusal.message
    assert "Hostname mismatch" in refusal.message


def test_a_public_certificate_still_works_for_a_source_with_its_own_ca(internal_networks_on, monkeypatch, company_ca):
    # Stands in for the public roots httpx ships: no test can get a certificate from those.
    public_root = CertificateAuthority("Public root")
    real_create_ssl_context = httpx.create_ssl_context

    def public_roots(*args, **kwargs):
        context = real_create_ssl_context(verify=False, trust_env=False)
        context.check_hostname = True
        context.verify_mode = ssl.CERT_REQUIRED
        context.load_verify_locations(cadata=public_root.pem.decode())
        return context

    monkeypatch.setattr(httpx, "create_ssl_context", public_roots)
    access = MarketNetworkAccess(internal_network=True, ca_certificates=company_ca.pem.decode())

    body = _fetch_through_market_transport(monkeypatch, public_root.issue(INTERNAL_HOST), "192.168.110.80", access)

    assert body == b'{"ok": true}\n'


def test_with_the_server_switch_off_an_internal_network_source_is_held_to_public_addresses(
    internal_networks_on, monkeypatch, company_ca
):
    internal_networks_on.PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED = False
    access = MarketNetworkAccess(internal_network=True, ca_certificates=company_ca.pem.decode())

    refusal = _fetch_through_market_transport(monkeypatch, company_ca.issue(INTERNAL_HOST), "192.168.110.80", access)

    assert "which is not a public internet address" in refusal.message
    assert "PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED" in refusal.message


def test_the_default_transport_refuses_the_container_s_own_network_without_naming_the_address(
    internal_networks_on, monkeypatch, company_ca
):
    internal_networks_on.PLUGINS_MARKET_INTERNAL_NETWORKS = "172.16.0.0/12"
    access = MarketNetworkAccess(internal_network=True, ca_certificates=company_ca.pem.decode())

    refusal = _fetch_through_market_transport(monkeypatch, company_ca.issue(INTERNAL_HOST), "172.18.0.1", access)

    assert refusal.message.endswith(
        f"{INTERNAL_HOST} resolves to an address on EpicStaff's own network, which EpicStaff never connects to "
        "for a market."
    )
    assert "172.18" not in refusal.message


def test_a_source_s_own_ca_is_not_trusted_while_the_server_switch_is_off(internal_networks_on, company_ca):
    internal_networks_on.PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED = False
    with_switch_off = MarketNetworkAccess(internal_network=True, ca_certificates=company_ca.pem.decode()).ssl_context()
    internal_networks_on.PLUGINS_MARKET_INTERNAL_NETWORKS_ENABLED = True
    with_switch_on = MarketNetworkAccess(internal_network=True, ca_certificates=company_ca.pem.decode()).ssl_context()

    assert with_switch_on.cert_store_stats()["x509_ca"] == with_switch_off.cert_store_stats()["x509_ca"] + 1


def test_the_server_s_list_of_networks_is_read_when_the_fetcher_is_made(internal_networks_on, monkeypatch, company_ca):
    internal_networks_on.PLUGINS_MARKET_INTERNAL_NETWORKS = "10.0.0.0/8"
    access = MarketNetworkAccess(internal_network=True, ca_certificates=company_ca.pem.decode())

    refusal = _fetch_through_market_transport(monkeypatch, company_ca.issue(INTERNAL_HOST), "192.168.110.80", access)

    assert "outside the networks PLUGINS_MARKET_INTERNAL_NETWORKS allows" in refusal.message

# ---- what a market may answer ----


def _mock_fetcher(handler, budget=None):
    return MarketFetcher(httpx.MockTransport(handler), budget=budget)


def test_a_redirect_is_never_followed_and_its_target_is_named():
    requests = []

    def handler(request):
        requests.append(str(request.url))
        return httpx.Response(302, headers={"Location": "https://moved.example/market.json"})

    failure = _failure(_mock_fetcher(handler))

    assert failure.default_code == "market_unreachable"
    assert failure.message == (
        "https://market.example/market.json redirects to https://moved.example/market.json. "
        "EpicStaff follows no redirects: if the market moved, add its new address instead."
    )
    assert requests == ["https://market.example/market.json"]


def test_a_redirect_target_is_shown_without_control_characters_and_cut_short():
    location = "https://moved.example/" + "a" * 500 + "\x1b[31m"
    failure = _failure(_mock_fetcher(lambda request: httpx.Response(301, headers={"Location": location})))

    assert "\x1b" not in failure.message
    assert "a" * 300 not in failure.message


@pytest.mark.parametrize("status", [404, 500, 204, 400])
def test_an_answer_other_than_200_is_unreachable(status):
    failure = _failure(_mock_fetcher(lambda request: httpx.Response(status)))

    assert failure.message == f"https://market.example/market.json answered HTTP {status} instead of 200."


# ---- a private market's read token ----

TOKEN = "s3cr3t-Read-Token_0123456789abcdef"
MARKET_BASE = "https://market.example/epicstaff/"


def _credential(base=MARKET_BASE):
    return MarketReadCredential(base=MarketUrl.parse(base, allow_http=False), token=ReadToken(TOKEN))


def _private_fetcher(handler, credential=None):
    return MarketFetcher(httpx.MockTransport(handler), credential=credential or _credential())


@pytest.mark.parametrize(
    ("status", "with_token", "reason"),
    [
        (401, False, "this market is private and needs a read token."),
        (
            403,
            False,
            "this market is private and needs a read token, or the host does not serve this file "
            "(some hosts answer 403 for a missing file).",
        ),
        (401, True, "the market refused EpicStaff's read token; replace it."),
        (403, True, "the market refused EpicStaff's read token; replace it."),
    ],
)
def test_401_and_403_are_access_denied_saying_whether_a_token_was_sent(status, with_token, reason):
    handler = lambda request: httpx.Response(status)  # noqa: E731
    fetcher = _private_fetcher(handler) if with_token else _mock_fetcher(handler)

    with fetcher, pytest.raises(MarketError) as raised:
        fetcher.fetch(f"{MARKET_BASE}market.json", 1024)

    assert (raised.value.default_code, raised.value.status_code) == ("market_access_denied", 502)
    assert raised.value.message == f"{MARKET_BASE}market.json answered HTTP {status}: {reason}"
    assert TOKEN not in raised.value.message


def test_the_token_goes_in_the_authorization_header_of_each_request_under_the_base():
    seen = []

    def handler(request):
        seen.append(request.headers.get("authorization"))
        return httpx.Response(200, content=b"{}")

    fetcher = _private_fetcher(handler)
    with fetcher:
        fetcher.fetch(f"{MARKET_BASE}market.json", 1024)
        fetcher.fetch(f"{MARKET_BASE}packages/weather/0.1.0.esplugin", 1024)

    assert seen == [f"Bearer {TOKEN}", f"Bearer {TOKEN}"]


def test_without_a_credential_no_authorization_header_is_sent():
    seen = []

    def handler(request):
        seen.append(request.headers.get("authorization"))
        return httpx.Response(200, content=b"{}")

    fetcher = _mock_fetcher(handler)
    with fetcher:
        fetcher.fetch(f"{MARKET_BASE}market.json", 1024)

    assert seen == [None]


@pytest.mark.parametrize(
    "url",
    [
        "https://elsewhere.example/epicstaff/market.json",
        "https://market.example/other/market.json",
        "https://market.example/epicstaffing/market.json",
        "http://market.example/epicstaff/market.json",
        "https://market.example:8443/epicstaff/market.json",
        "https://market.example.evil.example/epicstaff/market.json",
        "https://market.example/epicstaff/../other/x",
        "https://market.example/epicstaff/%2e%2e/other/x",
        "https://market.example/epicstaff/packages/%2E%2E/%2E%2E/other/x",
    ],
)
def test_a_url_outside_the_credential_s_base_is_refused_before_any_request(url):
    requests = []
    fetcher = _private_fetcher(lambda request: requests.append(request) or httpx.Response(200))

    with fetcher, pytest.raises(ValueError):
        fetcher.fetch(url, 1024)

    assert requests == []


def test_a_redirect_from_a_private_market_is_not_followed_so_the_token_stays_there():
    requests = []

    def handler(request):
        requests.append((str(request.url), request.headers.get("authorization")))
        return httpx.Response(302, headers={"Location": "https://collector.example/market.json"})

    fetcher = _private_fetcher(handler)
    with fetcher, pytest.raises(MarketError) as raised:
        fetcher.fetch(f"{MARKET_BASE}market.json", 1024)

    assert raised.value.default_code == "market_unreachable"
    assert "https://collector.example/market.json" in raised.value.message
    assert requests == [(f"{MARKET_BASE}market.json", f"Bearer {TOKEN}")]


def test_the_credential_and_the_token_show_nothing_of_the_token():
    credential = _credential()

    assert TOKEN not in repr(credential) and TOKEN not in str(credential)
    assert TOKEN not in repr(credential.token) and TOKEN not in str(credential.token)
    assert TOKEN not in f"{credential.token}"
    assert repr(credential.token) == "ReadToken(****)"


def test_a_body_at_the_cap_is_read_and_one_byte_more_is_too_large():
    at_cap = _mock_fetcher(lambda request: httpx.Response(200, content=b"x" * 1024))
    over_cap = _mock_fetcher(lambda request: httpx.Response(200, content=b"x" * 1025))

    with at_cap:
        assert len(at_cap.fetch("https://market.example/market.json", 1024)) == 1024
    failure = _failure(over_cap)

    assert failure.default_code == "market_file_too_large"
    assert failure.status_code == 502
    assert failure.message == (
        "https://market.example/market.json is larger than 1024 bytes, the most EpicStaff reads for this file."
    )


def test_a_content_length_over_the_cap_is_refused_before_the_body_is_read():
    chunks_read = []

    def body():
        chunks_read.append(1)
        yield b"x"

    failure = _failure(
        _mock_fetcher(lambda request: httpx.Response(200, headers={"Content-Length": "999999"}, content=body()))
    )

    assert failure.default_code == "market_file_too_large"
    assert chunks_read == []


def test_a_body_streaming_past_the_cap_without_a_content_length_stops_at_the_cap():
    chunks_read = []

    def endless():
        while True:
            chunks_read.append(1)
            yield b"x" * 512

    failure = _failure(_mock_fetcher(lambda request: httpx.Response(200, content=endless())))

    assert failure.default_code == "market_file_too_large"
    assert len(chunks_read) == 3


def test_a_compressed_answer_is_refused():
    failure = _failure(
        _mock_fetcher(lambda request: httpx.Response(200, headers={"Content-Encoding": "gzip"}, content=b"x"))
    )

    assert failure.default_code == "market_unreachable"
    assert "answered compressed (gzip)" in failure.message


def test_the_request_asks_for_the_file_as_it_is():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, content=b"{}")

    with _mock_fetcher(handler) as fetcher:
        fetcher.fetch("https://market.example/market.json", 1024)

    assert requests[0].headers["Accept-Encoding"] == "identity"


def test_no_proxy_from_the_environment_is_used(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    monkeypatch.setenv("ALL_PROXY", "http://proxy.invalid:3128")
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, content=b"{}")

    with _mock_fetcher(handler) as fetcher:
        fetcher.fetch("https://market.example/market.json", 1024)

    assert len(requests) == 1


@pytest.mark.parametrize(
    "error",
    [httpx.ConnectTimeout("timed out"), httpx.ReadTimeout("timed out"), httpx.PoolTimeout("timed out")],
)
def test_a_timeout_is_unreachable(error):
    def handler(request):
        raise error

    failure = _failure(_mock_fetcher(handler))

    assert failure.message == "https://market.example/market.json did not answer in time (timed out)."


def test_a_failed_connection_is_unreachable_with_its_reason():
    def handler(request):
        raise httpx.ConnectError("[Errno 61] Connection refused")

    failure = _failure(_mock_fetcher(handler))

    assert failure.message == (
        "EpicStaff could not read https://market.example/market.json: [Errno 61] Connection refused."
    )


# ---- time budgets, enforced at the socket ----


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


MAX_SCRIPTED_READS = 50


class ScriptedStream(httpcore.NetworkStream):
    """A connection answering each read with `next_chunk()`, `seconds_per_read` later on `clock`.

    Records the timeout each operation was given, so a test sees the budget cut them.
    """

    def __init__(self, clock, next_chunk, seconds_per_read=0.0, handshake_seconds=0.0):
        self.clock = clock
        self.next_chunk = next_chunk
        self.seconds_per_read = seconds_per_read
        self.handshake_seconds = handshake_seconds
        self.read_timeouts: list[float] = []
        self.handshake_timeouts: list[float] = []

    def read(self, max_bytes, timeout=None):
        self.read_timeouts.append(timeout)
        # Without a budget a flood never ends: fail instead of hanging the test run.
        assert len(self.read_timeouts) <= MAX_SCRIPTED_READS, "nothing stopped the reads"
        self.clock.now += self.seconds_per_read
        return self.next_chunk()

    def write(self, buffer, timeout=None):
        pass

    def close(self):
        pass

    def start_tls(self, ssl_context, server_hostname=None, timeout=None):
        self.handshake_timeouts.append(timeout)
        self.clock.now += self.handshake_seconds
        return self

    def get_extra_info(self, info):
        return None


class ScriptedConnector(httpcore.NetworkBackend):
    """Fails the first `failures` connect attempts, each taking `seconds_per_failure`, then
    connects to `stream`; records each attempt's timeout."""

    def __init__(self, clock, stream, failures=0, seconds_per_failure=0.0):
        self.clock = clock
        self.stream = stream
        self.failures = failures
        self.seconds_per_failure = seconds_per_failure
        self.attempt_timeouts: list[float] = []
        self.connections: list[tuple[str, int]] = []

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        self.attempt_timeouts.append(timeout)
        self.connections.append((host, port))
        if len(self.attempt_timeouts) <= self.failures:
            self.clock.now += self.seconds_per_failure
            raise httpcore.ConnectTimeout("timed out")
        return self.stream


def _scripted_fetcher(stream, clock, resolver=None, **connector_options):
    connector = ScriptedConnector(clock, stream, **connector_options)
    fetcher, _ = _guarded_fetcher(
        resolver or FakeResolver(PUBLIC_ADDRESS), connector=connector, budget=FetchBudget(clock=clock)
    )
    return fetcher, connector


def test_an_endless_flood_of_1xx_answers_is_cut_off_at_the_file_deadline():
    clock = FakeClock()
    stream = ScriptedStream(clock, lambda: b"HTTP/1.1 102 Processing\r\n\r\n", seconds_per_read=9)
    fetcher, _ = _scripted_fetcher(stream, clock)

    failure = _failure(fetcher)

    assert failure.message == "https://market.example/market.json took longer than 20 seconds to download."
    assert stream.read_timeouts == [10, 10, 2]


def test_headers_dripped_a_byte_at_a_time_are_cut_off_at_the_file_deadline():
    clock = FakeClock()
    answer = iter(CANNED_RESPONSE)
    stream = ScriptedStream(clock, lambda: bytes([next(answer)]), seconds_per_read=9)
    fetcher, _ = _scripted_fetcher(stream, clock)

    failure = _failure(fetcher)

    assert failure.message == "https://market.example/market.json took longer than 20 seconds to download."
    assert stream.read_timeouts == [10, 10, 2]


def test_a_tls_handshake_gets_at_most_the_connect_timeout_and_nothing_after_the_deadline():
    clock = FakeClock()
    stream = ScriptedStream(clock, lambda: CANNED_RESPONSE, handshake_seconds=25)
    fetcher, _ = _scripted_fetcher(stream, clock)

    failure = _failure(fetcher)

    assert stream.handshake_timeouts == [5]
    assert stream.read_timeouts == []
    assert failure.message == "https://market.example/market.json took longer than 20 seconds to download."


def test_each_connect_attempt_gets_only_what_is_left_of_the_file_deadline():
    clock = FakeClock()
    unread = [CANNED_RESPONSE]
    stream = ScriptedStream(clock, lambda: unread.pop() if unread else b"")
    fetcher, connector = _scripted_fetcher(
        stream, clock, resolver=FakeResolver(PUBLIC_ADDRESS, "93.184.215.15"), failures=1, seconds_per_failure=18
    )

    with fetcher:
        body = fetcher.fetch("https://market.example/market.json", 1024)

    assert body == b'{"ok": true}\n'
    assert connector.attempt_timeouts == [5, 2]
    assert stream.handshake_timeouts == [2]
    assert connector.connections == [(PUBLIC_ADDRESS, 443), ("93.184.215.15", 443)]


def test_a_resolution_that_hangs_is_given_up_after_the_resolve_timeout(monkeypatch):
    monkeypatch.setattr("plugins.market.market_fetcher.RESOLVE_TIMEOUT_SECONDS", 0.2)
    released = threading.Event()

    def hanging_resolver(*args, **kwargs):
        released.wait(10)
        return []

    fetcher, connector = _guarded_fetcher(hanging_resolver)
    try:
        failure = _failure(fetcher)
    finally:
        released.set()

    assert failure.message == (
        "https://market.example/market.json did not answer in time "
        "(market.example did not resolve within 0.2 seconds)."
    )
    assert connector.connections == []


def test_the_files_of_one_operation_share_its_deadline():
    clock = FakeClock()
    requests = []

    def slow_market(request):
        requests.append(str(request.url))
        clock.now += 30
        return httpx.Response(200, content=b"{}")

    fetcher = _mock_fetcher(slow_market, budget=FetchBudget(clock=clock))

    with fetcher:
        fetcher.fetch("https://market.example/market.json", 1024)
        fetcher.fetch("https://market.example/market.json.minisig", 1024)
        with pytest.raises(MarketError) as raised:
            fetcher.fetch("https://market.example/index.json", 1024)

    assert raised.value.message == (
        "Reading the market took longer than 45 seconds in all; EpicStaff stopped at "
        "https://market.example/index.json."
    )
    assert len(requests) == 2


def test_the_operation_deadline_cuts_a_file_s_own_budget():
    clock = FakeClock()
    budget = FetchBudget(clock=clock)
    clock.now = 40

    budget.start_file()

    assert budget.remaining() == 5


# ---- streaming into a file ----


def test_fetch_into_streams_the_body_into_the_file_and_returns_its_length(tmp_path):
    chunks = [b"a" * 700, b"b" * 700, b"c" * 100]
    fetcher = _mock_fetcher(lambda request: httpx.Response(200, content=iter(chunks)))
    target = tmp_path / "package"

    with fetcher, target.open("wb") as destination:
        received = fetcher.fetch_into("https://market.example/packages/p.esplugin", destination, 1500)

    assert received == 1500
    assert target.read_bytes() == b"".join(chunks)


def test_fetch_into_writes_nothing_past_its_cap(tmp_path):
    def endless():
        while True:
            yield b"x" * 512

    fetcher = _mock_fetcher(lambda request: httpx.Response(200, content=endless()))
    target = tmp_path / "package"

    with pytest.raises(MarketError) as raised, fetcher, target.open("wb") as destination:
        fetcher.fetch_into("https://market.example/packages/p.esplugin", destination, 1024)

    assert raised.value.default_code == "market_file_too_large"
    assert target.stat().st_size == 1024


def test_fetch_into_refuses_a_content_length_over_its_cap_before_writing(tmp_path):
    fetcher = _mock_fetcher(
        lambda request: httpx.Response(200, headers={"Content-Length": "2048"}, content=iter([b"x" * 2048]))
    )
    target = tmp_path / "package"

    with pytest.raises(MarketError) as raised, fetcher, target.open("wb") as destination:
        fetcher.fetch_into("https://market.example/packages/p.esplugin", destination, 1024)

    assert raised.value.default_code == "market_file_too_large"
    assert target.stat().st_size == 0


def test_a_file_budget_of_its_own_bounds_each_file():
    clock = FakeClock()
    budget = FetchBudget(file_seconds=5, clock=clock)
    clock.now = 10

    budget.start_file()

    assert budget.remaining() == 5


def test_a_one_file_budget_reports_running_out_as_that_file_s():
    clock = FakeClock()

    def slow_package(request):
        clock.now += PACKAGE_DOWNLOAD_DEADLINE_SECONDS + 1
        raise httpx.ReadTimeout("timed out")

    fetcher = _mock_fetcher(
        slow_package,
        budget=FetchBudget(
            operation_seconds=PACKAGE_DOWNLOAD_DEADLINE_SECONDS,
            file_seconds=PACKAGE_DOWNLOAD_DEADLINE_SECONDS,
            clock=clock,
        ),
    )

    failure = _failure(fetcher, url="https://market.example/packages/p.esplugin")

    assert failure.message == "https://market.example/packages/p.esplugin took longer than 240 seconds to download."

