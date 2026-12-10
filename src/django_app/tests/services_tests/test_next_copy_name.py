import pytest
from django.utils import timezone

from tables.models import Graph
from tables.services.copy_services.helpers import next_copy_name
from tests.rbac_cross_org_fixtures import acme  # noqa: F401


@pytest.mark.django_db
def test_next_copy_name_ignores_soft_deleted_rows(acme):  # noqa: F811
    Graph.objects.create(
        name="Flow", org=acme, active=False, soft_deleted_at=timezone.now()
    )

    assert next_copy_name(Graph, org_id=acme.id, base_name="Flow") == "Flow"
