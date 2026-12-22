from django.db.models import Count
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rbac.models import OrganizationConfig
from rest_framework import serializers
from tables.models.session_models import SessionPrincipal

from dashboard.models import (
    DashboardActiveTrigger,
    DashboardKnowledgeUsage,
    DashboardReport,
    DashboardTriggerType,
)
from dashboard.services.schedule import next_build_at
from dashboard.services.stats import (
    FLOW_ORDERINGS,
    MAX_PERIODS,
    PERIOD_GROUPS,
    RUN_TYPE_FILTERS,
    SOURCE_ORDERINGS,
    period_count,
)

ACTIVE_TRIGGERS_PREVIEW = 7
ACTIVE_TRIGGER_ORDER = ("trigger_type", "graph_name", "node_name", "id")

TOTAL_FIELDS = (
    "agents",
    "flows",
    "roles_builtin",
    "roles_custom",
    "users",
    "knowledge_total",
    "knowledge_naive",
    "knowledge_graph",
    "knowledge_not_indexed",
    "files",
    "files_bytes",
    "llm_configs",
    "embedding_configs",
    "realtime_configs",
    "tools_python",
    "tools_mcp",
    "plugins",
)


class DashboardActiveTriggerSerializer(serializers.ModelSerializer):
    class Meta:
        model = DashboardActiveTrigger
        fields = (
            "trigger_type",
            "node_id",
            "node_name",
            "graph_id",
            "graph_name",
            "next_run_at",
            "last_event_at",
        )


class DashboardKnowledgeUsageSerializer(serializers.ModelSerializer):
    class Meta:
        model = DashboardKnowledgeUsage
        fields = (
            "rag_type",
            "collections",
            "embedding_tokens",
            "llm_input_tokens",
            "llm_output_tokens",
            "cost_usd",
            "unknown_cost_count",
        )


class DashboardReportSerializer(serializers.ModelSerializer):
    next_build_at = serializers.SerializerMethodField()
    totals = serializers.SerializerMethodField()
    active_triggers = serializers.SerializerMethodField()
    active_trigger_counts = serializers.SerializerMethodField()
    knowledge_usage = serializers.SerializerMethodField()

    class Meta:
        model = DashboardReport
        fields = (
            "built_at",
            "next_build_at",
            "totals",
            "active_triggers",
            "active_trigger_counts",
            "knowledge_usage",
        )

    @extend_schema_field(OpenApiTypes.DATETIME)
    def get_next_build_at(self, report):
        config = OrganizationConfig.objects.filter(org_id=report.org_id).first()
        return serializers.DateTimeField().to_representation(
            next_build_at(
                report.built_at,
                config and config.dashboard_refresh_minutes,
                config and config.dashboard_refresh_daily_at,
            )
        )

    def get_totals(self, report):
        return {field: getattr(report, field) for field in TOTAL_FIELDS}

    def get_active_triggers(self, report):
        rows = DashboardActiveTrigger.objects.filter(org_id=report.org_id).order_by(
            *ACTIVE_TRIGGER_ORDER
        )[:ACTIVE_TRIGGERS_PREVIEW]
        return DashboardActiveTriggerSerializer(rows, many=True).data

    @extend_schema_field(
        {"type": "object", "additionalProperties": {"type": "integer"}, "example": {"schedule": 5}}
    )
    def get_active_trigger_counts(self, report):
        counts = dict.fromkeys(DashboardTriggerType.values, 0)
        rows = (
            DashboardActiveTrigger.objects.filter(org_id=report.org_id)
            .values("trigger_type")
            .annotate(count=Count("id"))
            .order_by()
        )
        counts.update({row["trigger_type"]: row["count"] for row in rows})
        return counts

    def get_knowledge_usage(self, report):
        rows = DashboardKnowledgeUsage.objects.filter(org_id=report.org_id).order_by("rag_type")
        return DashboardKnowledgeUsageSerializer(rows, many=True).data


class DashboardPeriodQuerySerializer(serializers.Serializer):
    to = serializers.DateField()
    run_type = serializers.ChoiceField(choices=list(RUN_TYPE_FILTERS), default="all")

    def get_fields(self):
        return {"from": serializers.DateField(), **super().get_fields()}

    def validate(self, data):
        if data["from"] > data["to"]:
            raise serializers.ValidationError({"from": "Must not be after 'to'."})
        return data


class DashboardStatsQuerySerializer(DashboardPeriodQuerySerializer):
    group = serializers.ChoiceField(choices=list(PERIOD_GROUPS))

    def validate(self, data):
        data = super().validate(data)
        if period_count(data["from"], data["to"], data["group"]) > MAX_PERIODS:
            raise serializers.ValidationError(
                {
                    "from": f"The range has more than {MAX_PERIODS} periods. "
                    "Choose a shorter range or, if possible, a larger group."
                }
            )
        return data


class DashboardFlowsQuerySerializer(DashboardPeriodQuerySerializer):
    ordering = serializers.ChoiceField(
        choices=[prefix + key for key in FLOW_ORDERINGS for prefix in ("", "-")], default="-runs"
    )
    graph_id = serializers.ListField(child=serializers.IntegerField(), required=False)
    source_kind = serializers.CharField(required=False)
    source_ref = serializers.CharField(required=False, allow_blank=True, default="")


class DashboardSourcesQuerySerializer(DashboardPeriodQuerySerializer):
    ordering = serializers.ChoiceField(
        choices=[prefix + key for key in SOURCE_ORDERINGS for prefix in ("", "-")], default="-total"
    )
    source_kind = serializers.ListField(
        child=serializers.ChoiceField(choices=SessionPrincipal.ActionKind.choices), required=False
    )
    graph_id = serializers.ListField(child=serializers.IntegerField(), required=False)


class DashboardActiveTriggersQuerySerializer(serializers.Serializer):
    trigger_type = serializers.ListField(
        child=serializers.ChoiceField(choices=DashboardTriggerType.choices), required=False
    )
    graph_id = serializers.ListField(child=serializers.IntegerField(), required=False)
