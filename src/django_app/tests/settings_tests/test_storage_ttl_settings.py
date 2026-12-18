"""The lifetime django_app gives every per-run storage account it mints.

Invariant: STORAGE_TEMP_CREDENTIALS_TTL_HOURS is always positive. The storage backend
expires the account itself, and that expiry is what ends a key whose revoke failed, so a
value of zero or below (an account that never expires) is replaced by 24 hours and the
operator is warned at startup. An unset value also means 24 hours.
"""

import importlib
from collections.abc import Callable, Iterator

import pytest
from loguru import logger

import django_app.settings.storage as storage_settings
from django_app.settings import env

TTL_VARIABLE = "STORAGE_TEMP_CREDENTIALS_TTL_HOURS"


@pytest.fixture
def load_settings() -> Iterator[Callable[[str | None], tuple[int, list[str]]]]:
    """Re-run the storage settings module against a TTL value (None = unset).

    Returns the resulting TTL and the warnings logged while loading. The module reads the
    TTL at import from the `env` the settings package read once, so the test edits that
    `env` and reloads the module. The original value is put back and the module reloaded
    again, so later tests see the real settings.
    """
    original = env._envs.get(TTL_VARIABLE)
    warnings: list[str] = []
    sink_id = logger.add(lambda message: warnings.append(str(message)), level="WARNING")

    def _load(ttl_value: str | None) -> tuple[int, list[str]]:
        if ttl_value is None:
            env._envs.pop(TTL_VARIABLE, None)
        else:
            env._envs[TTL_VARIABLE] = ttl_value
        warnings.clear()
        module = importlib.reload(storage_settings)
        return module.STORAGE_TEMP_CREDENTIALS_TTL_HOURS, list(warnings)

    yield _load

    logger.remove(sink_id)
    if original is None:
        env._envs.pop(TTL_VARIABLE, None)
    else:
        env._envs[TTL_VARIABLE] = original
    importlib.reload(storage_settings)


@pytest.mark.parametrize(
    ("ttl_value", "expected_ttl", "warned"),
    [
        ("0", 24, True),
        ("-5", 24, True),
        ("6", 6, False),
        (None, 24, False),
    ],
    ids=["zero-falls-back-to-a-day", "negative-falls-back-to-a-day", "positive-is-kept", "unset-is-a-day"],
)
def test_the_temporary_account_ttl_is_always_positive(load_settings, ttl_value, expected_ttl, warned):
    ttl, warnings = load_settings(ttl_value)

    assert ttl == expected_ttl
    assert any(TTL_VARIABLE in warning for warning in warnings) is warned
