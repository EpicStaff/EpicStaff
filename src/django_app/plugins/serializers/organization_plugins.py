"""A plugin in the active organization: its status there, what the caller may do, and what
adding it gives the organization."""

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from plugins.access.organization_plugin_state import (
    AddBlockedCode,
    OrganizationAction,
    OrganizationPluginState,
    OrganizationStatus,
    PendingReason,
    RequestBlockedCode,
)
from plugins.models import GrantState, PluginPackage, SuspensionCause
from plugins.packages.review import access_warnings, action_label, resource_label
from plugins.serializers.common import (
    StoreAccessSerializer,
    StoreOutboundHostSerializer,
    StoreWarningSerializer,
)


class RoleDefaultsSerializer(serializers.Serializer):
    org_admin = serializers.BooleanField()
    member = serializers.BooleanField()
    viewer = serializers.BooleanField()


class InstalledUserPermissionSerializer(serializers.Serializer):
    action = serializers.CharField()
    label = serializers.CharField(help_text="The permission's name in the permission matrix.")
    description = serializers.CharField()
    defaults = RoleDefaultsSerializer(
        help_text="Whether each built-in role gets the permission; no organization can change "
        "these. Custom roles get nothing until set in Roles."
    )


class InstalledReleaseSerializer(serializers.Serializer):
    """What the installed version lets the plugin and its users do in the organization, from
    the approved package's manifest."""

    version = serializers.CharField()
    user_permissions = serializers.SerializerMethodField()
    access = serializers.SerializerMethodField()
    outbound_hosts = serializers.SerializerMethodField()
    uses_database = serializers.SerializerMethodField()
    warnings = serializers.SerializerMethodField()

    @extend_schema_field(InstalledUserPermissionSerializer(many=True))
    def get_user_permissions(self, package: PluginPackage) -> list[dict]:
        return [
            {
                "action": permission.action,
                "label": action_label(permission.action),
                "description": permission.description,
                "defaults": {
                    "org_admin": permission.defaults.org_admin,
                    "member": permission.defaults.member,
                    "viewer": permission.defaults.viewer,
                },
            }
            for permission in package.parsed_manifest.user_permissions
        ]

    @extend_schema_field(StoreAccessSerializer(many=True))
    def get_access(self, package: PluginPackage) -> list[dict]:
        return [
            {
                "resource_type": declaration.resource_type,
                "resource_label": resource_label(declaration.resource_type),
                "actions": [
                    {"code": action, "label": action_label(action)}
                    for action in declaration.actions
                ],
                "reason": declaration.reason,
            }
            for declaration in package.parsed_manifest.access
        ]

    @extend_schema_field(StoreOutboundHostSerializer(many=True))
    def get_outbound_hosts(self, package: PluginPackage) -> list[dict]:
        return [
            {"host": outbound.host, "reason": outbound.reason}
            for outbound in package.parsed_manifest.outbound_hosts
        ]

    def get_uses_database(self, package: PluginPackage) -> bool:
        return package.parsed_manifest.database is not None

    @extend_schema_field(StoreWarningSerializer(many=True))
    def get_warnings(self, package: PluginPackage) -> list[dict]:
        manifest = package.parsed_manifest
        return access_warnings(manifest.access, manifest.outbound_hosts)


class AddBlockedSerializer(serializers.Serializer):
    code = serializers.ChoiceField(choices=[code.value for code in AddBlockedCode])
    resource_types = serializers.ListField(
        child=serializers.CharField(),
        help_text="The resource types on which the plugin declares access the caller's role lacks.",
    )


class OrganizationGrantSerializer(serializers.Serializer):
    state = serializers.ChoiceField(choices=GrantState.choices)
    suspension_cause = serializers.ChoiceField(
        choices=SuspensionCause.choices,
        allow_null=True,
        help_text="`organization`: removed from the organization; `grant`: suspended by a "
        "Superadmin; `uninstall`: the plugin was uninstalled.",
    )
    suspended_at = serializers.DateTimeField(allow_null=True)
    purge_after = serializers.DateTimeField(
        allow_null=True, help_text="When the organization's data of the plugin is deleted."
    )


class OrganizationRevocationSerializer(serializers.Serializer):
    reason = serializers.CharField()
    replacement_version = serializers.CharField(allow_null=True)


class OrganizationRequestSerializer(serializers.Serializer):
    requested_at = serializers.DateTimeField()
    next_request_at = serializers.DateTimeField(
        help_text="When the caller may ask for the plugin again."
    )
    notified = serializers.BooleanField(
        help_text="false: the organization's admins had already been told about the plugin "
        "within the last day, so no email went out for this request."
    )


class RequestBlockedSerializer(serializers.Serializer):
    code = serializers.ChoiceField(choices=[code.value for code in RequestBlockedCode])


class OrganizationPluginSerializer(serializers.Serializer):
    """A plugin in the active organization. Every field is about that organization and the
    caller alone."""

    plugin_identifier = serializers.CharField()
    status = serializers.ChoiceField(choices=[status.value for status in OrganizationStatus])
    actions = serializers.ListField(
        child=serializers.ChoiceField(choices=[action.value for action in OrganizationAction]),
        help_text="What the caller may do now; the endpoints accept exactly these.",
    )
    add_blocked = AddBlockedSerializer(
        allow_null=True,
        help_text="Set when the caller may add plugins but this one declares access their role "
        "lacks; `add` (or `resume`) is then left out of `actions`.",
    )
    grant = OrganizationGrantSerializer(allow_null=True)
    pending_version = serializers.CharField(
        allow_null=True,
        help_text="The version the plugin is moving to: its open upgrade's, the one an "
        "upgrading grant is being brought to, else the one its source offers.",
    )
    pending_reason = serializers.ChoiceField(
        choices=[reason.value for reason in PendingReason],
        allow_null=True,
        help_text="Why `pending_version` is pending: `upgrading` (a plugin-wide upgrade, or this "
        "organization's step of one, is running), `upgrade_failed` (it failed and waits for a "
        "Superadmin), `installs_automatically` (the source offers it and its next sync installs "
        "it), `awaiting_superadmin` (the source offers it and a Superadmin has not taken it); "
        "null with no pending version.",
    )
    revocation = OrganizationRevocationSerializer(
        allow_null=True,
        help_text="The plugin's source revoked the version it runs.",
    )
    installed_release = InstalledReleaseSerializer(
        source="installed_release_package",
        allow_null=True,
        help_text="What the installed version gives the organization; null without one.",
    )
    request = OrganizationRequestSerializer(
        allow_null=True, help_text="The caller's own last request for the plugin."
    )
    request_blocked = serializers.SerializerMethodField(
        help_text="Why the caller cannot request the plugin, when they could otherwise."
    )

    @extend_schema_field(RequestBlockedSerializer(allow_null=True))
    def get_request_blocked(self, state: OrganizationPluginState) -> dict | None:
        if state.request_blocked is None:
            return None
        return {"code": state.request_blocked.value}
