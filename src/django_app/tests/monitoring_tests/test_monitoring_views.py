import sys

import pytest
from django.http import HttpResponse
from django.urls import path
from prometheus_client import REGISTRY

# The module the web servers run: importing it registers what only they report.
from django_app import asgi  # noqa: F401


def _requests_total(status_code: str) -> float:
    labels = {"method": "GET", "status_code": status_code}
    return REGISTRY.get_sample_value("epicstaff_http_requests_total", labels) or 0


def _requests_in_progress() -> float | None:
    return REGISTRY.get_sample_value("epicstaff_http_requests_in_progress", {"method": "GET"})


def report_requests_in_progress(request):
    return HttpResponse(str(_requests_in_progress()))


urlpatterns = [path("in-progress/", report_requests_in_progress)]


@pytest.fixture
def in_progress_urlconf(settings):
    settings.ROOT_URLCONF = sys.modules[__name__].__name__


def test_health_answers_ok(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_metrics_has_process_and_http_series(client):
    client.get("/api/no-such-route/")

    body = client.get("/metrics").content.decode()

    assert "process_start_time_seconds" in body
    assert 'epicstaff_http_requests_total{method="GET",status_code="404"}' in body
    assert 'epicstaff_http_request_duration_seconds_count{method="GET"}' in body


@pytest.mark.django_db
def test_metrics_of_a_web_server_have_its_database_pool(client):
    body = client.get("/metrics").content.decode()

    assert 'epicstaff_django_db_pool_connections{state="in_use"}' in body
    assert 'epicstaff_django_db_pool_connections{state="available"}' in body


def test_a_request_counts_once_under_its_status(client):
    before = _requests_total("404")

    client.get("/api/no-such-route/")

    assert _requests_total("404") == before + 1


def test_a_method_outside_the_known_ones_is_counted_as_other(client):
    client.generic("BREW", "/api/no-such-route/")

    labels = {"method": "OTHER", "status_code": "404"}
    assert REGISTRY.get_sample_value("epicstaff_http_requests_total", labels) == 1
    assert REGISTRY.get_sample_value("epicstaff_http_requests_total", {**labels, "method": "BREW"}) is None


def test_scrapes_and_health_checks_are_not_counted(client):
    before = _requests_total("200")

    client.get("/health")
    client.get("/metrics")

    assert _requests_total("200") == before


def test_a_request_is_in_progress_only_while_it_runs(client, in_progress_urlconf):
    during = client.get("/in-progress/").content.decode()

    assert during == "1.0"
    assert _requests_in_progress() == 0


def test_old_health_route_is_gone(client):
    assert client.get("/ht/").status_code == 404
