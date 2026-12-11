import pytest
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from rbac.models import ApiKey, OrganizationUser
from rbac.models.enums import Permission, ResourceType
from rbac.governance.api_keys import ApiKeyManagementService
from rbac.validation.api_key import ApiKeyValidationService
from rbac.exceptions import ApiKeyNotFoundError

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


@pytest.fixture
def service():
    return ApiKeyManagementService()


@pytest.fixture
def make_key(issue_api_key):
    def _make(owner, org, name="k", **overrides):
        _, key = issue_api_key(user=owner, org=org, name=name, **overrides)
        return key

    return _make


@pytest.fixture
def acme_member(db, django_user_model, acme, role_member):
    user = django_user_model.objects.create_user(
        email="acme-member@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=role_member)
    return user


@pytest.fixture
def member_of_both(db, django_user_model, acme, beta, role_member):
    user = django_user_model.objects.create_user(
        email="in-both@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=role_member)
    OrganizationUser.objects.create(user=user, org=beta, role=role_member)
    return user


@pytest.mark.django_db
def test_admin_of_two_orgs_lists_each_key_once_and_can_narrow_to_one_org(
    service, django_user_model, role_org_admin, acme, beta, member_of_both, make_key
):
    admin_both = django_user_model.objects.create_user(
        email="admin-both@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=admin_both, org=acme, role=role_org_admin)
    OrganizationUser.objects.create(user=admin_both, org=beta, role=role_org_admin)
    make_key(member_of_both, acme, name="acme-key")
    make_key(member_of_both, beta, name="beta-key")

    rows = list(service.list_keys(actor=admin_both, org_ids=None))
    narrowed = [k.name for k in service.list_keys(actor=admin_both, org_ids=[beta.id])]

    assert sorted((k.name, k.org_id) for k in rows) == [
        ("acme-key", acme.id),
        ("beta-key", beta.id),
    ]
    assert narrowed == ["beta-key"]


@pytest.mark.django_db
def test_superadmin_caller_sees_superadmin_owned_keys(
    service, superadmin, django_user_model, acme, make_key
):
    other = django_user_model.objects.create_user(
        email="other-sa@example.com", password="StrongPass123!", is_superadmin=True
    )
    make_key(other, acme, name="peer-platform")

    names = [k.name for k in service.list_keys(actor=superadmin, org_ids=None)]

    assert "peer-platform" in names


@pytest.mark.django_db
@pytest.mark.parametrize("caller", ["admin_acme", "superadmin"])
def test_list_excludes_system_keys(request, service, acme_member, acme, make_key, caller):
    ApiKey.objects.create(
        name="system", key_type=ApiKey.KeyType.SYSTEM, prefix="es-sys", key_hash="sys"
    )
    make_key(acme_member, acme, name="user-key")

    names = [
        k.name
        for k in service.list_keys(actor=request.getfixturevalue(caller), org_ids=None)
    ]

    assert "system" not in names
    assert "user-key" in names


@pytest.mark.django_db
def test_revoke_sets_revoked_at_and_is_idempotent(
    service, admin_acme, acme_member, acme, make_key
):
    key = make_key(acme_member, acme, name="target")

    first = service.revoke_key(actor=admin_acme, key_id=key.pk)
    stamp = first.revoked_at
    second = service.revoke_key(actor=admin_acme, key_id=key.pk)

    assert stamp is not None
    assert second.revoked_at == stamp


@pytest.mark.django_db
def test_reader_without_delete_in_key_org_gets_403(
    service, custom_role_user, acme, acme_member, make_key
):
    key = make_key(acme_member, acme, name="guarded")
    reader = custom_role_user(
        acme, "api-key-reader@example.com", {ResourceType.API_KEYS: Permission.READ}
    )

    with pytest.raises(PermissionDenied):
        service.revoke_key(actor=reader, key_id=key.pk)


@pytest.mark.django_db
def test_system_key_id_is_not_found(service, admin_acme):
    system = ApiKey.objects.create(
        name="system", key_type=ApiKey.KeyType.SYSTEM, prefix="es-sys", key_hash="sys2"
    )

    with pytest.raises(ApiKeyNotFoundError):
        service.revoke_key(actor=admin_acme, key_id=system.pk)


@pytest.mark.django_db
def test_status_filter_selects_revoked(service, admin_acme, acme_member, acme, make_key):
    make_key(acme_member, acme, name="live")
    make_key(acme_member, acme, name="dead", revoked_at=timezone.now())

    names = [
        k.name
        for k in service.list_keys(
            actor=admin_acme, org_ids=None, status_value="revoked"
        )
    ]

    assert names == ["dead"]


def test_validate_list_keys_query_passes_valid_filters():
    cleaned = ApiKeyValidationService().validate_list_keys_query(
        {"status": "active", "user": "7", "search": "laptop"}
    )

    assert cleaned == {
        "owner_id": 7,
        "status_value": "active",
        "search": "laptop",
    }
