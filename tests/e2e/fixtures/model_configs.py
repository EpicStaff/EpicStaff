"""Built-in model rows of the openai provider, as the model APIs list them.

openai_provider_id -> builtin_llm_models, builtin_embedding_models
"""

import pytest

from helpers.api import ApiClient, page_results

PAGE_LIMIT = 1000


@pytest.fixture(scope="session")
def builtin_llm_models(user_client: ApiClient, openai_provider_id: int) -> list[dict]:
    """The visible built-in LLM model rows of openai, deprecated ones included (`upload_models`)."""
    return page_results(
        user_client.get(
            "/api/llm-models/",
            params={
                "llm_provider": openai_provider_id,
                "predefined": "true",
                "is_visible": "true",
                "limit": PAGE_LIMIT,
            },
        ).json()
    )


@pytest.fixture(scope="session")
def builtin_embedding_models(user_client: ApiClient, openai_provider_id: int) -> list[dict]:
    return page_results(
        user_client.get(
            "/api/embedding-models/",
            params={
                "embedding_provider": openai_provider_id,
                "predefined": "true",
                "is_visible": "true",
                "limit": PAGE_LIMIT,
            },
        ).json()
    )
