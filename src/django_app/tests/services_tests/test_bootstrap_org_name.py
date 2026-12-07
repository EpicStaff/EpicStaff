import pytest
from django.test import override_settings

from rbac.models import Organization
from rbac.identity.first_setup import FirstSetupService


@pytest.fixture(autouse=True)
def _no_org_storage_provisioning(mocker):
    """Creating an organization provisions its storage in MinIO/RustFS, a network call."""
    mocker.patch("rbac.governance.organizations.org_storage_provisioning_service.provision_for_organization")


@pytest.mark.django_db
def test_org_name_names_a_newly_created_default_organization_with_its_config_row():
    """OrganizationResponseSerializer reads org.config; on a fresh install the
    migration backfill has no orgs to cover, so bootstrap must create the row."""
    result = FirstSetupService().setup(
        email="admin@example.com", password="StrongPass123!", org_name="Acme Inc"
    )

    assert result.default_org_created is True
    assert Organization.objects.get(is_default=True).name == "Acme Inc"
    assert result.organization.config.audit_retention_days == 0


@pytest.mark.django_db
def test_org_name_is_ignored_when_a_default_org_already_exists():
    """The is_default flag is the rename-proof anchor other code depends on;
    a bootstrap command must never rename an existing organization."""
    existing = Organization.objects.create(name="Renamed By Operator", is_default=True)

    result = FirstSetupService().setup(
        email="admin@example.com", password="StrongPass123!", org_name="Acme Inc"
    )

    existing.refresh_from_db()
    assert existing.name == "Renamed By Operator"
    assert result.organization.pk == existing.pk
    assert result.default_org_created is False


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("configured_name", "expected_name"),
    [
        ("Configured Co", "Configured Co"),
        # docker-compose forwards DEFAULT_ORGANIZATION_NAME unconditionally, so an
        # operator with no value in .env used to get an organization named "".
        ("", "Organization"),
    ],
)
def test_omitted_org_name_falls_back_to_the_configured_name(configured_name, expected_name):
    with override_settings(DEFAULT_ORGANIZATION_NAME=configured_name):
        result = FirstSetupService().setup(email="admin@example.com", password="StrongPass123!")

    assert result.organization.name == expected_name
