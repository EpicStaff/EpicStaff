"""What a row links to now, binned rows included: the lookup KeptLinkPrimaryKeyRelatedField
uses to keep links to binned rows."""

from types import SimpleNamespace

import pytest
from tables.models import PythonCode, Secret
from tables.serializers.utils.persisted_links import current_linked_ids
from tables.services.secrets.secret_service import secret_service
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db


def test_current_linked_ids_include_a_binned_secret_in_a_many_to_many(acme):
    live = secret_service.create(text="live-value", org=acme, name="live")
    binned = secret_service.create(text="binned-value", org=acme, name="binned")
    python_code = PythonCode.objects.create(code="def main(**kwargs): ...")
    python_code.secrets.set([live, binned])
    binned.delete()

    current = current_linked_ids(
        serializer=SimpleNamespace(instance=python_code), source="secrets"
    )

    assert current == {live.pk, binned.pk}
    assert not Secret.all_objects.get(pk=binned.pk).active
