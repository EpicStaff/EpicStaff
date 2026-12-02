"""Rate throttles count every request exactly once, however many arrive at the same moment.

Runs against the real Redis cache: the property under test is that the counter update is
atomic across concurrent workers, which no in-process fake can show. Each test gets a cache
key prefix of its own, so parallel test runs sharing that Redis cannot touch its counters.
"""

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.conf import settings
from django.core.cache import cache
from django.test import override_settings
from rbac.throttles import LoginAccountThrottle, LoginIpThrottle
from rest_framework.parsers import JSONParser
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory
from utils.throttling import count_request_in_window

# 30 s into a minute and into an hour: 1_800_000_000 is a multiple of 3600.
FROZEN_NOW = 1_800_000_030.0
LOGIN_VIEW = SimpleNamespace(throttle_account_field="email")


@pytest.fixture(autouse=True)
def isolated_cache():
    default_cache = settings.CACHES["default"]
    isolated = {
        **default_cache,
        "KEY_PREFIX": f"throttle-concurrency-{uuid.uuid4().hex}",
        # A connection dropped under the burst fails the test instead of hanging it.
        "OPTIONS": {**default_cache["OPTIONS"], "SOCKET_CONNECT_TIMEOUT": 5, "SOCKET_TIMEOUT": 5},
    }
    with override_settings(CACHES={"default": isolated}):
        yield


@pytest.fixture
def frozen_clock():
    clock = {"now": FROZEN_NOW}
    with (
        patch.object(LoginAccountThrottle, "timer", staticmethod(lambda: clock["now"])),
        patch.object(LoginIpThrottle, "timer", staticmethod(lambda: clock["now"])),
    ):
        yield clock


def _login_request(email, address="10.0.0.1"):
    django_request = APIRequestFactory().post(
        "/api/auth/login/", {"email": email, "password": "guess"}, format="json", REMOTE_ADDR=address
    )
    return Request(django_request, parsers=[JSONParser()])


def _allow_in_parallel(throttle_class, make_request, request_count):
    """Run `request_count` allow_request calls released at the same instant; return the verdicts."""
    start = threading.Barrier(request_count, timeout=30)

    def one_request(index):
        request = make_request(index)
        throttle = throttle_class()
        start.wait()
        return throttle.allow_request(request, LOGIN_VIEW)

    with ThreadPoolExecutor(max_workers=request_count) as pool:
        return list(pool.map(one_request, range(request_count)))


def _allow_one(throttle_class, request):
    return throttle_class().allow_request(request, LOGIN_VIEW)


@pytest.mark.parametrize(
    ("throttle_class", "make_request"),
    [
        pytest.param(LoginAccountThrottle, lambda index: _login_request("victim@example.com", f"10.0.3.{index}"), id="per-account"),
        pytest.param(LoginIpThrottle, lambda index: _login_request(f"victim{index}@example.com"), id="per-ip"),
    ],
)
def test_a_simultaneous_burst_passes_no_more_than_the_rate(frozen_clock, throttle_class, make_request):
    with patch.object(throttle_class, "rate", "10/hour", create=True):
        verdicts = _allow_in_parallel(throttle_class, make_request, request_count=30)
    # Raising the budget to 31 shows the window's count: only the 31st request fits, so all
    # 30 of the burst were counted, the 20 refused ones included.
    with patch.object(throttle_class, "rate", "31/hour", create=True):
        after_burst = [_allow_one(throttle_class, make_request(index)) for index in (30, 31)]

    assert verdicts.count(True) == 10
    assert after_burst == [True, False]


def test_every_request_of_a_burst_is_counted(frozen_clock):
    with patch.object(LoginAccountThrottle, "rate", "30/hour", create=True):
        burst = _allow_in_parallel(
            LoginAccountThrottle, lambda index: _login_request("victim@example.com", f"10.0.4.{index}"), request_count=20
        )
        after_burst = [_allow_one(LoginAccountThrottle, _login_request("victim@example.com")) for _ in range(11)]

    assert burst == [True] * 20
    # 20 counted, so exactly 10 of the 30 are left.
    assert after_burst == [True] * 10 + [False]


def test_a_spent_budget_returns_at_the_next_window_and_retry_after_counts_down_to_it(frozen_clock):
    request = _login_request("victim@example.com")
    with patch.object(LoginAccountThrottle, "rate", "2/min", create=True):
        assert [_allow_one(LoginAccountThrottle, request) for _ in range(2)] == [True, True]
        refused = LoginAccountThrottle()

        assert refused.allow_request(request, LOGIN_VIEW) is False
        assert refused.wait() == 30

        frozen_clock["now"] = FROZEN_NOW + 30
        assert _allow_one(LoginAccountThrottle, request) is True


class CacheLosingTheCounterOnce:
    """The real cache, except the counter expires once between `add` and `incr`.

    Stands in for a worker that stalls past the counter's lifetime between the two calls.
    """

    def __init__(self):
        self.has_expired = False

    def add(self, key, value, timeout):
        return cache.add(key, value, timeout=timeout)

    def incr(self, key):
        if not self.has_expired:
            self.has_expired = True
            cache.delete(key)
        return cache.incr(key)


def test_a_counter_that_expires_between_add_and_incr_still_counts_the_request():
    lossy_cache = CacheLosingTheCounterOnce()

    first = count_request_in_window(lossy_cache, "expiring-counter", 60, FROZEN_NOW)
    second = count_request_in_window(lossy_cache, "expiring-counter", 60, FROZEN_NOW)

    assert (first.requests_in_window, second.requests_in_window) == (1, 2)
