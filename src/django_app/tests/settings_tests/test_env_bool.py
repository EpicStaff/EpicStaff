import pytest

from src.shared.envtools import Env, EnvironmentNotFoundError

# None of these tests touch the database, but tests/conftest.py has a session-scoped
# autouse `flush_test_db_once` fixture that calls `flush`. Without a test that pulls in
# the `db` fixture, pytest-django never swaps the connection to test_crew and that
# flush targets the real `crew` dev database.
pytestmark = pytest.mark.django_db

PROBE = "EPICSTAFF_PROBE_BOOL"


@pytest.mark.parametrize(
    ("value", "expected"),
    [("true", True), ("1", True), (" Yes\n", True), ("false", False), ("0", False), ("  Off ", False)],
)
def test_a_recognised_value_is_parsed(monkeypatch, value, expected):
    monkeypatch.setenv(PROBE, value)

    assert Env().bool(PROBE) is expected


@pytest.mark.parametrize("value", ["flase", "2", ""], ids=["typo", "number", "empty"])
def test_an_unrecognised_value_fails_even_with_a_default(monkeypatch, value):
    monkeypatch.setenv(PROBE, value)

    with pytest.raises(ValueError):
        Env().bool(PROBE, True)


def test_an_unset_variable_fails_without_a_default_and_returns_it_otherwise(monkeypatch):
    monkeypatch.delenv(PROBE, raising=False)

    with pytest.raises(EnvironmentNotFoundError):
        Env().bool(PROBE)
    assert Env().bool(PROBE, False) is False
