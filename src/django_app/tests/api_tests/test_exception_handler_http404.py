import json

import pytest
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.http import Http404

from tests.error_envelope import details_by_attr, error_codes
from utils.exception_handler import custom_exception_handler


@pytest.fixture(params=[True, False], ids=["debug_on", "debug_off"])
def any_debug(request, monkeypatch):
    """Run the test under both `DEBUG` values, since the handler branches on it."""
    monkeypatch.setattr("utils.exception_handler.DEBUG", request.param)
    return request.param


@pytest.mark.parametrize(
    "exc,status_code,code",
    [
        pytest.param(Http404("No Graph matches the given query."), 404, "not_found", id="http404"),
        pytest.param(DjangoPermissionDenied("Nope."), 403, "permission_denied", id="permission-denied"),
    ],
)
def test_django_errors_render_with_their_status(any_debug, exc, status_code, code):
    response = custom_exception_handler(exc, {})

    assert response.status_code == status_code
    assert error_codes(response.data) == [code]


def test_http404_answers_not_found_without_naming_the_model(any_debug):
    """`get_object_or_404()` names the model it looked in; that internal name never reaches the client."""
    response = custom_exception_handler(Http404("No Graph matches the given query."), {})

    assert response.status_code == 404
    assert error_codes(response.data) == ["not_found"]
    assert details_by_attr(response.data) == {None: ["Not found."]}
    assert "Graph" not in json.dumps(response.data)


def test_unknown_exception_text_is_not_returned(monkeypatch):
    monkeypatch.setattr("utils.exception_handler.DEBUG", False)
    error = RuntimeError('relation "tables_secret" does not exist at character 15')

    response = custom_exception_handler(error, {})

    assert response.status_code == 500
    assert b"tables_secret" not in response.content
