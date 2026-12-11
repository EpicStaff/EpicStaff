import pytest

from django_app.settings.base import parse_callback_hosts


@pytest.mark.parametrize(
    "values, expected",
    [(None, []), ([" Chat ", "", "api"], ["chat", "api"])],
)
def test_parse_callback_hosts(values, expected):
    assert parse_callback_hosts(values) == expected
