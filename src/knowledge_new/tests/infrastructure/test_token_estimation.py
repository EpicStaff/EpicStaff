import pytest
from infrastructure.token_estimation import qualified_model_name


@pytest.mark.parametrize(
    ("provider", "model"),
    [
        ("gemini", "gemini-embedding-001"),
        ("gemini", "gemini/gemini-embedding-001"),
        ("google_ai", "gemini/gemini-embedding-001"),
        ("Google_AI", "gemini-embedding-001"),
    ],
)
def test_every_row_of_a_model_has_one_lookup_name(provider, model):
    assert qualified_model_name(provider, model) == "gemini/gemini-embedding-001"
