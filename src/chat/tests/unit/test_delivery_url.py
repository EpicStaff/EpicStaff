"""Which delivery URLs a desk may push to: the chat service must never be made to call inside its network."""

import pytest
from domain.errors import ChatError
from tests.bot_api import FakeHostResolver

PUBLIC = "93.184.216.34"
HOST = "bot.example.com"


async def _check(url: str, addresses: list[str] | None, *, allow_private: bool = False) -> None:
    from application.delivery_url import check_delivery_url

    resolver = FakeHostResolver({HOST: addresses} if addresses is not None else {})
    await check_delivery_url(url, resolver=resolver, allow_private=allow_private)


def _padded_url(length: int) -> str:
    prefix = f"https://{HOST}/"
    return prefix + "a" * (length - len(prefix))


@pytest.mark.parametrize(("url", "addresses"), [
    (f"http://{HOST}/hook", [PUBLIC]),
    (_padded_url(2049), [PUBLIC]),
    (f"https://{PUBLIC}/hook", [PUBLIC]),
    ("https://[2606:2800:220:1:248:1893:25c8:1946]/hook", [PUBLIC]),
    (f"https://{HOST}/hook", None),
    (f"https://{HOST}/hook", ["10.0.0.5"]),
    (f"https://{HOST}/hook", ["127.0.0.1"]),
    (f"https://{HOST}/hook", ["169.254.1.1"]),
    (f"https://{HOST}/hook", ["100.64.0.1"]),
    (f"https://{HOST}/hook", ["::1"]),
    (f"https://{HOST}/hook", [PUBLIC, "10.0.0.5"]),
], ids=[
    "http", "2049 characters", "an IPv4 literal", "an IPv6 literal", "does not resolve", "private", "loopback",
    "link-local", "carrier-grade NAT", "IPv6 loopback", "one public and one private address",
])
async def test_a_url_that_could_reach_inside_is_refused_on_the_delivery_url_field(url, addresses):
    with pytest.raises(ChatError) as refused:
        await _check(url, addresses)
    assert (refused.value.status_code, refused.value.code, refused.value.extra.get("field")) == (400, "validation_error", "delivery_url")


@pytest.mark.parametrize("url", [f"https://{HOST}/hook", _padded_url(2048)], ids=["public https", "2048 characters"])
async def test_an_https_url_whose_host_resolves_only_to_public_addresses_is_accepted(url):
    await _check(url, [PUBLIC])


@pytest.mark.parametrize(("url", "addresses"), [
    (f"http://{HOST}/hook", ["10.0.0.5"]),
    (f"https://{HOST}/hook", ["127.0.0.1"]),
], ids=["http to a private address", "https to loopback"])
async def test_the_local_testing_setting_accepts_http_and_private_addresses(url, addresses):
    await _check(url, addresses, allow_private=True)
