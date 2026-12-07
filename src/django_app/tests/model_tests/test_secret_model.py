import pytest

from tables.models import Secret


@pytest.mark.django_db
def test_name_uniqueness_is_case_sensitive(default_org):
    Secret.objects.create(name="OPENAI_KEY", value="ciphertext-a", org=default_org)
    # Secret names are environment-variable names, so a different case is a distinct secret.
    Secret.objects.create(name="openai_key", value="ciphertext-b", org=default_org)

    assert Secret.objects.filter(org=default_org).count() == 2
