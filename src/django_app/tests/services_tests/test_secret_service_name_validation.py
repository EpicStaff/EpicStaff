import pytest
from django.core.exceptions import ValidationError

from rbac.models import Organization
from tables.models import Secret
from tables.services.secrets import secret_service


@pytest.fixture
def org(db):
    return Organization.objects.create(name="Org SecretNameValidation")


@pytest.mark.django_db
def test_create_rejects_name_that_runs_as_code_inside_an_fstring_without_saving(org):
    """The service validates too: quickstart, triggers and plugins create secrets without the API."""
    with pytest.raises(ValidationError):
        secret_service.create(text="sk-live-abc123", org_id=org.id, name="KEY{exec(input())}")

    assert not Secret.all_objects.filter(org=org).exists()
