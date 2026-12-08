from datetime import UTC
from decimal import Decimal

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from src.shared.redis_keys import SPEND_PERIODS
from src.shared.retention import DataType
from tables.models.user import User

from rbac.models import Organization, OrganizationConfig

# Product cap: 100 years. 0 = unlimited.
AUDIT_RETENTION_DAYS_MAX = 36_500


class OrganizationCreateRequestSerializer(serializers.Serializer):
    """Schema-only — real validation in OrganizationValidationService."""

    name = serializers.CharField(max_length=255)
    audit_retention_days = serializers.IntegerField(
        min_value=0, max_value=AUDIT_RETENTION_DAYS_MAX, required=False, default=0
    )


class OrganizationRenameRequestSerializer(serializers.Serializer):
    """Schema-only — real validation in OrganizationValidationService.

    Both fields are optional, but at least one must be sent.
    """

    name = serializers.CharField(max_length=255, required=False)
    audit_retention_days = serializers.IntegerField(
        min_value=0, max_value=AUDIT_RETENTION_DAYS_MAX, required=False
    )


class OrganizationSettingsUpdateSerializer(serializers.Serializer):
    """Validate the org self-service settings PATCH body.

    This serializer is the only validation: OrganizationManagementService
    stores the value as given. 0 = unlimited (default).
    """

    audit_retention_days = serializers.IntegerField(min_value=0, max_value=AUDIT_RETENTION_DAYS_MAX)


class _SpendLimitField(serializers.DecimalField):
    """A USD limit with cents; an empty string is an error, not a removed limit (that is null)."""

    def __init__(self, **kwargs):
        super().__init__(
            max_digits=11,
            decimal_places=2,
            min_value=Decimal("0.01"),
            max_value=Decimal("999999999.99"),
            allow_null=True,
            **kwargs,
        )

    def validate_empty_values(self, data):
        # DecimalField reads a blank string as null when null is allowed.
        if isinstance(data, str) and not data.strip():
            self.fail("invalid")
        return super().validate_empty_values(data)


class OrganizationSpendLimitsSerializer(serializers.Serializer):
    """An organization's USD spend limit per period; null means no limit.

    As input, a partial update: a period left out keeps its limit. An unknown period is
    rejected under its own name.
    """

    day = _SpendLimitField(required=False)
    week = _SpendLimitField(required=False)
    month = _SpendLimitField(required=False)
    year = _SpendLimitField(required=False)

    def to_internal_value(self, data):
        if isinstance(data, dict):
            unknown = {key: ["Unknown period."] for key in data if key not in self.fields}
            if unknown:
                raise serializers.ValidationError(unknown)
        return super().to_internal_value(data)


class OrganizationSpendUpdateSerializer(serializers.Serializer):
    limits = OrganizationSpendLimitsSerializer()


class OrganizationSpendPeriodSerializer(serializers.Serializer):
    period = serializers.ChoiceField(choices=SPEND_PERIODS)
    starts_at = serializers.DateTimeField(default_timezone=UTC)
    resets_at = serializers.DateTimeField(default_timezone=UTC)
    spent_usd = serializers.DecimalField(max_digits=22, decimal_places=6)
    limit_usd = serializers.DecimalField(max_digits=11, decimal_places=2, allow_null=True)
    used_fraction = serializers.FloatField(allow_null=True)
    state = serializers.ChoiceField(choices=["none", "ok", "warning", "reached"])


class OrganizationSpendSerializer(serializers.Serializer):
    """The organization's spend limits and its live spend in the current day, week, month and year."""

    limits = OrganizationSpendLimitsSerializer()
    periods = OrganizationSpendPeriodSerializer(many=True)


class OrganizationConfigSerializer(serializers.ModelSerializer):
    """Nested under OrganizationResponseSerializer as `config` - same pattern
    as RealtimeAgentReadSerializer's openai_config/elevenlabs_config/
    gemini_config (each 1:1 sidecar config model gets its own dedicated
    ModelSerializer, nested by field name matching the relation's own
    related_name, rather than reaching across the relation with a dotted
    `source=` on the parent serializer).

    The `*_effective_days` fields are the data retention actually applied
    (0 = unlimited), named as in the /retention/ endpoint. They are computed
    from the loaded config row and settings.RETENTION_POLICY, so they add no
    queries.
    """

    sessions_effective_days = serializers.SerializerMethodField()
    conversations_effective_days = serializers.SerializerMethodField()
    audit_effective_days = serializers.SerializerMethodField()

    class Meta:
        model = OrganizationConfig
        fields = [
            "audit_retention_days",
            "sessions_effective_days",
            "conversations_effective_days",
            "audit_effective_days",
        ]
        read_only_fields = fields

    @extend_schema_field(OpenApiTypes.INT)
    def get_sessions_effective_days(self, config: OrganizationConfig) -> int:
        return config.effective_retention_days(DataType.SESSIONS)

    @extend_schema_field(OpenApiTypes.INT)
    def get_conversations_effective_days(self, config: OrganizationConfig) -> int:
        return config.effective_retention_days(DataType.CONVERSATIONS)

    @extend_schema_field(OpenApiTypes.INT)
    def get_audit_effective_days(self, config: OrganizationConfig) -> int:
        return config.effective_retention_days(DataType.AUDIT)


class OrganizationResponseSerializer(serializers.ModelSerializer):
    """Response shape for every Organization endpoint (list, create, rename,
    deactivate, reactivate, settings). `member_count` is supplied by the
    queryset annotation in OrganizationManagementService.
    """

    member_count = serializers.IntegerField(read_only=True)
    # Relies on the service layer's select_related("config").
    config = OrganizationConfigSerializer(read_only=True)

    class Meta:
        model = Organization
        fields = [
            "id",
            "name",
            "is_active",
            "member_count",
            "config",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class OrganizationAdminUserSerializer(serializers.ModelSerializer):
    """User shape embedded under `admins` in the organizations list response.

    `avatar_url` is built by DRF's ImageField when `request` is in the
    serializer context, matching the convention used by /api/profile/.
    """

    avatar_url = serializers.ImageField(source="avatar", use_url=True, read_only=True)

    class Meta:
        model = User
        fields = ["id", "email", "display_name", "avatar_url"]
        read_only_fields = fields


class OrganizationListResponseSerializer(OrganizationResponseSerializer):
    """Response shape for GET /api/admin/organizations/ only.

    Adds `admins`: serialized from the `admins` attribute that
    `OrganizationManagementService.list_organizations_with_admins` attaches
    to each Organization instance (fallback already resolved by the
    service)."""

    admins = OrganizationAdminUserSerializer(many=True, read_only=True)

    class Meta(OrganizationResponseSerializer.Meta):
        fields = [*OrganizationResponseSerializer.Meta.fields, "admins"]
        read_only_fields = fields
