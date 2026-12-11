import pytest
from ai_models.models import OrganizationModelPolicy
from django.db import IntegrityError, transaction

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


@pytest.mark.django_db
def test_for_org_returns_none_without_row(acme):
    assert OrganizationModelPolicy.for_org(acme.pk) is None
    assert not OrganizationModelPolicy.objects.filter(org=acme).exists()


@pytest.mark.django_db
def test_for_org_returns_only_its_own_organization_row(acme, beta):
    beta_policy = OrganizationModelPolicy.objects.create(org=beta)

    assert OrganizationModelPolicy.for_org(acme.pk) is None
    assert OrganizationModelPolicy.for_org(beta.pk) == beta_policy


@pytest.mark.django_db
def test_one_row_per_org(acme, beta):
    OrganizationModelPolicy.objects.create(org=acme)
    OrganizationModelPolicy.objects.create(org=beta)

    with pytest.raises(IntegrityError), transaction.atomic():
        OrganizationModelPolicy.objects.create(org=acme)


@pytest.mark.django_db
def test_row_without_organization_is_refused():
    with pytest.raises(IntegrityError), transaction.atomic():
        OrganizationModelPolicy.objects.create(org=None)


@pytest.mark.django_db
def test_row_is_deleted_with_its_organization(acme):
    OrganizationModelPolicy.objects.create(org=acme)

    acme.delete()

    assert not OrganizationModelPolicy.objects.exists()
