"""How the scrape-element tool fetches an agent-supplied URL.

The tool is uploaded as standalone source, so it carries its own copy of the SSRF
guard (kept in sync by test_ssrf_guard_drift.py) and its own redirect-following
fetch; this file checks both through the tool's main().
"""

import pytest
from conftest import FakeResponse, load_tool_main, make_fake_requests_get

PAGE = "http://example.com/page"


@pytest.fixture
def module():
    return load_tool_main("crewai_scrape_element_from_website_tool")


def _scrape(module, url):
    return module.main(website_url=url, css_element="p")


@pytest.mark.parametrize(
    ("url", "reason"),
    [("http://127.0.0.1/", "SSRF"), ("http://169.254.169.254/", "SSRF"), ("ftp://example.com/file", "scheme")],
    ids=["loopback", "cloud-metadata", "non-http-scheme"],
)
def test_unsafe_url_is_refused_before_any_request(module, monkeypatch, url, reason):
    monkeypatch.setattr(module.requests, "get", make_fake_requests_get({}))

    result = _scrape(module, url)

    assert result.startswith("Error:")
    assert reason in result


def test_same_host_redirect_is_followed(module, monkeypatch):
    monkeypatch.setattr(module.requests, "get", make_fake_requests_get({
        PAGE: FakeResponse(status_code=301, headers={"location": "https://example.com/page"}),
        "https://example.com/page": FakeResponse(text="<html><body><p>Hello</p></body></html>"),
    }))

    assert _scrape(module, PAGE) == "Hello"


@pytest.mark.parametrize(
    "target",
    ["http://127.0.0.1/", "http://evil.example.net/"],
    ids=["to-loopback", "to-another-host"],
)
def test_redirect_off_the_host_is_handed_back_to_the_agent(module, monkeypatch, target):
    """The agent must call again with the new URL, so it passes the guard again."""
    monkeypatch.setattr(module.requests, "get", make_fake_requests_get({
        PAGE: FakeResponse(status_code=302, headers={"location": target}),
    }))

    assert _scrape(module, PAGE) == f"Redirects to {target} — call again with that URL"


def test_redirect_loop_stops_at_the_hop_cap(module, monkeypatch):
    monkeypatch.setattr(module.requests, "get", make_fake_requests_get({
        PAGE: FakeResponse(status_code=302, headers={"location": PAGE}),
    }))

    result = _scrape(module, PAGE)

    assert "exceeded max redirects" in result
    assert str(module.MAX_REDIRECTS) in result
