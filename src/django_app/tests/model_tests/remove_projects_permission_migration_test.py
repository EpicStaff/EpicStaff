"""The data migration that deletes the retired `projects` permission from every role."""

from importlib import import_module

import pytest
from django.apps import apps

from rbac.models import Role, RolePermission
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

migration = import_module("rbac.migrations.0021_remove_projects_permission")

# create | read | update | delete, as the roles stored it before the resource type was retired.
PROJECTS_ROW = {"projects": 15}


def _create_role(name, org, is_built_in, permissions):
    role = Role.objects.create(name=name, org=org, is_built_in=is_built_in)
    RolePermission.objects.bulk_create(
        RolePermission(role=role, resource_type=resource_type, permissions=mask)
        for resource_type, mask in permissions.items()
    )
    return role


def _permissions(role):
    return dict(RolePermission.objects.filter(role=role).values_list("resource_type", "permissions"))


@pytest.mark.django_db
def test_custom_roles_lose_only_the_projects_permission(acme):
    holder = _create_role("holder", acme, False, {**PROJECTS_ROW, "flows": 71, "files": 18})
    without_projects = _create_role("without-projects", acme, False, {"flows": 2})

    migration.delete_projects_permissions(apps, None)

    assert _permissions(holder) == {"flows": 71, "files": 18}
    assert _permissions(without_projects) == {"flows": 2}


@pytest.mark.django_db
def test_built_in_roles_lose_the_projects_permission_even_when_duplicated(role_member):
    RolePermission.objects.create(role=role_member, resource_type="projects", permissions=15)
    # seed_builtin_roles never touches a second built-in role of the same name.
    duplicate = _create_role(role_member.name, None, True, {**PROJECTS_ROW, "flows": 2})

    migration.delete_projects_permissions(apps, None)

    assert "projects" not in _permissions(role_member)
    assert _permissions(duplicate) == {"flows": 2}
