import copy
import json

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import CommandError

from rbac.access import builtin_roles
from rbac.access.builtin_roles import BUILTIN_ROLES_PATH, BuiltInRoleSeeder
from rbac.models import Role, RolePermission
from rbac.models.enums import BuiltInRole, Permission

SHIPPED = json.loads(BUILTIN_ROLES_PATH.read_text(encoding="utf-8"))


@pytest.fixture
def roles_file(tmp_path_factory):
    """Write an edited copy of the shipped definition (or raw text) and return its path.

    `tmp_path_factory`, not `tmp_path`: conftest overrides `tmp_path` with a shared dir.
    """

    def write(edit=None, raw=None):
        definition = copy.deepcopy(SHIPPED)
        if edit is not None:
            edit(definition)
        path = tmp_path_factory.mktemp("builtin_roles") / "builtin_roles.json"
        path.write_text(json.dumps(definition) if raw is None else raw, encoding="utf-8")
        return path

    return write


@pytest.fixture
def seeded(db):
    BuiltInRoleSeeder().seed()


def _mask(role_name, resource_type):
    row = RolePermission.objects.filter(
        role__name=role_name,
        role__is_built_in=True,
        role__org__isnull=True,
        resource_type=resource_type,
    ).first()
    return None if row is None else row.permissions


def _snapshot():
    roles = Role.objects.filter(is_built_in=True, org__isnull=True)
    return (
        sorted(roles.values_list("name", "description")),
        sorted(
            RolePermission.objects.filter(role__in=roles).values_list(
                "role__name", "resource_type", "permissions"
            )
        ),
    )


def _grant(role_name, resource_type, actions):
    def edit(definition):
        definition[role_name]["permissions"][resource_type] = actions

    return edit


@pytest.mark.django_db
def test_shipped_file_is_valid():
    BuiltInRoleSeeder().seed()

    assert _mask(BuiltInRole.VIEWER, "flows") == Permission.READ


@pytest.mark.django_db
def test_second_run_changes_nothing(seeded):
    before = _snapshot()

    assert BuiltInRoleSeeder().seed().changes == []
    assert _snapshot() == before


@pytest.mark.django_db
def test_removing_an_action_revokes_it(seeded, roles_file):
    path = roles_file(_grant(BuiltInRole.MEMBER, "flows", ["create", "read"]))

    BuiltInRoleSeeder(path).seed()

    assert _mask(BuiltInRole.MEMBER, "flows") == Permission.CREATE | Permission.READ


@pytest.mark.django_db
def test_removing_a_resource_deletes_its_row(seeded, roles_file):
    def edit(definition):
        del definition[BuiltInRole.MEMBER]["permissions"]["webhooks"]

    BuiltInRoleSeeder(roles_file(edit)).seed()

    assert _mask(BuiltInRole.MEMBER, "webhooks") is None


@pytest.mark.django_db
def test_granting_creates_a_row_and_widens_a_mask(seeded, roles_file):
    def edit(definition):
        definition[BuiltInRole.VIEWER]["permissions"]["secrets"] = ["read"]
        definition[BuiltInRole.VIEWER]["permissions"]["flows"] = ["read", "export"]

    BuiltInRoleSeeder(roles_file(edit)).seed()

    assert _mask(BuiltInRole.VIEWER, "secrets") == Permission.READ
    assert _mask(BuiltInRole.VIEWER, "flows") == Permission.READ | Permission.EXPORT


@pytest.mark.django_db
@pytest.mark.parametrize(
    "stored",
    [
        pytest.param(int(Permission.READ | Permission.LIST), id="ungrantable-list-bit"),
        # Legacy READ|USE, still written by an early tables migration on a fresh
        # install. USE on flows now lets a role run flows, so the seeder resetting it
        # is the only thing keeping Viewer read-only.
        pytest.param(
            int(Permission.READ | Permission.USE),
            id="legacy-viewer-use-would-let-viewer-run-flows",
        ),
    ],
)
def test_viewer_flows_bits_beyond_the_file_are_revoked(seeded, stored):
    RolePermission.objects.filter(
        role__name=BuiltInRole.VIEWER, role__is_built_in=True, resource_type="flows"
    ).update(permissions=stored)

    BuiltInRoleSeeder().seed()

    assert _mask(BuiltInRole.VIEWER, "flows") == Permission.READ


@pytest.mark.django_db
def test_a_missing_role_is_created_with_its_permissions(seeded):
    Role.objects.filter(name=BuiltInRole.VIEWER, is_built_in=True, org__isnull=True).delete()

    BuiltInRoleSeeder().seed()

    role = Role.objects.get(name=BuiltInRole.VIEWER, is_built_in=True, org__isnull=True)
    assert role.description == SHIPPED[BuiltInRole.VIEWER]["description"]
    assert _mask(BuiltInRole.VIEWER, "flows") == Permission.READ


@pytest.mark.django_db
def test_a_built_in_role_missing_from_the_file_is_kept(seeded):
    legacy = Role.objects.create(name="Legacy", is_built_in=True, org=None)

    BuiltInRoleSeeder().seed()

    assert Role.objects.filter(pk=legacy.pk).exists()


INVALID = {
    "unknown resource": _grant(BuiltInRole.MEMBER, "widgets", ["read"]),
    "action not applicable": _grant(BuiltInRole.VIEWER, "agents", ["read", "use"]),
    "platform action": _grant(BuiltInRole.ORG_ADMIN, "organizations", ["read", "create"]),
    "superadmin grant": _grant(BuiltInRole.SUPERADMIN, "flows", ["read"]),
    "missing role": lambda definition: definition.pop(BuiltInRole.VIEWER),
    "duplicate role key": None,
}


@pytest.mark.django_db
@pytest.mark.parametrize("edit", list(INVALID.values()), ids=list(INVALID))
def test_an_invalid_file_is_rejected_without_writing(seeded, roles_file, edit):
    if edit is None:
        # A repeated key would otherwise let the last definition of a role win silently.
        path = roles_file(
            raw=json.dumps(SHIPPED)[:-1] + ', "Viewer": {"description": "x", "permissions": {}}}'
        )
    else:
        path = roles_file(edit)
    # A pending change the valid parts of the file would apply: proves nothing is half-written.
    Role.objects.filter(name=BuiltInRole.VIEWER, is_built_in=True).update(description="stale")
    before = _snapshot()

    with pytest.raises(ImproperlyConfigured):
        BuiltInRoleSeeder(path).seed()

    assert _snapshot() == before


@pytest.mark.django_db
def test_command_fails_on_an_invalid_file(seeded, roles_file, monkeypatch):
    # entrypoint.sh runs the command under set -e: a bad file must stop startup.
    monkeypatch.setattr(builtin_roles, "BUILTIN_ROLES_PATH", roles_file(raw="[]"))

    with pytest.raises(CommandError):
        call_command("seed_builtin_roles")
