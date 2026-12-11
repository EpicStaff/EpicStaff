import pytest

from tables.models import KeyValueTable
from rbac.models import Organization


@pytest.mark.django_db
def test_same_table_name_allowed_in_another_org(default_org):
    other_org = Organization.objects.create(name="Other org")
    KeyValueTable.objects.create(org=default_org, name="Customers")
    KeyValueTable.objects.create(org=other_org, name="Customers")

    assert KeyValueTable.objects.filter(name="Customers").count() == 2
