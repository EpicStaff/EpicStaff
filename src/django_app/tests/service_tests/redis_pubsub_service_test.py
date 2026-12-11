import pytest

from tables.services.session_token_usage import sum_token_usage

# None of these tests touch the database themselves, but tests/conftest.py has an
# autouse `heal_builtin_roles` fixture that queries the Role table before every
# db test. Without a test that pulls in the `db` fixture, pytest-django never
# swaps the connection to the test database, so that query (and any future one
# added here) would hit the real dev database instead.
pytestmark = pytest.mark.django_db


def _with_token_usage(token_usage: dict) -> dict:
    return {"message_type": "agent", "token_usage": token_usage}


def test_sum_token_usage_sums_every_field_and_tolerates_old_or_empty_messages():
    total_usage = sum_token_usage(
        [
            _with_token_usage(
                {
                    "total_tokens": 100,
                    "prompt_tokens": 60,
                    "completion_tokens": 40,
                    "successful_requests": 1,
                    "cached_prompt_tokens": 20,
                    "cache_write_prompt_tokens": 10,
                    "total_cost_usd": 0.0012,
                }
            ),
            # Older crew messages carry neither cache tokens nor a cost.
            _with_token_usage(
                {
                    "total_tokens": 50,
                    "prompt_tokens": 30,
                    "completion_tokens": 20,
                    "successful_requests": 1,
                }
            ),
            {"message_type": "finish", "output": "plain text"},
            {},
            None,
        ]
    )

    assert total_usage == pytest.approx(
        {
            "total_tokens": 150,
            "prompt_tokens": 90,
            "completion_tokens": 60,
            "successful_requests": 2,
            "cached_prompt_tokens": 20,
            "cache_write_prompt_tokens": 10,
            "total_cost_usd": 0.0012,
        }
    )

