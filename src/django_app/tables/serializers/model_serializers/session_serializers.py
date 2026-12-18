from rbac.access.entity_permissions.registry import kind_for
from rest_framework import serializers
from tables.models.graph_models import Graph
from tables.models.session_models import (
    AgentSessionMessage,
    Session,
    SessionPrincipal,
    SessionTrigger,
    TaskSessionMessage,
    UserSessionMessage,
)
from tables.serializers.utils.reference_names import _rendered_objects, _shown_id


class UserSessionMessageSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserSessionMessage

        fields = "__all__"


class TaskSessionMessageSerializer(serializers.ModelSerializer):
    class Meta:
        model = TaskSessionMessage

        fields = "__all__"


class AgentSessionMessageSerializer(serializers.ModelSerializer):
    class Meta:
        model = AgentSessionMessage
        fields = "__all__"


class SessionTriggerSerializer(serializers.ModelSerializer):
    """The trigger of a session, read through the session (`session.trigger`).

    The `triggered_by_session_graph_*` fields name the flow of the session that started
    this one (a parent flow or a dispatching flow). They are null when there is no such
    session, its flow is in the recycle bin (its sessions answer like missing ones), or
    its flow belongs to another organization than this session's. The id is also null
    when the reader cannot View that flow; its name stays, as a reference's does. Callers
    serializing a list select `trigger__triggered_by_session__graph` and `graph` to avoid a
    query per row; the flows of every rendered trigger are judged in one query.
    """

    trigger_id = serializers.IntegerField(read_only=True, allow_null=True)
    is_test_run = serializers.BooleanField(read_only=True)
    triggered_by_session_graph_id = serializers.SerializerMethodField()
    triggered_by_session_graph_name = serializers.SerializerMethodField()

    class Meta:
        model = SessionTrigger
        fields = (
            "trigger_type",
            "trigger_id",
            "is_test_run",
            "triggered_by_session_graph_id",
            "triggered_by_session_graph_name",
        )

    def get_triggered_by_session_graph_id(self, trigger: SessionTrigger) -> int | None:
        graph = self._triggered_by_session_graph(trigger)
        if graph is None:
            return None
        return _shown_id(
            self,
            kind_for("flow"),
            graph.id,
            lambda: (
                rendered_graph.id
                for rendered in _rendered_objects(self) or []
                if (rendered_graph := self._triggered_by_session_graph(rendered)) is not None
            ),
        )

    def get_triggered_by_session_graph_name(self, trigger: SessionTrigger) -> str | None:
        graph = self._triggered_by_session_graph(trigger)
        return graph.name if graph is not None else None

    @staticmethod
    def _triggered_by_session_graph(trigger: SessionTrigger) -> Graph | None:
        if trigger.triggered_by_session_id is None:
            return None
        graph = trigger.triggered_by_session.graph
        own_graph = trigger.session.graph
        if graph is None or own_graph is None or not graph.active:
            return None
        if graph.org_id != own_graph.org_id:
            return None
        return graph


class SessionPrincipalSerializer(serializers.ModelSerializer):
    class Meta:
        model = SessionPrincipal
        fields = ["kind", "user", "api_key", "email", "plugin_identifier"]


class SessionSerializer(serializers.ModelSerializer):
    trigger = SessionTriggerSerializer(read_only=True)
    principal = SessionPrincipalSerializer(read_only=True)
    callback_status = serializers.SerializerMethodField()

    class Meta:
        model = Session
        fields = "__all__"
        read_only_fields = [
            "id",
            "status",
            "status_updated_at",
            "variables",
            "created_at",
            "finished_at",
            "graph",
            "parent_session",
            "trigger",
            "principal",
            "callback_status",
        ]

    def get_callback_status(self, session) -> str | None:
        callback = getattr(session, "callback", None)
        return callback.status if callback is not None else None


class SessionLightSerializer(serializers.ModelSerializer):
    has_output_files = serializers.BooleanField(read_only=True)
    graph_name = serializers.CharField(source="graph.name", read_only=True)
    trigger = SessionTriggerSerializer(read_only=True)

    class Meta:
        model = Session
        fields = (
            "id",
            "graph_id",
            "graph_name",
            "status",
            "status_updated_at",
            "created_at",
            "finished_at",
            "parent_session",
            "has_output_files",
            "trigger",
        )
