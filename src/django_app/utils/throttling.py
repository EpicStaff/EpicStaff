from dataclasses import dataclass

from django.core.cache.backends.base import BaseCache
from rest_framework.throttling import SimpleRateThrottle

# A window's counter outlives its window by this much, so a request that read the clock in
# the window's last moment still finds the counter it is about to increment.
WINDOW_COUNTER_GRACE_SECONDS = 10


@dataclass(frozen=True)
class WindowCount:
    requests_in_window: int
    seconds_until_next_window: float


def count_request_in_window(
    cache: BaseCache, key: str, window_seconds: int, now: float
) -> WindowCount:
    """Count one request against `key` in the clock-aligned window holding `now`.

    The counter is `<key>:<window index>`. `add` creates it only when absent and `incr` is
    one atomic increment in the cache (Redis `INCR`), so concurrent requests on any worker
    each get their own count: none can read a stale total and overwrite another's request.
    Every request is counted, refused ones too; that cannot push the window back, because a
    window ends at a fixed time.

    Returns:
        This request's position in the window (1 for the first), and the seconds left until
        the next window starts.
    """
    window_index = int(now // window_seconds)
    window_key = _window_counter_key(key, window_index)
    timeout = window_seconds + WINDOW_COUNTER_GRACE_SECONDS
    cache.add(window_key, 0, timeout=timeout)
    try:
        requests_in_window = cache.incr(window_key)
    except ValueError:
        # The counter expired between `add` and `incr` (the worker stalled past the grace
        # period). The failed `incr` counted nothing, so creating it again loses no request.
        cache.add(window_key, 0, timeout=timeout)
        requests_in_window = cache.incr(window_key)
    return WindowCount(requests_in_window, (window_index + 1) * window_seconds - now)


def clear_window_counts(cache: BaseCache, key: str, window_seconds: int, now: float) -> None:
    """Forget every request counted against `key` in the window holding `now`.

    The previous window's counter is cleared too: it outlives its window by
    `WINDOW_COUNTER_GRACE_SECONDS`, and a request that read the clock just before the boundary
    is still judged against it. Requests counted after this call fill the counter again, so it
    lifts a limit once without switching it off.
    """
    window_index = int(now // window_seconds)
    cache.delete_many(
        [_window_counter_key(key, window_index), _window_counter_key(key, window_index - 1)]
    )


def _window_counter_key(key: str, window_index: int) -> str:
    return f"{key}:{window_index}"


class FixedWindowRateThrottle(SimpleRateThrottle):
    """A `SimpleRateThrottle` that counts with one atomic counter per fixed window.

    DRF's stock counter reads the list of earlier requests, appends to it and writes it
    back: two steps, so requests arriving together all read the same old list, all pass,
    and overwrite each other's writes, and the next burst starts from a nearly empty list.
    Here each request is a single atomic increment, so at most `num_requests` requests pass
    in a window however many arrive at once.

    Trade-off: windows are aligned to the clock, so a caller can spend one window's budget
    at its end and the next window's at its start, up to twice the rate across a boundary
    and never more. `Retry-After` is the time left until the next window.

    Subclasses set `scope` (or `rate`) and `get_cache_key` as for any `SimpleRateThrottle`.
    """

    seconds_until_next_window: float | None = None

    def allow_request(self, request, view) -> bool:
        if self.rate is None:
            return True
        self.key = self.get_cache_key(request, view)
        if self.key is None:
            return True
        count = count_request_in_window(self.cache, self.key, self.duration, self.timer())
        self.seconds_until_next_window = count.seconds_until_next_window
        return count.requests_in_window <= self.num_requests

    def wait(self) -> float | None:
        return self.seconds_until_next_window
