import pytest

from foundation.utils.monitoring.http_metrics import RequestMetricsMiddleware
from prometheus_client import REGISTRY


def _requests_total(method: str, status_code: str) -> float:
    labels = {"method": method, "status_code": status_code}
    return REGISTRY.get_sample_value("epicstaff_http_requests_total", labels) or 0


def _in_progress(method: str = "GET") -> float:
    labels = {"method": method}
    return REGISTRY.get_sample_value("epicstaff_http_requests_in_progress", labels) or 0


def _durations_observed(method: str = "GET") -> float:
    name = "epicstaff_http_request_duration_seconds_count"
    return REGISTRY.get_sample_value(name, {"method": method}) or 0


async def _nothing_to_receive():
    return {"type": "http.disconnect"}


async def _discard(message):
    pass


def _http(method: str = "GET", path: str = "/") -> dict:
    return {"type": "http", "method": method, "path": path}


def _answering(status: int, seen_in_progress: list[float] | None = None):
    async def app(scope, receive, send):
        if seen_in_progress is not None:
            seen_in_progress.append(_in_progress(scope["method"]))
        await send({"type": "http.response.start", "status": status, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    return app


async def test_a_request_counts_once_under_its_method_and_status():
    before = _requests_total("GET", "404")
    observed_before = _durations_observed()

    await RequestMetricsMiddleware(_answering(404))(_http(), _nothing_to_receive, _discard)

    assert _requests_total("GET", "404") == before + 1
    assert _durations_observed() == observed_before + 1


async def test_a_request_is_in_progress_until_its_response_starts():
    seen: list[float] = []
    before = _in_progress()

    await RequestMetricsMiddleware(_answering(200, seen))(_http(), _nothing_to_receive, _discard)

    assert seen == [before + 1]
    assert _in_progress() == before


async def test_a_stream_is_not_in_progress_while_it_streams():
    during_stream: list[float] = []
    before = _in_progress()

    async def stream(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        during_stream.append(_in_progress())
        await send({"type": "http.response.body", "body": b"event", "more_body": True})

    await RequestMetricsMiddleware(stream)(_http(), _nothing_to_receive, _discard)

    assert during_stream == [before]


async def test_a_request_that_fails_before_answering_counts_as_500():
    before = _requests_total("GET", "500")
    in_progress_before = _in_progress()

    async def crash(scope, receive, send):
        raise RuntimeError("handler crashed")

    with pytest.raises(RuntimeError):
        await RequestMetricsMiddleware(crash)(_http(), _nothing_to_receive, _discard)

    assert _requests_total("GET", "500") == before + 1
    assert _in_progress() == in_progress_before


async def test_a_method_outside_the_known_ones_is_counted_as_other():
    before = _requests_total("OTHER", "200")

    await RequestMetricsMiddleware(_answering(200))(_http("BREW"), _nothing_to_receive, _discard)

    assert _requests_total("OTHER", "200") == before + 1
    assert _requests_total("BREW", "200") == 0


async def test_a_websocket_is_passed_through_uncounted():
    reached: list[str] = []
    before = _in_progress()

    async def websocket_app(scope, receive, send):
        reached.append(scope["type"])

    await RequestMetricsMiddleware(websocket_app)(
        {"type": "websocket"}, _nothing_to_receive, _discard
    )

    assert reached == ["websocket"]
    assert _in_progress() == before


async def test_a_request_under_an_excluded_prefix_passes_through_uncounted():
    before = _requests_total("GET", "204")
    observed_before = _durations_observed()
    in_progress_before = _in_progress()
    seen: list[float] = []
    middleware = RequestMetricsMiddleware(
        _answering(204, seen), excluded_path_prefixes=("/worker/",)
    )

    await middleware(_http(path="/worker/jobs"), _nothing_to_receive, _discard)
    await middleware(_http(path="/workers"), _nothing_to_receive, _discard)

    assert _requests_total("GET", "204") == before + 1
    assert _durations_observed() == observed_before + 1
    # Only the second request, outside the prefix, was in progress while it ran.
    assert seen == [in_progress_before, in_progress_before + 1]
