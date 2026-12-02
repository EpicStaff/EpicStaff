"""The sections of a user's personal preferences: one serializer per section.

A section serializer is the single definition of its keys, their types, ranges and
defaults. `User.preferences` stores only the keys a user set; everything else reads as
the field's default.

The sections rbac can define on its own live here. A section built on another app's
models or rules lives in that app and is registered from its `AppConfig.ready()`, so
rbac does not import the app (`tables` registers ai, knowledge, voice, code and lists).

Adding a section:

1. Write a `PreferenceSectionSerializer` subclass whose every field has a `default`.
   A field that holds the id of an organization's object is an `OrgKeyedIdField`.
2. Add its name to `PREFERENCE_SECTION_ORDER`, at the place it takes in the profile
   response and the OpenAPI enum. The name is the one the URL and the response use.
3. Call `register_preference_section(name, serializer_class)`: at the end of this
   module for an rbac section, from the owning app's `AppConfig.ready()` otherwise.

`PATCH /api/profile/preferences/<name>/` and the `preferences` of `GET /api/profile/`
pick it up from there. Adding a key to a section needs no migration.
"""

from collections.abc import Callable, Mapping
from functools import cache
from zoneinfo import available_timezones

from agents.models import AgentDefinition
from django.contrib.auth.base_user import AbstractBaseUser
from django.core.exceptions import ImproperlyConfigured
from django.db import models
from django.db.models import QuerySet
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from rbac.access.resolver import PermissionResolver
from rbac.models.enums import Permission, ResourceType
from rbac.models.org_scoped import OrgScopedModel
from rbac.scoping.fields import org_visible_queryset

# The order of the sections in the profile response and the OpenAPI enum. Registration
# order does not matter: apps register in whatever order Django loads them.
PREFERENCE_SECTION_ORDER = (
    "general",
    "flow_editor",
    "ai",
    "agents",
    "knowledge",
    "voice",
    "code",
    "lists",
)

# Zone names the IANA database kept only as aliases, mapped to the current name.
_RENAMED_TIMEZONES = {"Europe/Kiev": "Europe/Kyiv"}

EDGE_STYLE_ORTHOGONAL = "orthogonal"
EDGE_STYLE_ADAPTIVE_CURVE = "adaptive-curve"
EDGE_STYLES = (EDGE_STYLE_ORTHOGONAL, EDGE_STYLE_ADAPTIVE_CURVE)

ON_OPEN_FIT = "fit"
ON_OPEN_RESTORE = "restore"
ON_OPEN_CHOICES = (ON_OPEN_FIT, ON_OPEN_RESTORE)


class ChatSendKey(models.TextChoices):
    """The key that sends a chat message; the other one inserts a line break."""

    ENTER = "enter", "Enter"
    CTRL_ENTER = "ctrl_enter", "Ctrl+Enter"


@cache
def _known_timezones() -> frozenset[str]:
    return frozenset(available_timezones())


class TimezoneField(serializers.CharField):
    """An IANA zone name, or null for "follow the browser"."""

    default_error_messages = {
        "unknown_timezone": 'Unknown timezone "{value}". Use an IANA name such as Europe/Kyiv.',
    }

    def __init__(self, **kwargs):
        kwargs.setdefault("allow_null", True)
        kwargs.setdefault("default", None)
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        value = _RENAMED_TIMEZONES.get(value, value)
        if value not in _known_timezones():
            self.fail("unknown_timezone", value=value)
        return value


@extend_schema_field(
    {
        "type": "object",
        "additionalProperties": {"type": "integer"},
        "description": "The chosen object's id in each organization, keyed by organization id.",
    }
)
class OrgKeyedIdField(serializers.Field):
    """The id of an organization's object, kept per organization: `{"<org_id>": <id>}`.

    Preferences follow the user across organizations, so a bare id would be read in an
    organization it does not belong to. A write changes only the active organization's
    entry: the client's entries for other organizations are ignored and the stored ones
    are kept. A missing or null entry for the active organization removes it.

    The id must be of an object the active organization can see (`org_visible_queryset`).
    `required_permission` is the right the requesting user needs in that organization to
    choose any object of the field, usually the read right of the list the object is
    opened from. `visible_to_user` narrows the organization's objects further for objects
    private to a person: it gets the organization's queryset and the requesting user and
    returns the objects that user may choose. A missing right or an object outside the
    narrowed queryset fails exactly like an id that does not exist, so the error never
    confirms that an object is there. Clearing an entry needs neither.

    Reads from the serializer context a resolver of the active organization
    (`resolve_organization_id`), the section as stored (`stored_section`) and, only when
    `required_permission` or `visible_to_user` is set, the requesting user (`user`). The
    resolver is called only here, so a request whose body has no organization-keyed field
    never checks the organization it names. It returns the organization id once the
    caller's membership is checked, or None when the request names no organization, and
    raises the membership error when the caller may not act in the organization it names.
    """

    default_error_messages = {
        "not_a_dict": 'Expected an object of ids keyed by organization id, got "{input_type}".',
        "incorrect_type": "Incorrect type. Expected an integer id, received {data_type}.",
        "does_not_exist": 'Invalid pk "{pk_value}" - object does not exist.',
        "organization_required": "Choosing this needs an active organization.",
    }

    def __init__(
        self,
        model: type[OrgScopedModel],
        *,
        required_permission: tuple[ResourceType, Permission] | None = None,
        visible_to_user: Callable[[QuerySet, AbstractBaseUser], QuerySet] | None = None,
        **kwargs,
    ):
        kwargs.setdefault("default", dict)
        self.model = model
        self.required_permission = required_permission
        self.visible_to_user = visible_to_user
        super().__init__(**kwargs)

    def to_representation(self, value):
        return dict(value)

    def to_internal_value(self, data):
        if not isinstance(data, Mapping):
            self.fail("not_a_dict", input_type=type(data).__name__)
        organization_id = self.context["resolve_organization_id"]()
        if organization_id is None:
            self.fail("organization_required")
        organization_key = str(organization_id)
        stored = self.context.get("stored_section", {}).get(self.field_name, {})
        value = {key: object_id for key, object_id in stored.items() if key != organization_key}
        object_id = data.get(organization_key)
        if object_id is None:
            return value
        if isinstance(object_id, bool) or not isinstance(object_id, int):
            self.fail("incorrect_type", data_type=type(object_id).__name__)
        if not self._user_has_required_permission(organization_id):
            self.fail("does_not_exist", pk_value=object_id)
        choosable = org_visible_queryset(self.model, organization_id)
        if self.visible_to_user is not None:
            choosable = self.visible_to_user(choosable, self.context["user"])
        if not choosable.filter(pk=object_id).exists():
            self.fail("does_not_exist", pk_value=object_id)
        return {**value, organization_key: object_id}

    def _user_has_required_permission(self, organization_id: int) -> bool:
        if self.required_permission is None:
            return True
        resource_type, permission = self.required_permission
        permissions = PermissionResolver().resolve(self.context["user"], organization_id)
        return permissions.can(resource_type, permission)


class PreferenceSectionSerializer(serializers.Serializer):
    """A section of preferences. Rejects keys it does not define instead of dropping them."""

    default_error_messages = {"unknown_key": "Unknown preference."}

    def to_internal_value(self, data):
        if isinstance(data, Mapping):
            unknown_keys = sorted(str(key) for key in data if key not in self.fields)
            if unknown_keys:
                raise serializers.ValidationError(
                    {key: [self.error_messages["unknown_key"]] for key in unknown_keys}
                )
        return super().to_internal_value(data)


class GeneralPreferencesSerializer(PreferenceSectionSerializer):
    display_timezone = TimezoneField(
        help_text="Zone every date is shown in. null follows the browser's zone."
    )
    default_timezone = TimezoneField(
        help_text="Zone a new schedule trigger opens with. null follows the browser's zone."
    )
    chat_send_key = serializers.ChoiceField(
        choices=ChatSendKey.choices,
        default=ChatSendKey.ENTER.value,
        help_text="The key that sends a chat message; the other one adds a line break.",
    )


class FlowEditorPreferencesSerializer(PreferenceSectionSerializer):
    arrow_colors = serializers.BooleanField(default=True)
    show_inputs_outputs = serializers.BooleanField(default=False)
    edge_style = serializers.ChoiceField(choices=EDGE_STYLES, default=EDGE_STYLE_ORTHOGONAL)
    always_show_node_numbers = serializers.BooleanField(default=False)
    highlight_unused_nodes = serializers.BooleanField(default=False)
    show_minimap = serializers.BooleanField(default=True)
    on_open = serializers.ChoiceField(
        choices=ON_OPEN_CHOICES,
        default=ON_OPEN_FIT,
        help_text="fit shows the whole flow; restore returns to the last viewport.",
    )


def _agent_definition_limit(field_name: str) -> serializers.IntegerField:
    """An optional int checked by the same validators as the agent field it prefills."""
    model_field = AgentDefinition._meta.get_field(field_name)
    return serializers.IntegerField(
        allow_null=True,
        default=None,
        validators=list(model_field.validators),
        help_text=f"{model_field.help_text} Null uses the app default.",
    )


class AgentsPreferencesSerializer(PreferenceSectionSerializer):
    """Values a new agent opens with. Null uses the app default."""

    max_iter = _agent_definition_limit("max_iter")
    max_execution_time = _agent_definition_limit("max_execution_time")
    max_tool_calls = _agent_definition_limit("max_tool_calls")
    tool_timeout = _agent_definition_limit("tool_timeout")
    max_retry_limit = _agent_definition_limit("max_retry_limit")


_sections: dict[str, type[PreferenceSectionSerializer]] = {}


def register_preference_section(
    name: str, serializer_class: type[PreferenceSectionSerializer]
) -> None:
    """Serve `serializer_class` as the preference section `name`.

    Raises:
        ValueError: `name` is not in `PREFERENCE_SECTION_ORDER`, or is already registered.
    """
    if name not in PREFERENCE_SECTION_ORDER:
        raise ValueError(f"{name} is not in PREFERENCE_SECTION_ORDER")
    if name in _sections:
        raise ValueError(f"{name} is already registered")
    _sections[name] = serializer_class


def preference_sections() -> dict[str, type[PreferenceSectionSerializer]]:
    """Return every section by name, in `PREFERENCE_SECTION_ORDER`.

    Called at request or schema-generation time, never at import: the sections of other
    apps are registered only once their `AppConfig.ready()` ran. A section in the order
    that nobody registered raises instead of silently leaving the section out.
    """
    missing = [name for name in PREFERENCE_SECTION_ORDER if name not in _sections]
    if missing:
        raise ImproperlyConfigured(
            f"Preference sections not registered: {', '.join(missing)}. They are "
            "registered from AppConfig.ready(); read them only after the apps are ready."
        )
    return {name: _sections[name] for name in PREFERENCE_SECTION_ORDER}


register_preference_section("general", GeneralPreferencesSerializer)
register_preference_section("flow_editor", FlowEditorPreferencesSerializer)
register_preference_section("agents", AgentsPreferencesSerializer)
