import pytest

from api.client_error_events import client_error_event
from application.client_error import ClientErrorCode


@pytest.mark.parametrize("code", list(ClientErrorCode))
def test_every_client_error_code_has_an_error_event_with_a_message(code):
    event = client_error_event(code)

    assert event["type"] == "error"
    assert event["message"]


def test_client_error_event_words_a_code():
    assert client_error_event(ClientErrorCode.INVALID_JSON) == {
        "type": "error",
        "message": "Invalid JSON format",
    }
