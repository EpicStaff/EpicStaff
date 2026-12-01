from django.db import migrations
from django.db.models import F

_SECRETS = "secrets"
_CREATE = 1  # Permission.CREATE
_UPDATE = 4  # Permission.UPDATE
_USE = 64  # Permission.USE
_CREATE_AND_USE = _CREATE | _USE


def grant_update_to_custom_roles(apps, schema_editor):
    """Grant secrets:UPDATE to every custom role that holds both secrets:CREATE and USE.

    Before a secret's value could be changed in place, replacing it meant creating a
    new secret and binding it in place of the old one, which took CREATE and USE; such
    a role keeps being able to replace a value. A role with CREATE but no USE could
    never touch a running integration, and UPDATE would let it, so it is left for an
    admin to grant explicitly. Built-in roles are left to `seed_builtin_roles`, which
    reconciles them from builtin_roles.json.
    """
    RolePermission = apps.get_model("rbac", "RolePermission")
    (
        RolePermission.objects.filter(resource_type=_SECRETS, role__is_built_in=False)
        .annotate(granted_bits=F("permissions").bitand(_CREATE_AND_USE))
        .filter(granted_bits=_CREATE_AND_USE)
        .update(permissions=F("permissions").bitor(_UPDATE))
    )


def revoke_update_from_custom_roles(apps, schema_editor):
    """Clear secrets:UPDATE from every custom role: before this migration it gated nothing.

    Lossy: it also strips UPDATE from custom roles granted it after the forward migration.
    """
    RolePermission = apps.get_model("rbac", "RolePermission")
    RolePermission.objects.filter(resource_type=_SECRETS, role__is_built_in=False).update(
        permissions=F("permissions").bitand(~_UPDATE)
    )


class Migration(migrations.Migration):
    dependencies = [
        ("rbac", "0015_alter_rolepermission_resource_type"),
    ]

    operations = [
        migrations.RunPython(grant_update_to_custom_roles, revoke_update_from_custom_roles),
    ]
