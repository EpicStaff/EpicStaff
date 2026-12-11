"""Database rule of the temporary storage account table: one owner per account."""

import pytest
from django.db import IntegrityError, transaction

from storage_credentials.models import TemporaryStorageAccount


@pytest.mark.django_db
def test_an_account_without_an_owner_is_rejected_by_the_database():
    with pytest.raises(IntegrityError), transaction.atomic():
        TemporaryStorageAccount.objects.create(access_key="ownerless")
