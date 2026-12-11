"""SecretUseService fails closed for callers it cannot place in an org that grants secrets:USE.

The diff rules (references, header markers, destinations) are pinned through the API in
tests/api_tests/test_secret_use_*.py, test_config_extra_headers_secret_use.py and
test_binned_secret_links.py.
"""

import pytest
from rbac.access.effective import EffectivePermissions
from rbac.access.resolver import PermissionResolver
from rbac.models.enums import Permission, ResourceType
from tables.models import Secret
from tables.services.secrets import SecretActor, SecretUseDeniedError, SecretUseService


class _GrantsUseResolver:
    """Resolves every actor to a role holding secrets:USE."""

    def resolve(self, user, org_id):
        return EffectivePermissions(
            is_superadmin=False,
            role=None,
            by_resource={ResourceType.SECRETS.value: int(Permission.READ | Permission.USE)},
        )


def test_no_actor_denied_when_change_needs_use():
    service = SecretUseService(resolver=_GrantsUseResolver())

    with pytest.raises(SecretUseDeniedError) as denied:
        service.check_references(
            None, field_path=("api_key_secret_id",), current=None, incoming=Secret(pk=7)
        )

    assert denied.value.field_path == ("api_key_secret_id",)


@pytest.mark.django_db
def test_non_member_actor_cannot_use(django_user_model, default_org):
    user = django_user_model.objects.create_user(
        email="secret_use_outsider@example.com", password="StrongPass123!"
    )
    service = SecretUseService(resolver=PermissionResolver())
    actor = SecretActor(user=user, org_id=default_org.id)

    assert service.may_use(actor) is False
    with pytest.raises(SecretUseDeniedError):
        service.check_references(
            actor, field_path=("api_key_secret_id",), current=None, incoming=Secret(pk=7)
        )
