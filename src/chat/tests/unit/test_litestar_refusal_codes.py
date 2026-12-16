import pytest
from litestar import Litestar, post
from litestar.testing import TestClient
from presentation.rest.error_handlers import get_error_handlers

from tests.errors import first_error


@post("/echo")
async def echo(data: dict) -> dict:
    return data


def _client() -> TestClient:
    return TestClient(Litestar(route_handlers=[echo], exception_handlers=get_error_handlers()))


@pytest.mark.parametrize(
    "body",
    ["{", r'{"text": "\ud800"}'],
    ids=["malformed-json", "lone-surrogate-escape"],
)
def test_a_body_litestar_cannot_decode_keeps_chats_validation_error_code(body):
    # Not a ValidationException: foundation alone would answer it `bad_request`, which the desk dialogs do not read.
    with _client() as client:
        response = client.post("/echo", content=body, headers={"Content-Type": "application/json"})
    assert (response.status_code, first_error(response)["code"]) == (400, "validation_error")


def test_litestar_refusals_other_than_400_keep_foundations_codes():
    with _client() as client:
        unknown_route = client.post("/missing", json={})
        wrong_method = client.get("/echo")
    assert (unknown_route.status_code, first_error(unknown_route)["code"]) == (404, "not_found")
    assert (wrong_method.status_code, first_error(wrong_method)["code"]) == (405, "method_not_allowed")
