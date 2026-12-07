"""The data migration that grants secrets:UPDATE to custom roles which could create and use secrets."""

from importlib import import_module

import pytest
from django.apps import apps

from rbac.models import Role, RolePermission
from rbac.models.enums import Permission, ResourceType
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

migration = import_module("rbac.migrations.0016_secrets_update_permission")

SECRETS = ResourceType.SECRETS.value


def _mask(role):
    return RolePermission.objects.get(role=role, resource_type=SECRETS).permissions


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("built_in", "before", "after"),
    [
        pytest.param(
            False,
            Permission.CREATE | Permission.READ | Permission.USE,
            Permission.CREATE | Permission.READ | Permission.USE | Permission.UPDATE,
            id="custom-creator-gains-update",
        ),
        pytest.param(False, Permission.READ | Permission.USE, Permission.READ | Permission.USE, id="custom-non-creator"),
        pytest.param(
            False, Permission.CREATE | Permission.READ, Permission.CREATE | Permission.READ, id="custom-creator-without-use"
        ),
        pytest.param(True, Permission.CREATE | Permission.READ, Permission.CREATE | Permission.READ, id="built-in"),
    ],
)
def test_grants_update_only_to_custom_roles_that_create_and_use_secrets(acme, built_in, before, after):
    role = Role.objects.create(name="secrets-role", org=acme, is_built_in=built_in)
    RolePermission.objects.create(role=role, resource_type=SECRETS, permissions=int(before))

    migration.grant_update_to_custom_roles(apps, None)

    assert _mask(role) == after
