"""The temporary storage account table's rules."""

import pytest
from django.db import IntegrityError, transaction

from storage_credentials.models import TemporaryStorageAccount
from tables.models import Graph, Session


@pytest.mark.django_db
def test_a_session_may_hold_several_temporary_accounts(default_org):
    graph = Graph.objects.create(name="many-accounts", org=default_org)
    session = Session.objects.create(graph=graph, status=Session.SessionStatus.PENDING)

    TemporaryStorageAccount.objects.create(session=session, access_key="first", shared_actions=["read"])
    TemporaryStorageAccount.objects.create(session=session, access_key="second", shared_actions=[])

    assert TemporaryStorageAccount.objects.filter(session=session).count() == 2


@pytest.mark.django_db
def test_an_account_still_has_exactly_one_owner(default_org):
    with pytest.raises(IntegrityError), transaction.atomic():
        TemporaryStorageAccount.objects.create(access_key="ownerless")

