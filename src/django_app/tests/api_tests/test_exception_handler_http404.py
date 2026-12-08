import pytest
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.http import Http404

from utils.exception_handler import custom_exception_handler


@pytest.fixture(params=[True, False], ids=["debug_on", "debug_off"])
def any_debug(request, monkeypatch):
    """Run the test under both `DEBUG` values, since the handler branches on it."""
    monkeypatch.setattr("utils.exception_handler.DEBUG", request.param)
    return request.param


@pytest.mark.parametrize(
    "exc,status_code",
    [
        pytest.param(Http404("No Graph matches the given query."), 404, id="http404"),
        pytest.param(DjangoPermissionDenied("Nope."), 403, id="permission-denied"),
    ],
)
def test_django_errors_render_with_their_status(any_debug, exc, status_code):
    response = custom_exception_handler(exc, {})

    assert response.status_code == status_code
    assert response.data["status_code"] == status_code


def test_unknown_exception_text_is_not_returned(monkeypatch):
    monkeypatch.setattr("utils.exception_handler.DEBUG", False)
    error = RuntimeError('relation "tables_secret" does not exist at character 15')

    response = custom_exception_handler(error, {})

    assert response.status_code == 500
    assert b"tables_secret" not in response.content
