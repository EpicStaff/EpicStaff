"""A trigger's allowed senders: who the sender is, and which senders each mode accepts.

Requests come in over a real ASGI transport with a chosen TCP peer. The trusted proxy's
name resolves through a fake lookup to NGINX, so a request from NGINX stands for nginx and
carries the sender in X-Real-IP; any other peer stands for a direct call from another
container.
"""

import asyncio

import httpx
import pytest
from loguru import logger
from app.core.settings import settings
from app.main import create_app
from app.services.redis_service import get_redis_service
from app.services.sender_check import TrustedProxyResolver, parse_address
from app.services.tunnel_config_listener import get_tunnel_config_listener
from app.services.tunnel_registry import get_tunnel_registry
from src.shared.models import (
    DirectConfigData,
    NgrokConfigData,
    WebhookConfigData,
    WebhookTriggerAuthData,
)
from transport_secrets import seal

TRIGGER_ID = "3f6c1a9e0b2d4c8e9a7f5b1d2e3c4a6b"
SECRET = "correct-secret"
PROXY_HOST = "epicstaff-nginx"
NGINX = "172.18.0.2"
PUBLIC_SENDER = "203.0.113.5"
CONTAINER = "172.18.0.7"


def _config(source_mode: str = "any", allowed_source_cidrs=(), **fields) -> DirectConfigData:
    return DirectConfigData(
        name="hook",
        org_id=1,
        public_id=TRIGGER_ID,
        source_mode=source_mode,
        allowed_source_cidrs=list(allowed_source_cidrs),
        auth=WebhookTriggerAuthData(
            kind="webhook", header_name="EPICSTAFF_API_KEY", secret=seal(SECRET)
        ),
        **fields,
    )


class FakeLookup:
    """Resolves host names from a table it can be told to change; counts its lookups.

    A host missing from the table does not resolve (OSError, as getaddrinfo raises). While
    `hangs` is set, a lookup never answers, like a DNS server that went silent.
    """

    def __init__(self, table: dict[str, list[str]] | None = None):
        self.table = dict(table or {})
        self.calls = 0
        self.hangs = False

    async def __call__(self, host: str) -> list[str]:
        self.calls += 1
        if self.hangs:
            await asyncio.Event().wait()
        # Yield, so concurrent callers really do overlap with a lookup in flight.
        await asyncio.sleep(0)
        if host not in self.table:
            raise OSError(f"{host} does not resolve")
        return list(self.table[host])


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
async def client_from(redis_service, tunnel_registry, tunnel_config_listener):
    """Return `make(peer, trusted_proxy_host=PROXY_HOST)`: an HTTP client whose requests
    reach the app from TCP peer `peer`, once an empty config set was applied."""
    await tunnel_registry.register_many(WebhookConfigData())
    clients: list[httpx.AsyncClient] = []

    def make(peer: str, trusted_proxy_host: str | None = PROXY_HOST) -> httpx.AsyncClient:
        app = create_app()
        app.state.trusted_proxy_resolver = TrustedProxyResolver(
            trusted_proxy_host, lookup=FakeLookup({PROXY_HOST: [NGINX]})
        )
        app.dependency_overrides[get_redis_service] = lambda: redis_service
        app.dependency_overrides[get_tunnel_registry] = lambda: tunnel_registry
        app.dependency_overrides[get_tunnel_config_listener] = lambda: tunnel_config_listener
        transport = httpx.ASGITransport(app=app, client=(peer, 50000))
        http_client = httpx.AsyncClient(transport=transport, base_url="http://webhook")
        clients.append(http_client)
        return http_client

    yield make
    for http_client in clients:
        await http_client.aclose()


async def _post(http_client, real_ip: str | None = None, secret: str = SECRET, path=None):
    headers = {"EPICSTAFF_API_KEY": secret}
    if real_ip is not None:
        headers["X-Real-IP"] = real_ip
    return await http_client.post(
        path or f"/webhooks/{TRIGGER_ID}/hook", json={"a": 1}, headers=headers
    )


def _assert_refused(response) -> None:
    assert response.status_code == 403
    assert response.json() == {
        "type": "client_error",
        "errors": [
            {"code": "forbidden", "detail": "Sender not allowed", "attr": None, "context": None}
        ],
    }


@pytest.mark.parametrize("peer", [NGINX, CONTAINER, PUBLIC_SENDER])
async def test_any_mode_accepts_every_sender(client_from, tunnel_registry, received_events, peer):
    await tunnel_registry.register(_config("any"))

    response = await _post(client_from(peer), real_ip=PUBLIC_SENDER)

    assert response.status_code == 200
    assert len(await received_events()) == 1


@pytest.mark.parametrize(
    ("sender", "allowed"),
    [
        ("203.0.113.9", True),
        ("198.51.100.7", True),
        ("2001:db8::5", True),
        ("::ffff:203.0.113.9", True),
        ("192.0.2.1", False),
        ("198.51.100.8", False),
        ("2001:db9::1", False),
    ],
    ids=[
        "inside-a-range",
        "single-address-entry",
        "inside-an-ipv6-range",
        "ipv4-mapped-inside-a-range",
        "outside",
        "next-to-a-single-address",
        "outside-the-ipv6-range",
    ],
)
async def test_list_mode_accepts_only_senders_inside_a_listed_network(
    client_from, tunnel_registry, received_events, sender, allowed
):
    await tunnel_registry.register(
        _config("list", ["203.0.113.0/24", "198.51.100.7/32", "2001:db8::/32"])
    )

    response = await _post(client_from(NGINX), real_ip=sender)

    if allowed:
        assert response.status_code == 200
        assert len(await received_events()) == 1
    else:
        _assert_refused(response)
        assert await received_events() == []


@pytest.mark.parametrize("real_ip", [None, "", "not-an-address", "10.0.0.1, 10.0.0.2"])
async def test_a_missing_or_malformed_sender_from_nginx_is_refused(
    client_from, tunnel_registry, real_ip
):
    await tunnel_registry.register(_config("list", ["0.0.0.0/1", "128.0.0.0/1"]))

    response = await _post(client_from(NGINX), real_ip=real_ip)

    _assert_refused(response)


@pytest.mark.parametrize(
    "real_ip", [None, "203.0.113.9"], ids=["without-x-real-ip", "claiming-a-listed-sender"]
)
async def test_a_list_trigger_refuses_a_request_that_did_not_come_through_nginx(
    client_from, tunnel_registry, received_events, real_ip
):
    # The container's own address is listed too: a direct call is refused regardless.
    await tunnel_registry.register(_config("list", ["203.0.113.0/24", "172.18.0.0/16"]))

    response = await _post(client_from(CONTAINER), real_ip=real_ip)

    _assert_refused(response)
    assert await received_events() == []


async def test_a_refused_sender_gets_403_even_with_a_wrong_secret(
    client_from, tunnel_registry, received_events
):
    await tunnel_registry.register(_config("list", ["203.0.113.0/24"]))

    response = await _post(client_from(NGINX), real_ip="192.0.2.1", secret="wrong-secret")

    _assert_refused(response)
    assert await received_events() == []


async def test_an_allowed_sender_with_a_wrong_secret_still_gets_401(
    client_from, tunnel_registry
):
    await tunnel_registry.register(_config("list", ["203.0.113.0/24"]))

    response = await _post(client_from(NGINX), real_ip="203.0.113.9", secret="wrong-secret")

    assert response.status_code == 401


async def test_the_legacy_route_checks_the_sender_too(
    client_from, tunnel_registry, received_events
):
    await tunnel_registry.register(_config("list", ["198.51.100.0/24"], legacy_path_route=True))

    response = await _post(client_from(NGINX), real_ip=PUBLIC_SENDER, path="/webhooks/hook")

    _assert_refused(response)
    assert await received_events() == []


async def test_an_unknown_route_is_still_404_for_a_refused_sender(client_from, tunnel_registry):
    await tunnel_registry.register(_config("list", ["198.51.100.0/24"]))

    response = await _post(
        client_from(NGINX), real_ip=PUBLIC_SENDER, path=f"/webhooks/{TRIGGER_ID}/other"
    )

    assert response.status_code == 404


async def test_an_empty_json_path_still_answers_an_allowed_sender_with_an_empty_object(
    client_from, tunnel_registry, received_events, monkeypatch
):
    monkeypatch.setattr(settings, "WEBHOOK_EMPTY_JSON_PATHS", "hook")
    await tunnel_registry.register(_config("list", ["203.0.113.0/24"]))

    response = await _post(client_from(NGINX), real_ip="203.0.113.9")

    assert response.status_code == 200
    assert response.json() == {}


@pytest.mark.parametrize(
    "trusted_proxy_host", ["proxy.invalid", None], ids=["unresolvable", "none-configured"]
)
@pytest.mark.parametrize("peer", [NGINX, CONTAINER])
async def test_without_a_resolvable_trusted_proxy_a_list_trigger_refuses_every_request(
    client_from, tunnel_registry, received_events, trusted_proxy_host, peer
):
    await tunnel_registry.register(_config("list", ["203.0.113.0/24", "172.18.0.0/16"]))

    response = await _post(
        client_from(peer, trusted_proxy_host=trusted_proxy_host), real_ip="203.0.113.9"
    )

    _assert_refused(response)
    assert await received_events() == []


@pytest.mark.parametrize(
    "trusted_proxy_host", ["proxy.invalid", None], ids=["unresolvable", "none-configured"]
)
async def test_without_a_resolvable_trusted_proxy_an_any_trigger_still_accepts(
    client_from, tunnel_registry, received_events, trusted_proxy_host
):
    await tunnel_registry.register(_config("any"))

    response = await _post(client_from(NGINX, trusted_proxy_host=trusted_proxy_host))

    assert response.status_code == 200
    assert len(await received_events()) == 1


async def test_changing_only_the_allowed_senders_keeps_the_ngrok_tunnel_and_applies_them(
    client_from, tunnel_registry, received_events, ngrok_environment
):
    def ngrok_config(source_mode: str, allowed_source_cidrs: list[str]) -> NgrokConfigData:
        return NgrokConfigData(
            **_config(source_mode, allowed_source_cidrs).model_dump(),
            auth_token=seal("ngrok-token"),
        )

    await tunnel_registry.register_many(
        WebhookConfigData(ngrok_configs=[ngrok_config("any", [])])
    )
    http_client = client_from(NGINX)
    assert (await _post(http_client, real_ip="192.0.2.1")).status_code == 200

    await tunnel_registry.register_many(
        WebhookConfigData(ngrok_configs=[ngrok_config("list", ["203.0.113.0/24"])])
    )

    assert ngrok_environment.ngrok.connect.call_count == 1
    ngrok_environment.ngrok.disconnect.assert_not_called()
    _assert_refused(await _post(http_client, real_ip="192.0.2.1"))
    assert (await _post(http_client, real_ip="203.0.113.9")).status_code == 200


def test_the_wire_model_refuses_a_mode_other_than_any_and_list():
    with pytest.raises(ValueError, match="source_mode"):
        _config("everyone")


class TestTrustedProxyResolver:
    """The resolver alone, with an injected clock and lookup."""

    OLD_NGINX = "172.18.0.2"
    NEW_NGINX = "172.18.0.9"

    @pytest.fixture
    def clock(self):
        return FakeClock()

    def _resolver(self, lookup, clock, host=PROXY_HOST, **options) -> TrustedProxyResolver:
        return TrustedProxyResolver(
            host,
            lookup=lookup,
            clock=clock,
            cache_seconds=10.0,
            min_lookup_interval_seconds=1.0,
            **options,
        )

    async def _trusted(self, resolver, peer: str) -> bool:
        return await resolver.is_trusted_proxy(parse_address(peer))

    async def test_a_cached_proxy_address_is_trusted_without_a_new_lookup(self, clock):
        lookup = FakeLookup({PROXY_HOST: [self.OLD_NGINX]})
        resolver = self._resolver(lookup, clock)

        assert await self._trusted(resolver, self.OLD_NGINX)
        clock.now += 9.9
        assert await self._trusted(resolver, self.OLD_NGINX)

        assert lookup.calls == 1

    async def test_an_expired_cache_resolves_again_and_drops_a_removed_address(self, clock):
        lookup = FakeLookup({PROXY_HOST: [self.OLD_NGINX]})
        resolver = self._resolver(lookup, clock)
        assert await self._trusted(resolver, self.OLD_NGINX)

        lookup.table[PROXY_HOST] = [self.NEW_NGINX]
        clock.now += 10.0

        assert not await self._trusted(resolver, self.OLD_NGINX)
        assert lookup.calls == 2

    async def test_a_new_proxy_address_is_trusted_on_its_first_request(self, clock):
        lookup = FakeLookup({PROXY_HOST: [self.OLD_NGINX]})
        resolver = self._resolver(lookup, clock)
        assert await self._trusted(resolver, self.OLD_NGINX)

        lookup.table[PROXY_HOST] = [self.NEW_NGINX]
        clock.now += 2.0

        assert await self._trusted(resolver, self.NEW_NGINX)
        assert lookup.calls == 2

    async def test_unknown_peers_resolve_again_at_most_once_per_interval(self, clock):
        lookup = FakeLookup({PROXY_HOST: [self.OLD_NGINX]})
        resolver = self._resolver(lookup, clock)
        assert await self._trusted(resolver, self.OLD_NGINX)
        clock.now += 1.0

        assert not await self._trusted(resolver, CONTAINER)
        clock.now += 0.5
        assert not await self._trusted(resolver, CONTAINER)
        assert not await self._trusted(resolver, "172.18.0.8")
        assert lookup.calls == 2

        clock.now += 0.5
        assert not await self._trusted(resolver, CONTAINER)
        assert lookup.calls == 3

    async def test_a_burst_of_unknown_peers_makes_one_lookup(self, clock):
        lookup = FakeLookup({PROXY_HOST: [self.NEW_NGINX]})
        resolver = self._resolver(lookup, clock)

        answers = await asyncio.gather(
            *(self._trusted(resolver, peer) for peer in [self.NEW_NGINX, CONTAINER] * 10)
        )

        assert answers == [True, False] * 10
        assert lookup.calls == 1

    async def test_a_failed_lookup_trusts_nobody_and_recovers_after_the_interval(self, clock):
        lookup = FakeLookup({})
        resolver = self._resolver(lookup, clock)

        assert not await self._trusted(resolver, self.OLD_NGINX)
        clock.now += 0.5
        assert not await self._trusted(resolver, self.OLD_NGINX)
        assert lookup.calls == 1

        lookup.table[PROXY_HOST] = [self.OLD_NGINX]
        clock.now += 0.5

        assert await self._trusted(resolver, self.OLD_NGINX)
        assert lookup.calls == 2

    async def test_a_lookup_that_never_answers_trusts_nobody_within_the_timeout_and_recovers(
        self, clock
    ):
        lookup = FakeLookup({PROXY_HOST: [self.OLD_NGINX]})
        lookup.hangs = True
        resolver = self._resolver(lookup, clock, lookup_timeout_seconds=0.05)
        logged: list = []
        sink_id = logger.add(logged.append, level="ERROR", format="{message}")
        try:
            # The outer bound fails the test instead of hanging it if the timeout is lost.
            answers = await asyncio.wait_for(
                asyncio.gather(*(self._trusted(resolver, self.OLD_NGINX) for _ in range(5))),
                timeout=1.0,
            )
            assert answers == [False] * 5
            assert lookup.calls == 1

            clock.now += 0.5
            assert not await asyncio.wait_for(self._trusted(resolver, self.OLD_NGINX), 0.02)
            assert lookup.calls == 1

            clock.now += 0.5
            assert not await asyncio.wait_for(self._trusted(resolver, self.OLD_NGINX), 1.0)
            assert lookup.calls == 2
        finally:
            logger.remove(sink_id)
        assert len(logged) == 1
        assert PROXY_HOST in logged[0]

        lookup.hangs = False
        clock.now += 1.0
        assert await self._trusted(resolver, self.OLD_NGINX)
        assert lookup.calls == 3

    async def test_every_address_of_the_name_is_trusted(self, clock):
        lookup = FakeLookup(
            {PROXY_HOST: [self.OLD_NGINX, "fd00::2", "::ffff:172.18.0.3", "not-an-address"]}
        )
        resolver = self._resolver(lookup, clock)

        assert await self._trusted(resolver, self.OLD_NGINX)
        assert await self._trusted(resolver, "fd00::2")
        assert await self._trusted(resolver, "172.18.0.3")
        assert not await self._trusted(resolver, CONTAINER)

    async def test_no_configured_host_trusts_nobody_and_looks_nothing_up(self, clock):
        lookup = FakeLookup({PROXY_HOST: [self.OLD_NGINX]})
        resolver = self._resolver(lookup, clock, host=None)

        assert not await self._trusted(resolver, self.OLD_NGINX)
        assert lookup.calls == 0
