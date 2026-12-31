import hashlib
import json
import uuid

from ai_models.default_model_config import DefaultModelRole, UsesDefaultModelConfig
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import models
from django.db.models import F
from django.db.models.functions import Length
from knowledge.enums import GraphRagSearchMethod, RagType
from loguru import logger
from rbac.models.enums import Permission
from rbac.models.last_edit import LastEditTrackedModel
from rbac.models.org_scoped import OrgScopedModel
from src.shared.models.decision_models import DECISION_PROMPT_KIND, LLM_PROMPT_KIND

from tables.exceptions import GraphSaveVersionConflictError
from tables.models.approval_models import ApprovalResponseType
from tables.models.base_models import (
    ActiveManager,
    BaseGlobalNode,
    BaseGraphEntity,
    ContentHashMixin,
    GraphAuthorModel,
    NodeIdentityMixin,
    NumberedNode,
    SoftDeleteFields,
    SoftDeleteMixin,
    TestPayloadMixin,
    TimestampMixin,
    _picked_file_ids_for_hash,
    node_uuid_unique_constraint,
    soft_delete_consistency_constraint,
)
from tables.models.label_models import Label


def _graph_storage_file_permissions_field(machine: str) -> models.ManyToManyField:
    return models.ManyToManyField(
        "GraphStorageFilePermission",
        blank=True,
        related_name="+",
        help_text=f"The rows of its flow's Flow files {machine} picks.",
    )


class GraphManager(ActiveManager):
    def get_transitive_subflows(self, graph_id):
        """Return a queryset of all transitively referenced subgraphs using a recursive CTE."""
        from django.db import connection

        with connection.cursor() as cursor:
            cursor.execute(
                """
                WITH RECURSIVE subgraph_tree AS (
                    SELECT sn.subgraph_id
                    FROM tables_subgraphnode sn
                    WHERE sn.graph_id = %s AND sn.active = true
                    UNION
                    SELECT sn.subgraph_id
                    FROM tables_subgraphnode sn
                    INNER JOIN subgraph_tree st ON sn.graph_id = st.subgraph_id
                    WHERE sn.active = true
                )
                SELECT subgraph_id FROM subgraph_tree
                """,
                [graph_id],
            )
            subgraph_ids = [row[0] for row in cursor.fetchall()]

        return self.filter(id__in=subgraph_ids).prefetch_related("tags")

    def _transitive_subflow_links(self, graph_ids: list[int]) -> list[tuple[int, int]]:
        """Return every (flow, subflow) link reachable from any of `graph_ids`, each once, in one query."""
        from django.db import connection

        with connection.cursor() as cursor:
            cursor.execute(
                """
                WITH RECURSIVE subgraph_links AS (
                    SELECT sn.graph_id, sn.subgraph_id
                    FROM tables_subgraphnode sn
                    WHERE sn.graph_id = ANY(%s) AND sn.active = true AND sn.subgraph_id IS NOT NULL
                    UNION
                    SELECT sn.graph_id, sn.subgraph_id
                    FROM tables_subgraphnode sn
                    INNER JOIN subgraph_links sl ON sn.graph_id = sl.subgraph_id
                    WHERE sn.active = true AND sn.subgraph_id IS NOT NULL
                )
                SELECT graph_id, subgraph_id FROM subgraph_links
                """,
                [list(graph_ids)],
            )
            return [tuple(row) for row in cursor.fetchall()]


class Graph(OrgScopedModel, LastEditTrackedModel, TimestampMixin, SoftDeleteMixin):
    objects = GraphManager()

    tags = models.ManyToManyField(to="GraphTag", blank=True, default=[])
    labels = models.ManyToManyField(Label, blank=True, related_name="flows")

    uuid = models.UUIDField(default=uuid.uuid4, unique=True)
    name = models.CharField(max_length=255, blank=False)
    description = models.TextField(blank=True)
    metadata = models.JSONField(default=dict)
    time_to_live = models.IntegerField(
        default=3600, help_text="Session lifitime duration in seconds."
    )
    enable_persistent_variables = models.BooleanField(
        default=False, help_text="If 'True' -> use variables from last session."
    )
    epicchat_enabled = models.BooleanField(
        default=False, help_text="If 'True' -> flow is connected to EpicChat widget."
    )
    save_version = models.BigIntegerField(default=1)
    # High-water mark of issued node badge numbers. Written only by NodeNumberService,
    # and lowered only when an import replaces the graph's content (rewind_to_surviving_nodes).
    # A version restore keeps it.
    node_number_seq = models.IntegerField(default=0, editable=False)

    def save(self, *args, **kwargs):
        """Save the graph, never writing `node_number_seq` on an update.

        The counter moves only through NodeNumberService's UPDATEs. A full save of an
        instance loaded before a number was issued would otherwise write its stale value
        back and lower the counter, and the next number issued would repeat one that a
        live node holds. An insert still writes the default.
        """
        if not self._state.adding and self.pk is not None and not kwargs.get("force_insert"):
            update_fields = kwargs.get("update_fields")
            if update_fields is None:
                deferred_fields = self.get_deferred_fields()
                update_fields = [
                    field.name
                    for field in self._meta.concrete_fields
                    if not field.primary_key and field.attname not in deferred_fields
                ]
            kwargs["update_fields"] = [
                field_name for field_name in update_fields if field_name != "node_number_seq"
            ]
        super().save(*args, **kwargs)

    @classmethod
    def increment_version_if_current(cls, pk: int, expected: int) -> int:
        """
        Atomically increment save_version if the row's current save_version equals `expected`.
        Returns the new save_version on success. Raises GraphSaveVersionConflictError on mismatch.
        Must be called inside a transaction.atomic block by the caller.
        """

        updated = cls.objects.filter(pk=pk, save_version=expected).update(
            save_version=F("save_version") + 1
        )
        if not updated:
            current = cls.objects.filter(pk=pk).values_list("save_version", flat=True).first()
            raise GraphSaveVersionConflictError(current_version=current)
        return expected + 1

    class Meta(OrgScopedModel.Meta):
        abstract = False
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            models.UniqueConstraint(
                fields=["org", "name"],
                condition=models.Q(active=True),
                name="unique_graph_name_per_org",
            ),
        ]


class BaseNode(BaseGraphEntity, BaseGlobalNode, NumberedNode):
    graph = models.ForeignKey("Graph", on_delete=models.CASCADE)
    node_name = models.CharField(max_length=255, blank=True)
    input_map = models.JSONField(default=dict)
    output_variable_path = models.CharField(max_length=255, blank=True, null=True, default=None)

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not self.node_name:
            super().save(*args, **kwargs)
            self.node_name = f"{self.__class__.__name__.lower()}_{self.pk}"
            self.__class__.objects.filter(pk=self.pk).update(node_name=self.node_name)
            return
        super().save(*args, **kwargs)


class PythonNode(GraphAuthorModel, BaseNode, NodeIdentityMixin, SoftDeleteFields):
    graph = models.ForeignKey("Graph", on_delete=models.CASCADE, related_name="python_node_list")
    python_code = models.ForeignKey("PythonCode", on_delete=models.CASCADE)
    test_input = models.JSONField(default=dict, blank=True)
    graph_storage_file_permissions = _graph_storage_file_permissions_field("this node's code")

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            node_uuid_unique_constraint(),
        ]

    def generate_hash(self):
        """
        Generates a SHA-256 hash.
        """

        excluded_fields = [
            "id",
            "uuid",
            "created_at",
            "updated_at",
            "content_hash",
            "metadata",
            "created_by",
            "node_number",
            "python_code",
            "test_input",
        ]

        data = {
            f.name: str(getattr(self, f.name))
            for f in self._meta.fields
            if f.name not in excluded_fields
        }
        nested_python_code_hash = self.python_code.content_hash

        data["python_code"] = nested_python_code_hash
        data.update(_picked_file_ids_for_hash(self))

        data_string = json.dumps(data, sort_keys=True, default=str).encode("utf-8")
        return hashlib.sha256(data_string).hexdigest()


class KnowledgeNode(GraphAuthorModel, BaseNode, NodeIdentityMixin, SoftDeleteFields):
    graph = models.ForeignKey("Graph", on_delete=models.CASCADE, related_name="knowledge_node_list")
    source_collection = models.ForeignKey(
        "knowledge.SourceCollection", on_delete=models.SET_NULL, null=True, blank=True
    )
    # RAG addressed the same way as the agent path and the knowledge service:
    # a type name ("naive"/"graph") plus the impl id surfaced by /available-rags.
    rag_type = models.CharField(
        max_length=30,
        choices=RagType.choices,
        null=True,
        blank=True,
        default=None,
    )
    rag_id = models.IntegerField(null=True, blank=True, default=None)
    query = models.TextField(blank=True, default="")
    search_method = models.CharField(
        max_length=10,
        choices=GraphRagSearchMethod.choices,
        null=True,
        blank=True,
        default=None,
    )
    # A search the knowledge service cannot answer for now (unreachable, timed out, 5xx,
    # 408, 429, or a RAG not ready yet: 409) outputs a note that the search is unavailable
    # and lets the flow go on. A rejected
    # request (any other 4xx, such as a deleted RAG), an empty query or a bad search
    # config still fails the run.
    continue_on_search_error = models.BooleanField(default=False)

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            node_uuid_unique_constraint(),
        ]


class FileExtractorNode(GraphAuthorModel, BaseNode, NodeIdentityMixin, SoftDeleteFields):
    graph = models.ForeignKey(
        "Graph", on_delete=models.CASCADE, related_name="file_extractor_node_list"
    )
    graph_storage_file_permissions = _graph_storage_file_permissions_field("this node")

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            node_uuid_unique_constraint(),
        ]


class KeyValueNode(GraphAuthorModel, BaseNode, NodeIdentityMixin, SoftDeleteFields):
    class Mode(models.TextChoices):
        READ = "read"
        WRITE = "write"
        DELETE = "delete"

    graph = models.ForeignKey("Graph", on_delete=models.CASCADE, related_name="key_value_node_list")
    # SET_NULL: deleting a table is allowed while nodes use it; they stay with no table
    # selected (see KeyValueTableService.delete_table).
    key_value_table = models.ForeignKey(
        "KeyValueTable",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="nodes",
    )
    mode = models.CharField(max_length=16, choices=Mode.choices, default=Mode.READ)
    entries = models.JSONField(default=list, blank=True)

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            node_uuid_unique_constraint(),
        ]


class AudioTranscriptionNode(GraphAuthorModel, BaseNode, NodeIdentityMixin, SoftDeleteFields):
    graph = models.ForeignKey(
        "Graph", on_delete=models.CASCADE, related_name="audio_transcription_node_list"
    )
    graph_storage_file_permissions = _graph_storage_file_permissions_field("this node")

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            node_uuid_unique_constraint(),
        ]


class EndNode(
    GraphAuthorModel, BaseGraphEntity, BaseGlobalNode, NodeIdentityMixin, SoftDeleteFields
):
    # TODO: can be OneToOne field
    graph = models.ForeignKey("Graph", on_delete=models.CASCADE, related_name="end_node")
    output_map = models.JSONField()

    @property
    def node_name(self):
        return "__end_node__"

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            node_uuid_unique_constraint(),
            models.UniqueConstraint(fields=["graph"], name="unique_graph_end_node"),
        ]

    def clean(self):
        super().clean()
        if not self.output_map:
            self.output_map = {"context": "variables"}
            logger.debug('Set default output_map to {"context": "variables"}')

    def save(self, *args, **kwargs):
        if not self.output_map:
            self.output_map = {"context": "variables"}
            logger.debug('Set default output_map to {"context": "variables"}')
        super().save(*args, **kwargs)


class SubGraphNode(GraphAuthorModel, BaseNode, NodeIdentityMixin, SoftDeleteFields):
    graph = models.ForeignKey("Graph", on_delete=models.CASCADE, related_name="subgraph_node_list")
    subgraph = models.ForeignKey(
        "Graph",
        on_delete=models.SET_NULL,
        related_name="as_subgraph",
        null=True,
    )
    separate_session = models.BooleanField(
        default=False,
        help_text="When true, the child flow starts as its own session and this flow carries on without its result.",
    )

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            node_uuid_unique_constraint(),
        ]


class Edge(BaseGraphEntity, SoftDeleteFields):
    graph = models.ForeignKey("Graph", on_delete=models.CASCADE, related_name="edge_list")
    start_node_id = models.BigIntegerField(null=False, default=0)
    end_node_id = models.BigIntegerField(null=False, default=0)

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            models.UniqueConstraint(
                fields=["graph", "start_node_id", "end_node_id"],
                name="unique_graph_edge",
            ),
        ]

    def clean(self):
        # Start/end nodes must exist AND belong to this edge's graph (which also
        # keeps them in the same org). A node in another graph/org is treated as
        # not found.
        start_node = BaseGlobalNode.find_globally(self.start_node_id)
        if not start_node or start_node.graph_id != self.graph_id:
            raise ObjectDoesNotExist(f"Start node with ID {self.start_node_id} not found.")

        end_node = BaseGlobalNode.find_globally(self.end_node_id)
        if not end_node or end_node.graph_id != self.graph_id:
            raise ObjectDoesNotExist(f"End node with ID {self.end_node_id} not found.")


class GraphSessionMessage(models.Model):
    session = models.ForeignKey("Session", on_delete=models.CASCADE)
    created_at = models.DateTimeField()
    name = models.CharField(default="")
    execution_order = models.IntegerField(default=0)
    message_data = models.JSONField()
    # The emitting node's TYPE (e.g. "AGENT"). A node's start and finish rows store it; its
    # other rows (tool calls, end output) may leave it empty and take it from the same
    # node's rows at export. Empty also on non-node rows (graph_end), on user messages
    # (written by Django), and on rows saved before crew sent it that the migration
    # backfill could not type: subflow-inner rows, subflow-session rows, and names
    # missing from the session's old graph snapshot.
    node_type = models.CharField(default="", blank=True)
    uuid = models.UUIDField(null=False, editable=False, unique=True)
    parent_subgraph_execution_id = models.UUIDField(null=True, blank=True, db_index=True)

    class Meta:
        indexes = [
            models.Index(
                fields=["session", "parent_subgraph_execution_id", "id"],
                name="gsm_session_parent_id_idx",
            ),
        ]


class StartNode(
    GraphAuthorModel, BaseGraphEntity, BaseGlobalNode, NodeIdentityMixin, SoftDeleteFields
):
    graph = models.ForeignKey("Graph", on_delete=models.CASCADE, related_name="start_node_list")
    variables = models.JSONField(default=dict)

    @property
    def node_name(self):
        return "__start__"

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            node_uuid_unique_constraint(),
            models.UniqueConstraint(fields=["graph"], name="unique_graph_start_node"),
        ]


class DecisionTableNode(
    GraphAuthorModel,
    BaseGraphEntity,
    BaseGlobalNode,
    NumberedNode,
    NodeIdentityMixin,
    SoftDeleteFields,
):
    graph = models.ForeignKey(
        "Graph", on_delete=models.CASCADE, related_name="decision_table_node_list"
    )
    node_name = models.CharField(max_length=255, blank=True)
    default_next_node_id = models.BigIntegerField(null=True, default=None)
    next_error_node_id = models.BigIntegerField(null=True, default=None)

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            node_uuid_unique_constraint(),
        ]

    def generate_hash(self):
        excluded_fields = [
            "id",
            "uuid",
            "created_at",
            "updated_at",
            "content_hash",
            "metadata",
            "created_by",
            "node_number",
        ]
        data = {
            f.name: str(getattr(self, f.name))
            for f in self._meta.fields
            if f.name not in excluded_fields
        }
        data["condition_groups"] = sorted(
            cg.content_hash for cg in self.condition_groups.all() if cg.content_hash
        )
        data_string = json.dumps(data, sort_keys=True, default=str).encode("utf-8")
        return hashlib.sha256(data_string).hexdigest()

    def clean(self):
        super().clean()

        if self.default_next_node_id:
            default_next_node = BaseGlobalNode.find_globally(self.default_next_node_id)
            if not default_next_node or default_next_node.graph_id != self.graph_id:
                raise ValidationError(
                    {
                        "default_next_node_id": f"Default next node with ID '{self.default_next_node_id}' not found."
                    }
                )

        if self.next_error_node_id:
            next_error_node = BaseGlobalNode.find_globally(self.next_error_node_id)
            if not next_error_node or next_error_node.graph_id != self.graph_id:
                raise ValidationError(
                    {
                        "next_error_node_id": f"Error node with ID '{self.next_error_node_id}' not found."
                    }
                )


class HumanApprovalNode(GraphAuthorModel, BaseNode, NodeIdentityMixin, SoftDeleteFields):
    """A node that pauses the session until a listed approver decides.

    Like a decision table, it stores its routes as node ids on its own row rather than as
    `Edge` rows: an edge has no port, and crew follows every edge of a node.
    """

    ROUTE_FIELDS = (
        "approved_next_node_id",
        "rejected_next_node_id",
        "answered_next_node_id",
        "timeout_next_node_id",
    )
    _OUTCOME_ROUTE_FIELDS_BY_FORM = {
        ApprovalResponseType.BOOLEAN: ("approved_next_node_id", "rejected_next_node_id"),
        ApprovalResponseType.CHOICES: ("answered_next_node_id",),
        ApprovalResponseType.TEXT: ("answered_next_node_id",),
    }

    graph = models.ForeignKey(
        "Graph", on_delete=models.CASCADE, related_name="human_approval_node_list"
    )
    message = models.TextField(blank=True, default="")
    approver_users = models.ManyToManyField("tables.User", blank=True, related_name="+")
    response_type = models.CharField(
        max_length=16, choices=ApprovalResponseType.choices, default=ApprovalResponseType.BOOLEAN
    )
    choices = models.JSONField(default=list, blank=True)
    allow_multiple_choices = models.BooleanField(default=False)
    allow_other_answer = models.BooleanField(default=False)
    timeout_enabled = models.BooleanField(default=False)
    timeout_seconds = models.PositiveIntegerField(null=True, blank=True, default=None)
    approved_next_node_id = models.BigIntegerField(null=True, default=None)
    rejected_next_node_id = models.BigIntegerField(null=True, default=None)
    answered_next_node_id = models.BigIntegerField(null=True, default=None)
    timeout_next_node_id = models.BigIntegerField(null=True, default=None)

    @classmethod
    def route_fields_of_form(cls, response_type: str, timeout_enabled: bool) -> tuple[str, ...]:
        """The route fields a node of this form follows; any form has Timeout while it is on."""
        outcome_routes = cls._OUTCOME_ROUTE_FIELDS_BY_FORM[response_type]
        return (*outcome_routes, "timeout_next_node_id") if timeout_enabled else outcome_routes

    @staticmethod
    def choice_settings_of_form(
        response_type: str,
        *,
        choices: list[str] | None,
        allow_multiple_choices: bool | None,
        allow_other_answer: bool | None,
    ) -> dict:
        """The choice settings a node of this form stores; empty unless it is a Choices form."""
        if response_type == ApprovalResponseType.CHOICES:
            return {
                "choices": choices or [],
                "allow_multiple_choices": bool(allow_multiple_choices),
                "allow_other_answer": bool(allow_other_answer),
            }
        return {"choices": [], "allow_multiple_choices": False, "allow_other_answer": False}

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            node_uuid_unique_constraint(),
        ]

    def generate_hash(self):
        excluded_fields = [
            "id",
            "uuid",
            "created_at",
            "updated_at",
            "metadata",
            "created_by",
            "node_number",
        ]
        data = {
            f.name: str(getattr(self, f.name))
            for f in self._meta.fields
            if f.name not in excluded_fields
        }
        data["approver_users"] = sorted(user.pk for user in self.approver_users.all())
        data_string = json.dumps(data, sort_keys=True, default=str).encode("utf-8")
        return hashlib.sha256(data_string).hexdigest()

    def clean(self):
        super().clean()
        for field_name in self.ROUTE_FIELDS:
            node_id = getattr(self, field_name)
            if not node_id:
                continue
            target = BaseGlobalNode.find_globally(node_id)
            if not target or target.graph_id != self.graph_id:
                raise ValidationError({field_name: f"Next node with ID '{node_id}' not found."})


class ConditionGroup(ContentHashMixin, SoftDeleteFields):
    decision_table_node = models.ForeignKey(
        "DecisionTableNode", on_delete=models.CASCADE, related_name="condition_groups"
    )
    group_name = models.CharField(max_length=255, blank=False)
    group_type = models.CharField(max_length=255, blank=False)  # simple, complex
    order = models.PositiveIntegerField(blank=False, default=0)
    expression = models.CharField(max_length=255, null=True, blank=True, default=None)
    manipulation = models.CharField(max_length=255, null=True, blank=True, default=None)

    next_node_id = models.BigIntegerField(null=True, default=None)

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            models.UniqueConstraint(
                fields=["decision_table_node", "group_name"],
                name="unique_decision_table_node_group_name",
            ),
        ]
        ordering = ["order"]

    def generate_hash(self):
        excluded_fields = ["id", "created_at", "updated_at", "content_hash", "metadata"]
        data = {
            f.name: str(getattr(self, f.name))
            for f in self._meta.fields
            if f.name not in excluded_fields
        }
        data["conditions"] = sorted(c.content_hash for c in self.conditions.all() if c.content_hash)
        data_string = json.dumps(data, sort_keys=True, default=str).encode("utf-8")
        return hashlib.sha256(data_string).hexdigest()

    def clean(self):
        super().clean()

        if self.next_node_id:
            next_node = BaseGlobalNode.find_globally(self.next_node_id)
            # Same graph as the owning decision table (⇒ same org).
            owner_graph_id = getattr(self.decision_table_node, "graph_id", None)
            if not next_node or next_node.graph_id != owner_graph_id:
                raise ValidationError(
                    {"next_node_id": f"Next node with ID '{self.next_node_id}' not found."}
                )


class Condition(ContentHashMixin, SoftDeleteFields):
    condition_group = models.ForeignKey(
        "ConditionGroup", on_delete=models.CASCADE, related_name="conditions"
    )
    condition_name = models.CharField(max_length=512, blank=False)
    order = models.PositiveIntegerField(blank=False, default=0)
    condition = models.CharField(max_length=5000, blank=False)

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            models.UniqueConstraint(
                fields=["condition_group", "condition_name"],
                name="unique_condition_group_condition_name",
            ),
        ]
        ordering = ["order"]


# Legacy graph-domain `Organization` and `OrganizationUser` (anonymous named
# flow end-users) were replaced by the RBAC models `Organization` and
# `OrganizationUser` (see rbac/models/). GraphOrganization and
# GraphOrganizationUser below now hold per-flow persistent variables scoped to
# those RBAC entities.
#
# - GraphOrganization(graph)                         -> org-level persistent vars
#   .user_variables                                 -> seed template for new
#                                                      GraphOrganizationUser rows
# - GraphOrganizationUser(graph, organization_user) -> per-membership persistent
#                                                      vars (one User in one Org)


class BasePersistentEntity(models.Model):
    graph = models.ForeignKey("Graph", on_delete=models.CASCADE)
    persistent_variables = models.JSONField(
        default=dict,
        help_text="Variables that persistent for specific entity for specific flow",
    )

    class Meta:
        abstract = True


class GraphOrganization(BasePersistentEntity, SoftDeleteFields):
    # Org is derived from graph.org (a flow has exactly one owning org), so this
    # row is a 1:1 extension of Graph holding org-level persistent variables.
    # TODO refactor to use user_variable for persistent variables
    user_variables = models.JSONField(
        default=dict,
        help_text="Seed template of variables copied into each user's GraphOrganizationUser row",
    )

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            models.UniqueConstraint(
                fields=["graph"],
                name="unique_persistent_state_per_flow",
            ),
        ]


class GraphOrganizationUser(BasePersistentEntity, SoftDeleteFields):
    # FK points at RBAC OrganizationUser (User x Org membership), so per-user
    # persistent state is scoped per-org as well
    # TODO refactor to use user_variable for persistent variables
    organization_user = models.ForeignKey(
        "rbac.OrganizationUser",
        on_delete=models.CASCADE,
        related_name="graph_persistent_states",
    )

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            models.UniqueConstraint(
                fields=["graph", "organization_user"],
                name="unique_user_per_flow",
            ),
        ]


class WebhookTriggerNode(
    GraphAuthorModel,
    BaseGraphEntity,
    TestPayloadMixin,
    BaseGlobalNode,
    NumberedNode,
    NodeIdentityMixin,
    SoftDeleteFields,
):
    node_name = models.CharField(max_length=255, blank=False)
    graph = models.ForeignKey(
        "Graph", on_delete=models.CASCADE, related_name="webhook_trigger_node_list"
    )
    webhook_trigger = models.ForeignKey(
        "WebhookTrigger",
        on_delete=models.SET_NULL,
        null=True,
        related_name="webhook_trigger_nodes",
    )
    python_code = models.ForeignKey("PythonCode", on_delete=models.CASCADE)
    graph_storage_file_permissions = _graph_storage_file_permissions_field("this node's code")

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            node_uuid_unique_constraint(),
        ]

    def generate_hash(self):
        """
        Generates a SHA-256 hash.
        """

        excluded_fields = [
            "id",
            "uuid",
            "created_at",
            "updated_at",
            "content_hash",
            "metadata",
            "created_by",
            "node_number",
            "python_code",
            "test_payload",
        ]

        data = {
            f.name: str(getattr(self, f.attname))
            for f in self._meta.fields
            if f.name not in excluded_fields
        }
        nested_python_code_hash = self.python_code.content_hash

        data["python_code"] = nested_python_code_hash
        data.update(_picked_file_ids_for_hash(self))

        data_string = json.dumps(data, sort_keys=True, default=str).encode("utf-8")
        return hashlib.sha256(data_string).hexdigest()


class TelegramTriggerNode(
    GraphAuthorModel,
    BaseGraphEntity,
    TestPayloadMixin,
    BaseGlobalNode,
    NumberedNode,
    NodeIdentityMixin,
    SoftDeleteFields,
):
    node_name = models.CharField(max_length=255, blank=False)
    telegram_bot_api_key_secret = models.ForeignKey(
        "Secret",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="telegram_trigger_nodes",
    )
    graph = models.ForeignKey(
        "Graph", on_delete=models.CASCADE, related_name="telegram_trigger_node_list"
    )
    webhook_trigger = models.ForeignKey(
        "WebhookTrigger",
        on_delete=models.SET_NULL,
        null=True,
        related_name="telegram_trigger_nodes",
    )

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            node_uuid_unique_constraint(),
        ]

    def generate_hash(self):
        excluded_fields = [
            "id",
            "uuid",
            "created_at",
            "updated_at",
            "content_hash",
            "metadata",
            "created_by",
            "node_number",
            "test_payload",
        ]
        data = {
            f.name: str(getattr(self, f.attname))
            for f in self._meta.fields
            if f.name not in excluded_fields
        }
        data["fields"] = sorted(
            field.content_hash for field in self.fields.all() if field.content_hash
        )
        data_string = json.dumps(data, sort_keys=True, default=str).encode("utf-8")
        return hashlib.sha256(data_string).hexdigest()


class TelegramTriggerNodeField(ContentHashMixin, SoftDeleteFields):
    telegram_trigger_node = models.ForeignKey(
        TelegramTriggerNode, on_delete=models.CASCADE, related_name="fields"
    )
    parent = models.CharField(max_length=50, blank=False)  # message, callback_query
    field_name = models.CharField(max_length=255, blank=False)
    variable_path = models.CharField(max_length=255, blank=False)

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            models.UniqueConstraint(
                fields=["telegram_trigger_node", "field_name", "parent"],
                name="unique_telegram_trigger_node_field_name_parent",
            ),
        ]


class ScheduleTriggerNode(
    GraphAuthorModel,
    BaseGraphEntity,
    BaseGlobalNode,
    NumberedNode,
    NodeIdentityMixin,
    SoftDeleteFields,
):
    class RunMode(models.TextChoices):
        ONCE = "once", "Once"
        REPEAT = "repeat", "Repeat"

    class TimeUnit(models.TextChoices):
        SECONDS = "seconds", "Seconds"
        MINUTES = "minutes", "Minutes"
        HOURS = "hours", "Hours"
        DAYS = "days", "Days"
        WEEKS = "weeks", "Weeks"
        MONTHS = "months", "Months"

    class EndType(models.TextChoices):
        NEVER = "never", "Never"
        ON_DATE = "on_date", "On Date"
        AFTER_N_RUNS = "after_n_runs", "After N Runs"

    ALLOWED_WEEKDAYS = {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}

    node_name = models.CharField(max_length=255, blank=False)
    graph = models.ForeignKey(
        "Graph", on_delete=models.CASCADE, related_name="schedule_trigger_node_list"
    )
    is_active = models.BooleanField(default=False)
    timezone = models.CharField(max_length=64, default="UTC", blank=True)
    run_mode = models.CharField(max_length=10, choices=RunMode.choices, null=True, blank=True)
    start_date_time = models.DateTimeField(null=True, blank=True)
    every = models.IntegerField(null=True, blank=True)
    unit = models.CharField(max_length=10, null=True, blank=True, choices=TimeUnit.choices)
    weekdays = models.JSONField(null=True, blank=True)
    end_type = models.CharField(max_length=15, choices=EndType.choices, null=True, blank=True)
    end_date_time = models.DateTimeField(null=True, blank=True)
    max_runs = models.IntegerField(null=True, blank=True)
    current_runs = models.IntegerField(default=0)
    next_run_date_time = models.DateTimeField(null=True, blank=True)
    # Set when a once-mode run was skipped because the scheduler was down at its
    # start time; cleared when the schedule is reconfigured or reactivated.
    missed_run_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            node_uuid_unique_constraint(),
        ]

    def generate_hash(self):
        excluded_fields = [
            "id",
            "uuid",
            "created_at",
            "updated_at",
            "content_hash",
            "metadata",
            "created_by",
            "node_number",
            "current_runs",
            "next_run_date_time",
            "missed_run_at",
        ]
        data = {
            f.name: str(getattr(self, f.attname))
            for f in self._meta.fields
            if f.name not in excluded_fields
        }
        data_string = json.dumps(data, sort_keys=True, default=str).encode("utf-8")
        return hashlib.sha256(data_string).hexdigest()


class ClassificationDecisionTableNode(
    GraphAuthorModel,
    BaseGraphEntity,
    BaseGlobalNode,
    NumberedNode,
    NodeIdentityMixin,
    SoftDeleteFields,
    UsesDefaultModelConfig,
):
    default_model_config_field = "default_llm_config"
    default_model_role = DefaultModelRole.CLASSIFICATION_DECISION_TABLE

    graph = models.ForeignKey(
        "Graph",
        on_delete=models.CASCADE,
        related_name="classification_decision_table_node_list",
    )
    node_name = models.CharField(max_length=255, blank=True)
    pre_python_code = models.ForeignKey(
        "PythonCode",
        on_delete=models.CASCADE,
        null=True,
        default=None,
        related_name="cdt_pre_nodes",
    )
    pre_input_map = models.JSONField(default=dict, blank=True)
    pre_output_variable_path = models.CharField(max_length=512, null=True, default=None, blank=True)
    post_python_code = models.ForeignKey(
        "PythonCode",
        on_delete=models.CASCADE,
        null=True,
        default=None,
        related_name="cdt_post_nodes",
    )
    post_input_map = models.JSONField(default=dict, blank=True)
    post_output_variable_path = models.CharField(
        max_length=512, null=True, default=None, blank=True
    )
    pre_graph_storage_file_permissions = _graph_storage_file_permissions_field(
        "this node's pre code"
    )
    post_graph_storage_file_permissions = _graph_storage_file_permissions_field(
        "this node's post code"
    )
    prompts = models.JSONField(default=dict, blank=True)
    default_llm_config = models.ForeignKey(
        "ai_models.LLMConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cdt_nodes_as_default",
    )
    # Retried once when an LLM prompt's own config fails with a provider-side error.
    fallback_llm_config = models.ForeignKey(
        "ai_models.LLMConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cdt_nodes_as_fallback",
    )
    default_next_node_id = models.BigIntegerField(null=True, default=None)
    next_error_node_id = models.BigIntegerField(null=True, default=None)

    def clean(self):
        super().clean()

        if self.default_next_node_id:
            default_next_node = BaseGlobalNode.find_globally(self.default_next_node_id)
            if not default_next_node:
                raise ValidationError(
                    {
                        "default_next_node_id": f"Default next node with ID '{self.default_next_node_id}' not found."
                    }
                )

        if self.next_error_node_id:
            next_error_node = BaseGlobalNode.find_globally(self.next_error_node_id)
            if not next_error_node:
                raise ValidationError(
                    {
                        "next_error_node_id": f"Error node with ID '{self.next_error_node_id}' not found."
                    }
                )

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            node_uuid_unique_constraint(),
            UsesDefaultModelConfig.default_or_own_constraint(
                "default_llm_config", "cdt_node_default_or_own_llm_config"
            ),
        ]


class ClassificationDecisionTablePrompt(TimestampMixin, SoftDeleteFields):
    class Kind(models.TextChoices):
        LLM = LLM_PROMPT_KIND, "LLM"
        DECISION = DECISION_PROMPT_KIND, "Decision model"

    cdt_node = models.ForeignKey(
        "ClassificationDecisionTableNode",
        on_delete=models.CASCADE,
        related_name="prompt_configs",
    )
    prompt_key = models.CharField(max_length=255)
    kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.LLM)
    prompt_text = models.TextField(blank=True, default="")
    llm_config = models.ForeignKey(
        "ai_models.LLMConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cdt_prompts",
    )
    decision_config = models.ForeignKey(
        "ai_models.DecisionConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cdt_prompts",
    )
    questions = models.JSONField(default=dict, blank=True)
    input_map = models.JSONField(default=dict, blank=True)
    output_schema = models.JSONField(default=dict, blank=True)
    result_variable = models.CharField(max_length=255, default="prompt_result")
    variable_mappings = models.JSONField(default=dict, blank=True)

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        # Forbids only the other kind's field. "Required" is not a database rule:
        # deleting a config sets the link to null and must not fail.
        constraints = [
            soft_delete_consistency_constraint(),
            models.CheckConstraint(
                condition=models.Q(kind=LLM_PROMPT_KIND, decision_config__isnull=True)
                | models.Q(kind=DECISION_PROMPT_KIND, llm_config__isnull=True),
                name="cdt_prompt_kind_fields",
            ),
        ]
        unique_together = ("cdt_node", "prompt_key")


class ClassificationConditionGroupSection(BaseGraphEntity, SoftDeleteFields):
    # A child row of its classification decision table, with no `graph` of its own.
    last_edit_owner_field = None

    id = models.UUIDField(primary_key=True)  # client-generated id — and the Django PK
    classification_decision_table_node = models.ForeignKey(
        "ClassificationDecisionTableNode",
        on_delete=models.CASCADE,
        related_name="sections",
    )
    name = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [soft_delete_consistency_constraint()]


class ClassificationConditionGroup(BaseGraphEntity, SoftDeleteFields):
    # A child row of its classification decision table, with no `graph` of its own.
    last_edit_owner_field = None

    classification_decision_table_node = models.ForeignKey(
        "ClassificationDecisionTableNode",
        on_delete=models.CASCADE,
        related_name="condition_groups",
    )
    group_name = models.CharField(max_length=255, blank=False)
    order = models.PositiveIntegerField(blank=False, default=0)
    expression = models.TextField(null=True, default=None, blank=True)
    prompt = models.ForeignKey(
        "ClassificationDecisionTablePrompt",
        on_delete=models.SET_NULL,
        null=True,
        default=None,
        related_name="condition_groups",
    )
    manipulation = models.TextField(null=True, default=None, blank=True)
    continue_flag = models.BooleanField(default=False)
    next_node_id = models.BigIntegerField(null=True, default=None)
    dock_visible = models.BooleanField(default=True)
    field_expressions = models.JSONField(default=dict, blank=True)
    field_manipulations = models.JSONField(default=dict, blank=True)
    route_code = models.CharField(max_length=128, null=True, default=None, blank=True)
    section = models.ForeignKey(
        "ClassificationConditionGroupSection",
        on_delete=models.SET_NULL,
        null=True,
        default=None,
        blank=True,
        related_name="condition_groups",
    )

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        ordering = ["order"]
        constraints = [
            soft_delete_consistency_constraint(),
            models.UniqueConstraint(
                fields=["classification_decision_table_node", "route_code"],
                condition=models.Q(route_code__isnull=False),
                name="unique_route_code_per_cdt_node",
            ),
        ]

    def clean(self):
        super().clean()

        if self.next_node_id is not None:
            next_node = BaseGlobalNode.find_globally(self.next_node_id)
            if not next_node:
                raise ValidationError(
                    {"next_node_id": f"Error node with ID '{self.next_node_id}' not found."}
                )


class GraphNote(
    GraphAuthorModel, BaseGraphEntity, BaseGlobalNode, NodeIdentityMixin, SoftDeleteFields
):
    graph = models.ForeignKey("Graph", on_delete=models.CASCADE, related_name="graph_note_list")
    content = models.TextField()

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            node_uuid_unique_constraint(),
        ]


class GraphVersion(LastEditTrackedModel, SoftDeleteMixin):
    graph = models.ForeignKey(
        "Graph",
        on_delete=models.CASCADE,
        related_name="versions",
    )
    # Always the flow's org; stored on the version so the recycle bin can scope it by
    # its own org column, like every other bin resource.
    org = models.ForeignKey(
        "rbac.Organization",
        on_delete=models.CASCADE,
        related_name="+",
    )
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True, default="")
    snapshot = models.JSONField(help_text="Serialized graph state: nodes, edges, metadata.")
    dependencies = models.JSONField(
        default=dict,
        help_text="Lightweight manifest of external dependency IDs referenced at snapshot time.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    objects = ActiveManager()
    all_objects = models.Manager()

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [soft_delete_consistency_constraint()]
        ordering = ["-created_at"]


class StorageFile(OrgScopedModel, LastEditTrackedModel, SoftDeleteFields):
    """A file or folder in an organization's storage, mirrored from the storage backend."""

    ITEM_TYPE_CHOICES = [("file", "file"), ("folder", "folder")]

    path = models.CharField(
        max_length=1000,
        help_text="Org-relative path, never starts with '/'. Folders end with '/'.",
    )
    name = models.CharField(max_length=255, help_text="Last path segment, denormalized for search.")
    item_type = models.CharField(
        max_length=6,
        choices=ITEM_TYPE_CHOICES,
        default="file",
        help_text="Whether this row represents a file or a folder.",
    )
    size = models.BigIntegerField(
        null=True,
        blank=True,
        help_text="File size in bytes. NULL for folders or when size is unknown.",
    )
    s3_modified = models.DateTimeField(
        null=True,
        blank=True,
        help_text="LastModified timestamp from the storage backend. NULL when unknown.",
    )
    is_system = models.BooleanField(
        default=False,
        help_text="True for files written by the platform itself (e.g. session outputs). Not filtered yet.",
    )
    parent_path = models.CharField(
        max_length=1000,
        default="",
        help_text="Immediate parent directory path ending in '/', or '' for root entries. Enables single-level listing.",
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        help_text="Timestamp when this DB row was first created.",
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        help_text="Timestamp of the last update to this row.",
    )

    class Meta(OrgScopedModel.Meta):
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            # A binned row keeps its path, so a new upload to the same path must
            # not clash with it. Two binned rows may share a path too.
            models.UniqueConstraint(
                fields=["org", "path"],
                condition=models.Q(active=True),
                name="unique_active_storage_file_per_org",
            ),
        ]
        indexes = [
            *OrgScopedModel.Meta.indexes,
            models.Index(fields=["org", "path"]),
            models.Index(fields=["org", "parent_path"]),
            # The top-level item a binned row comes back with: the shortest path of its
            # batch at or above it, asked once per binned row by the permission checks.
            models.Index(
                F("org"),
                F("soft_delete_batch"),
                Length("path"),
                condition=models.Q(soft_delete_batch__isnull=False),
                name="storage_file_batch_root",
            ),
            # What lies inside a folder (`path LIKE 'folder/%'`): the index above cannot
            # serve a prefix match under the database's collation, this one can.
            models.Index(
                fields=["org", "path"],
                opclasses=["int8_ops", "varchar_pattern_ops"],
                condition=models.Q(active=True),
                name="storage_file_live_path_prefix",
            ),
        ]


class GraphStorageFilePermission(SoftDeleteFields):
    """One row of a flow's Flow files: a storage file or folder and what the flow may do on it.

    A file appears once per flow; a folder row covers everything inside it. Nodes of the
    flow pick rows. Binning the file deletes its rows and the picks with them
    (`storage_file_link_models`); a binned flow keeps its rows.
    """

    soft_delete_reference_fields = ("storage_file",)
    graph = models.ForeignKey(
        "Graph", on_delete=models.CASCADE, related_name="storage_file_permissions"
    )
    storage_file = models.ForeignKey(
        "StorageFile", on_delete=models.CASCADE, related_name="graph_permissions"
    )
    permissions = models.IntegerField(
        default=0,
        help_text="Bitmask of rbac Permission bits; only LIST, READ, UPDATE and DELETE.",
    )
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            models.UniqueConstraint(
                fields=["graph", "storage_file"], name="unique_graph_storage_file"
            ),
            # The bits of `FLOW_FILE_ACTIONS` (machine_file_access.flow_files), no other.
            models.CheckConstraint(
                condition=models.Q(
                    permissions=F("permissions").bitand(
                        int(
                            Permission.LIST
                            | Permission.READ
                            | Permission.UPDATE
                            | Permission.DELETE
                        )
                    )
                ),
                name="graph_storage_file_permission_known_bits",
            ),
        ]


class SessionStorageFile(models.Model):
    session = models.ForeignKey("Session", on_delete=models.CASCADE, related_name="storage_files")
    storage_file = models.ForeignKey(
        "StorageFile", on_delete=models.CASCADE, related_name="session_storage_files"
    )
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["session", "storage_file"],
                name="unique_session_storage_file",
            )
        ]


class TaskNode(GraphAuthorModel, BaseNode, NodeIdentityMixin, SoftDeleteFields):
    graph = models.ForeignKey(
        "Graph",
        on_delete=models.CASCADE,
        related_name="task_node_list",
        help_text="Graph this task node belongs to.",
    )
    agent_definition = models.ForeignKey(
        "agents.AgentDefinition",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        default=None,
        related_name="task_nodes",
        help_text="AgentDefinition that executes this task. Null allowed — runtime surfaces a missing-agent error.",
    )
    instructions = models.TextField(
        blank=True,
        default="",
        help_text="Prompt text passed to the agent for this task. Empty means no task-level instructions.",
    )
    output_schema = models.JSONField(
        default=dict,
        blank=True,
        help_text="JSON schema the task output must conform to. Empty dict means no schema enforcement.",
    )
    remember_output = models.BooleanField(
        default=False,
        help_text="If True, this task's output is remembered for the current run and injected as context into subsequently executed task nodes in the same session.",
    )
    surface_list = models.ManyToManyField(
        "agents.Surface",
        blank=True,
        related_name="task_nodes",
        help_text="Surfaces attached to this task node.",
    )

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            node_uuid_unique_constraint(),
        ]


class AgentNode(GraphAuthorModel, BaseNode, NodeIdentityMixin, SoftDeleteFields):
    """Node representing an agent that executes an ordered list of sub-tasks (AgentNodeTask) with shared surfaces."""

    graph = models.ForeignKey(
        "Graph",
        on_delete=models.CASCADE,
        related_name="agent_node_list",
        help_text="Graph this agent node belongs to.",
    )
    agent_definition = models.ForeignKey(
        "agents.AgentDefinition",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        default=None,
        related_name="agent_nodes",
        help_text="AgentDefinition that executes this node's tasks. Null allowed — runtime surfaces a missing-agent error.",
    )
    surface_list = models.ManyToManyField(
        "agents.Surface",
        blank=True,
        related_name="agent_nodes",
        help_text="Surfaces attached to this agent node.",
    )

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(),
            node_uuid_unique_constraint(),
        ]


class AgentNodeTask(TimestampMixin, SoftDeleteFields):
    """Child sub-task of an AgentNode; not a graph node — executes sequentially within the parent node."""

    agent_node = models.ForeignKey(
        AgentNode,
        on_delete=models.CASCADE,
        related_name="tasks",
        help_text="Parent AgentNode this task belongs to.",
    )
    name = models.CharField(
        max_length=255,
        help_text="Name of this sub-task, unique within the parent agent node.",
    )
    order = models.PositiveIntegerField(
        help_text="Zero-based position within the parent agent node. Tasks execute in ascending order.",
    )
    instructions = models.TextField(
        blank=True,
        default="",
        help_text="Prompt text passed to the agent for this sub-task. Empty means no task-level instructions.",
    )
    output_schema = models.JSONField(
        default=dict,
        blank=True,
        help_text="Optional JSON schema the task output must conform to. Empty dict = no enforcement.",
    )
    context_tasks = models.ManyToManyField(
        "self",
        symmetrical=False,
        blank=True,
        related_name="dependent_tasks",
        help_text="Earlier sibling tasks whose outputs are injected as context for this task.",
    )

    class Meta:
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        ordering = ["order"]
        constraints = [
            soft_delete_consistency_constraint(),
            models.UniqueConstraint(
                fields=["agent_node", "order"],
                name="uniq_agentnodetask_node_order",
                deferrable=models.Deferrable.DEFERRED,
            ),
            models.UniqueConstraint(
                fields=["agent_node", "name"],
                name="uniq_agentnodetask_node_name",
                deferrable=models.Deferrable.DEFERRED,
            ),
        ]

    @property
    def graph_id(self) -> int:
        """The flow this task belongs to, through its agent node."""
        return self.agent_node.graph_id

    def clean(self):
        super().clean()

        if self.pk:
            invalid = self.context_tasks.exclude(agent_node=self.agent_node)

            if invalid.exists():
                raise ValidationError("context_tasks must belong to the same agent_node.")

            forward = self.context_tasks.filter(order__gte=self.order)

            if forward.exists():
                raise ValidationError(
                    "context_tasks must reference tasks with a strictly lower order."
                )
