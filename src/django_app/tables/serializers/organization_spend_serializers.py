from datetime import UTC
from decimal import Decimal

from rest_framework import serializers
from src.shared.redis_keys import SPEND_PERIODS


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
