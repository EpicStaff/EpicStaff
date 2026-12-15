"""The query-language text a search or export request may carry.

The cap keeps an oversized `query` from ever reaching the parser; the app answers the
model's refusal with its 422 validation envelope (test_error_responses.py).
"""

import pytest
from pydantic import ValidationError

from app.domains.sessions.schemas import SessionExportRequest, SessionSearchRequest
from app.domains.user_actions.schemas import UserActionExportRequest, UserActionSearchRequest

REQUEST_MODELS = [
    SessionSearchRequest,
    SessionExportRequest,
    UserActionSearchRequest,
    UserActionExportRequest,
]
MODEL_IDS = [model.__name__ for model in REQUEST_MODELS]


@pytest.mark.parametrize("request_model", REQUEST_MODELS, ids=MODEL_IDS)
def test_query_of_20000_characters_is_accepted(request_model):
    request = request_model(query="x" * 20_000)

    assert len(request.query) == 20_000


@pytest.mark.parametrize("request_model", REQUEST_MODELS, ids=MODEL_IDS)
def test_query_longer_than_20000_characters_is_rejected(request_model):
    with pytest.raises(ValidationError) as raised:
        request_model(query="x" * 20_001)

    assert [error["loc"] for error in raised.value.errors()] == [("query",)]
