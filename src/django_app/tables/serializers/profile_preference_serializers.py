"""The preference sections built on tables' models and rules: code, lists.

They are registered with rbac's preference section registry from `TablesConfig.ready()`,
so rbac serves them without importing tables. The registry, the section base class and
the other sections are in `rbac.profile.preferences.sections`.
"""

from collections.abc import Callable

from django.contrib.auth.base_user import AbstractBaseUser
from django.core.validators import StepValueValidator
from django.db.models import Q, QuerySet
from rbac.models.enums import Permission, ResourceType
from rbac.profile.preferences.sections import OrgKeyedIdField, PreferenceSectionSerializer
from rest_framework import serializers
from tables.constants.code_preference_constants import (
    MAX_EDITOR_FONT_SIZE,
    MIN_EDITOR_FONT_SIZE,
)
from tables.constants.lists_preference_constants import (
    MAX_TABLE_PAGE_SIZE,
    MIN_TABLE_PAGE_SIZE,
    TABLE_PAGE_SIZE_STEP,
)
from tables.models.audit_filter_preset_models import (
    AUDIT_PRESET_DOMAIN_RESOURCE_TYPES,
    AuditFilterPreset,
    AuditPresetDomain,
)
from tables.models.flow_filter_preset_models import FlowFilterPreset
from tables.models.tool_filter_preset_models import ToolFilterPreset

# The model's code field is unbounded; this caps what every profile response carries.
_PYTHON_TEMPLATE_MAX_LENGTH = 20_000


class CodePreferencesSerializer(PreferenceSectionSerializer):
    """How code editors look and the code a new Python node starts with.

    Null uses the app default. The template is not checked to be valid Python.
    """

    python_template = serializers.CharField(
        allow_null=True,
        default=None,
        max_length=_PYTHON_TEMPLATE_MAX_LENGTH,
        # Code keeps its indentation and final newline exactly as written.
        trim_whitespace=False,
        help_text="Code a new Python node opens with. Null uses the app default.",
    )
    editor_font_size = serializers.IntegerField(
        allow_null=True,
        default=None,
        min_value=MIN_EDITOR_FONT_SIZE,
        max_value=MAX_EDITOR_FONT_SIZE,
        help_text="Font size of code editors, in pixels. Null uses the app default.",
    )
    editor_word_wrap = serializers.BooleanField(default=True)

    def validate_python_template(self, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise serializers.ValidationError("This field may not be blank.")
        return value


def _own_presets(presets: QuerySet, user: AbstractBaseUser) -> QuerySet:
    return presets.filter(created_by=user)


def _own_or_shared_audit_presets_of(
    domain: AuditPresetDomain,
) -> Callable[[QuerySet, AbstractBaseUser], QuerySet]:
    """Narrow audit presets to those of `domain` the user wrote or that are shared.

    The read right of the domain's tab is checked separately, by the field's
    `required_permission`.
    """

    def own_or_shared(presets: QuerySet, user: AbstractBaseUser) -> QuerySet:
        return presets.filter(Q(created_by=user) | Q(is_shared=True), domain=domain)

    return own_or_shared


class ListsPreferencesSerializer(PreferenceSectionSerializer):
    """How many rows the user's paged lists show and which filter preset each opens with.

    A preset preference is the filter preset a list opens with. Only a preset the user
    can open there may be chosen: the user needs the read right the preset list itself
    requires in the active organization (flows, tools, or the audit tab's own resource
    type), and the preset must be their own flow or tool preset, or their own or a
    shared audit preset of the matching tab. Any other id is refused as not existing.
    """

    page_size = serializers.IntegerField(
        allow_null=True,
        default=None,
        min_value=MIN_TABLE_PAGE_SIZE,
        max_value=MAX_TABLE_PAGE_SIZE,
        validators=[StepValueValidator(TABLE_PAGE_SIZE_STEP)],
        help_text=(
            f"Rows per page of a paged table, a multiple of {TABLE_PAGE_SIZE_STEP}. "
            "Null uses the app default."
        ),
    )
    flow_preset_id = OrgKeyedIdField(
        FlowFilterPreset,
        required_permission=(ResourceType.FLOWS, Permission.READ),
        visible_to_user=_own_presets,
        help_text="The user's own flow filter preset the flow list opens with, per organization.",
    )
    tool_preset_id = OrgKeyedIdField(
        ToolFilterPreset,
        required_permission=(ResourceType.TOOLS, Permission.READ),
        visible_to_user=_own_presets,
        help_text="The user's own tool filter preset the tool list opens with, per organization.",
    )
    audit_sessions_preset_id = OrgKeyedIdField(
        AuditFilterPreset,
        required_permission=(
            AUDIT_PRESET_DOMAIN_RESOURCE_TYPES[AuditPresetDomain.SESSIONS],
            Permission.READ,
        ),
        visible_to_user=_own_or_shared_audit_presets_of(AuditPresetDomain.SESSIONS),
        help_text=(
            "The sessions audit preset (the user's own or a shared one) the sessions audit "
            "opens with, per organization."
        ),
    )
    audit_user_actions_preset_id = OrgKeyedIdField(
        AuditFilterPreset,
        required_permission=(
            AUDIT_PRESET_DOMAIN_RESOURCE_TYPES[AuditPresetDomain.USER_ACTIONS],
            Permission.READ,
        ),
        visible_to_user=_own_or_shared_audit_presets_of(AuditPresetDomain.USER_ACTIONS),
        help_text=(
            "The user actions audit preset (the user's own or a shared one) the user "
            "actions audit opens with, per organization."
        ),
    )
