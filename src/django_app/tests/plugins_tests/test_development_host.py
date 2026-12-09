"""The one host plugin development mode routes to, resolved by django_app and cached."""

import socket

import pytest
from plugins.development.development_host import ADDRESS_CACHE_SECONDS, DevelopmentHost

from tests.plugins_tests.conftest import FakeResolver


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _host(resolver, clock=None) -> DevelopmentHost:
    return DevelopmentHost(resolver=resolver, clock=clock or FakeClock())


def test_only_host_docker_internal_is_resolved_and_only_for_ipv4():
    resolver = FakeResolver("192.168.65.254")

    assert _host(resolver).address() == "192.168.65.254"
    assert resolver.calls == [("host.docker.internal", None, socket.AF_INET, socket.SOCK_STREAM)]


def _ipv6_then_two_ipv4(*args):
    return [
        (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("fdc4:f303:9324::254", 0, 0, 0)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.65.254", 0)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.65.253", 0)),
    ]


def _ipv6_only(*args):
    return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("fdc4:f303:9324::254", 0, 0, 0))]


def _unreachable(*args):
    raise OSError("network is unreachable")


@pytest.mark.parametrize(
    ("resolver", "expected"),
    [(_ipv6_then_two_ipv4, "192.168.65.254"), (_ipv6_only, None), (_unreachable, None)],
    ids=["first-ipv4-wins", "no-ipv4", "lookup-error"],
)
def test_the_address_is_the_first_ipv4_answer_or_none(resolver, expected):
    assert _host(resolver).address() == expected


def test_an_address_is_kept_for_sixty_seconds():
    resolver = FakeResolver("192.168.65.254")
    clock = FakeClock()
    host = _host(resolver, clock)

    host.address()
    resolver.address = "192.168.65.200"
    clock.now += ADDRESS_CACHE_SECONDS - 1
    within = host.address()
    clock.now += 1
    after = host.address()

    assert (within, after) == ("192.168.65.254", "192.168.65.200")


def test_a_failure_is_kept_as_no_address_until_the_window_ends():
    resolver = FakeResolver(None)
    clock = FakeClock()
    host = _host(resolver, clock)

    answers = [host.address() for _ in range(3)]
    clock.now += ADDRESS_CACHE_SECONDS
    answers.append(host.address())

    assert answers == [None, None, None, None]
    assert len(resolver.calls) == 2
