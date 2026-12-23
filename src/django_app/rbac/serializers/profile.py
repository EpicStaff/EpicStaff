from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from tables.models.user import (
    SHORTCUTS_MAX_PARAM_INTEGER,
    SHORTCUTS_MAX_PARAMS,
    SHORTCUTS_MAX_TEXT_LENGTH,
)

from rbac.profile.preferences.sections import preference_sections
from rbac.profile.preferences.service import UserPreferencesService
from rbac.serializers.users import (
    MembershipNestedSerializer,
    UserResponseSerializer,
)


@extend_schema_field(
    {
        "oneOf": [
            {"type": "integer", "minimum": 0, "maximum": SHORTCUTS_MAX_PARAM_INTEGER},
            {"type": "string", "minLength": 1, "maxLength": SHORTCUTS_MAX_TEXT_LENGTH},
        ]
    }
)
class ShortcutParamValueField(serializers.JSONField):
    pass


class ShortcutCustomEntrySerializer(serializers.Serializer):
    action = serializers.CharField()
    keys = serializers.CharField(allow_null=True)
    params = serializers.DictField(
        child=ShortcutParamValueField(),
        required=False,
        help_text=(
            f"Optional arguments of the action, 1 to {SHORTCUTS_MAX_PARAMS} entries: "
            f"names are printable ASCII of 1 to {SHORTCUTS_MAX_TEXT_LENGTH} characters, values "
            "are such strings or non-negative integers. Omit it when the action takes none. "
            'Example: {"flowId": 12} for "node.subgraph".'
        ),
    )


class CustomShortcutsSerializer(serializers.Serializer):
    custom = ShortcutCustomEntrySerializer(many=True)
    overrides = serializers.DictField(
        child=serializers.CharField(allow_null=True),
        help_text=(
            "The user's own keys for built-in actions, by action id. "
            "null means the action deliberately has no key."
        ),
    )


class ProfilePreferencesSerializer(serializers.Serializer):
    """Schema only: one object per registered section, so a new section documents itself.

    The fields are built when the schema is generated, not at import, because other
    apps register their sections from `AppConfig.ready()`.
    """

    def get_fields(self):
        return {
            section: serializer_class()
            for section, serializer_class in preference_sections().items()
        }


class ProfileResponseSerializer(UserResponseSerializer):
    """GET / PATCH / POST-avatar / POST-tour-complete response for /api/profile/.

    Strict superset of UserResponseSerializer: same fields, plus
    `active_organization_id`, `active_permissions`, `completed_tours`,
    `custom_shortcuts` and `preferences` (the user's own preferences, so they
    stay off the admin user directory's UserResponseSerializer). The
    `memberships` list is computed in UserProfileService.get_profile — a
    normal user's real active memberships, or (for a superadmin) every active
    organization with the built-in Superadmin role — so the response shape is
    unchanged. `completed_tours` is attached there too and read by a method
    field: a user that did not come from get_profile raises AttributeError
    instead of silently rendering without the key.
    """

    avatar_url = serializers.SerializerMethodField()
    memberships = MembershipNestedSerializer(
        source="_profile_memberships", many=True, read_only=True
    )
    active_organization_id = serializers.IntegerField(
        source="_active_organization_id", allow_null=True, default=None, read_only=True
    )
    active_permissions = serializers.JSONField(
        source="_active_permissions", allow_null=True, default=None, read_only=True
    )
    completed_tours = serializers.SerializerMethodField(
        help_text="Keys of the guided tours the user finished or skipped, sorted."
    )
    custom_shortcuts = serializers.SerializerMethodField()
    preferences = serializers.SerializerMethodField(
        help_text=(
            "Every preference section, the stored values over the defaults. "
            "Change a section with PATCH /api/profile/preferences/<section>/."
        )
    )

    class Meta(UserResponseSerializer.Meta):
        fields = [
            *UserResponseSerializer.Meta.fields,
            "avatar_url",
            "active_organization_id",
            "active_permissions",
            "completed_tours",
            "custom_shortcuts",
            "preferences",
        ]
        read_only_fields = fields

    @extend_schema_field(serializers.ListField(child=serializers.CharField()))
    def get_completed_tours(self, user) -> list[str]:
        return user._completed_tours

    @extend_schema_field(CustomShortcutsSerializer)
    def get_custom_shortcuts(self, user):
        return user.custom_shortcuts

    @extend_schema_field(ProfilePreferencesSerializer)
    def get_preferences(self, user) -> dict[str, dict]:
        return UserPreferencesService().effective(user)


# ---- request serializers (schema-only; validation in UserValidationService) ----


class ProfilePatchRequestSerializer(serializers.Serializer):
    """`PATCH /api/profile/` — schema for drf-spectacular only."""

    display_name = serializers.CharField(required=False, allow_null=True)
    custom_shortcuts = CustomShortcutsSerializer(
        required=False,
        help_text="Replaces the whole value: the custom shortcuts and the key overrides.",
    )


class PasswordChangeRequestRequestSerializer(serializers.Serializer):
    """`POST /api/profile/password-change/request/` — schema only."""

    current_password = serializers.CharField(write_only=True)


class PasswordChangeRequestResponseSerializer(serializers.Serializer):
    """`POST /api/profile/password-change/request/` — response schema."""

    ticket = serializers.CharField()
    expires_in = serializers.IntegerField()


class PasswordChangeConfirmRequestSerializer(serializers.Serializer):
    """`POST /api/profile/password-change/confirm/` — schema only."""

    ticket = serializers.CharField()
    new_password = serializers.CharField(write_only=True)


class PasswordChangeConfirmResponseSerializer(serializers.Serializer):
    """`POST /api/profile/password-change/confirm/` — response schema."""

    access = serializers.CharField()
