import pytest
from django.core.exceptions import ImproperlyConfigured

from django_app.settings.base import read_recycle_bin_retention_days
from src.shared.envtools import Env

# Same reason as test_env_bool.py: nothing here touches the database, but the
# session-scoped autouse flush in tests/conftest.py needs the test database set up.
pytestmark = pytest.mark.django_db

VARIABLE = "DJANGO_RECYCLE_BIN_RETENTION_DAYS"


def test_reads_a_retention_of_one_day():
    assert read_recycle_bin_retention_days(Env({VARIABLE: "1"})) == 1


# A retention below one day would purge deleted items as soon as they reach the bin.
@pytest.mark.parametrize("value", ["0", "-1", "1.5", "abc"])
def test_refuses_a_value_that_is_not_a_whole_number_of_at_least_one(value):
    with pytest.raises(ImproperlyConfigured, match=VARIABLE):
        read_recycle_bin_retention_days(Env({VARIABLE: value}))
