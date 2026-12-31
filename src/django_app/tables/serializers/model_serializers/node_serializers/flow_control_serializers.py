from ai_models.models import DecisionConfig, LLMConfig
from ai_models.serializers.uses_default_model_mixin import UsesDefaultModelConfigSerializerMixin
from django.db import transaction
from django.utils.functional import cached_property
from drf_spectacular.utils import extend_schema_field
from rbac.access.resolver import resolve_request_permissions
from rbac.authorship import AuthorStampingSerializerMixin, LastEditFieldsSerializerMixin
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.fields import (
    OrgScopedPrimaryKeyRelatedField,
)
from rest_framework import serializers
from tables.models.approval_models import ApprovalResponseType
from tables.models.graph_models import (
    ClassificationConditionGroup,
    ClassificationConditionGroupSection,
    ClassificationDecisionTableNode,
    ClassificationDecisionTablePrompt,
    Condition,
    ConditionGroup,
    DecisionTableNode,
    EndNode,
    Graph,
    HumanApprovalNode,
    StartNode,
)
from tables.serializers.base_serializer import (
    BaseGraphEntityMixin,
    ContentHashWritableMixin,
)
from tables.serializers.model_serializers.python_serializers import PythonCodeSerializer
from tables.serializers.utils.list_fields import StrippedStringListField
from tables.serializers.utils.mixins import assert_node_ref_in_graph
from tables.serializers.utils.soft_delete_fields import (
    ExcludeSoftDeleteFieldsMixin,
    KeptLinkPrimaryKeyRelatedField,
)
from tables.serializers.utils.uuid_fields import StrictUUIDField
from tables.services.approvals.approver_directory import (
    OrgApproverDirectory,
    member_display_name,
)
from tables.services.classification_decision_table_node_children import (
    sync_classification_decision_table_children,
)
from tables.services.copy_services.helpers import (
    apply_python_code_fields,
    create_python_code,
)
from tables.services.persistent_variables_service import (
    PersistentVariablesService,
)
from tables.services.python_code_cleanup_service import PythonCodeCleanupService
from tables.validators.cdt_explanations import CdtExplanationsSanitizingMixin
from tables.validators.decision_questions_validator import (
    validate_decision_questions,
    validate_input_map,
)
from tables.validators.human_approval_node_validator import (
    HumanApprovalNodeValidator,
    InlineSubflowHumanNodeGuard,
    inline_subflow_refusal,
)


class StartNodeSerializer(
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    ContentHashWritableMixin,
    serializers.ModelSerializer,
):
    node_name = serializers.SerializerMethodField(read_only=True)
    graph = OrgScopedPrimaryKeyRelatedField(queryset=Graph.objects.all())

    class Meta(BaseGraphEntityMixin.Meta):
        model = StartNode
        fields = [
            "id",
            "uuid",
            "graph",
            "variables",
            "node_name",
            "created_by",
            *BaseGraphEntityMixin.Meta.common_fields,
        ]
        read_only_fields = ["node_name"]

    def get_node_name(self, obj):
        return "__start__"

    def validate(self, attrs):
        PersistentVariablesService().validate_start_node_variables(attrs.get("variables"))
        return super().validate(attrs)

    @transaction.atomic
    def create(self, validated_data):
        instance = super().create(validated_data)
        PersistentVariablesService().sync_from_start_node(
            instance.graph, {}, instance.variables or {}
        )
        return instance

    @transaction.atomic
    def update(self, instance, validated_data):
        old_variables = instance.variables.copy() if instance.variables else {}
        instance = super().update(instance, validated_data)
        PersistentVariablesService().sync_from_start_node(
            instance.graph, old_variables, instance.variables or {}
        )
        return instance


class EndNodeSerializer(
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    ContentHashWritableMixin,
    serializers.ModelSerializer,
):
    node_name = serializers.SerializerMethodField(read_only=True)
    graph = OrgScopedPrimaryKeyRelatedField(queryset=Graph.objects.all())

    class Meta(BaseGraphEntityMixin.Meta):
        model = EndNode
        fields = [
            "id",
            "uuid",
            "graph",
            "output_map",
            "node_name",
            "created_by",
            *BaseGraphEntityMixin.Meta.common_fields,
        ]
        read_only_fields = ["node_name"]

    def get_node_name(self, obj):
        return "__end_node__"


class ConditionSerializer(
    ExcludeSoftDeleteFieldsMixin, ContentHashWritableMixin, serializers.ModelSerializer
):
    condition_group = serializers.PrimaryKeyRelatedField(read_only=True)

    class Meta:
        model = Condition
        fields = "__all__"


class ConditionGroupSerializer(
    ExcludeSoftDeleteFieldsMixin, ContentHashWritableMixin, serializers.ModelSerializer
):
    conditions = ConditionSerializer(many=True, required=False)
    decision_table_node = serializers.PrimaryKeyRelatedField(read_only=True)

    class Meta:
        model = ConditionGroup
        fields = "__all__"


class DecisionTableNodeSerializer(
    ExcludeSoftDeleteFieldsMixin,
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    ContentHashWritableMixin,
    serializers.ModelSerializer,
):
    condition_groups = ConditionGroupSerializer(many=True, required=False)
    graph = OrgScopedPrimaryKeyRelatedField(queryset=Graph.objects.all())

    class Meta:
        model = DecisionTableNode
        fields = "__all__"

    def validate(self, attrs):
        # default/error next nodes and each condition group's next node must live
        # in the same graph as this decision table (same org). Raw int refs.
        graph = attrs.get("graph") or getattr(self.instance, "graph", None)
        for field in ("default_next_node_id", "next_error_node_id"):
            node_id = attrs.get(field, getattr(self.instance, field, None))
            assert_node_ref_in_graph(node_id, graph, field)
        for group in attrs.get("condition_groups", []) or []:
            assert_node_ref_in_graph(
                group.get("next_node_id"), graph, "condition_groups.next_node_id"
            )
        return attrs


class ApproverUserIdsField(serializers.ListField):
    """The member approvers of a Human approval node as user ids, in id order."""

    child = serializers.IntegerField()

    def to_representation(self, data):
        return sorted(user.pk for user in data.all())


class HumanApprovalApproverSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    email = serializers.EmailField()


class HumanApprovalNodeSerializer(
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    ContentHashWritableMixin,
    serializers.ModelSerializer,
):
    graph = OrgScopedPrimaryKeyRelatedField(queryset=Graph.objects.all())
    # Blank and length are checked by HumanApprovalNodeValidator, with the codes the editor shows.
    message = serializers.CharField(allow_blank=True, trim_whitespace=False, default="")
    approver_user_ids = ApproverUserIdsField(source="approver_users", default=list)
    approvers = serializers.SerializerMethodField(
        help_text="The listed approvers who are active members of the flow's organization, in "
        "id order; `name` is the display name, else the email. Empty for a caller without "
        "READ on memberships, who still gets `approver_user_ids`. Read-only: writes use "
        "`approver_user_ids`."
    )
    has_active_approvers = serializers.SerializerMethodField(
        help_text="Whether a listed approver is an active member of the flow's organization; "
        "a flow with a node that has none cannot run. The same for every caller, also one "
        "without READ on memberships."
    )
    # Option text is checked by HumanApprovalNodeValidator, with the codes the editor shows.
    choices = StrippedStringListField(default=list)
    # The range is checked by HumanApprovalNodeValidator, and only while the timeout is on.
    timeout_seconds = serializers.IntegerField(allow_null=True, default=None)
    approved_next_node_id = serializers.IntegerField(allow_null=True, default=None)
    rejected_next_node_id = serializers.IntegerField(allow_null=True, default=None)
    answered_next_node_id = serializers.IntegerField(allow_null=True, default=None)
    timeout_next_node_id = serializers.IntegerField(allow_null=True, default=None)

    class Meta(BaseGraphEntityMixin.Meta):
        model = HumanApprovalNode
        fields = [
            "id",
            "uuid",
            "graph",
            "node_name",
            "node_number",
            "input_map",
            "output_variable_path",
            "message",
            "approver_user_ids",
            "approvers",
            "has_active_approvers",
            "response_type",
            "choices",
            "allow_multiple_choices",
            "allow_other_answer",
            "timeout_enabled",
            "timeout_seconds",
            "approved_next_node_id",
            "rejected_next_node_id",
            "answered_next_node_id",
            "timeout_next_node_id",
            "created_by",
            *BaseGraphEntityMixin.Meta.common_fields,
        ]
        read_only_fields = ["node_number"]

    def validate(self, attrs):
        graph = attrs.get("graph") or self.instance.graph
        self._drop_settings_outside_the_form(attrs)
        attrs["approver_users"] = HumanApprovalNodeValidator().validate(
            graph=graph,
            message=attrs.get("message", getattr(self.instance, "message", "")),
            approver_user_ids=attrs["approver_users"],
            choices=(
                attrs["choices"] if attrs["response_type"] == ApprovalResponseType.CHOICES else None
            ),
            timeout_enabled=attrs["timeout_enabled"],
            timeout_seconds=attrs["timeout_seconds"],
            routes={
                field_name: attrs[field_name]
                for field_name in HumanApprovalNode.route_fields_of_form(
                    attrs["response_type"], attrs["timeout_enabled"]
                )
            },
        )
        # Only a node being added: a flow that already holds one is refused when it is run.
        if self.instance is None and InlineSubflowHumanNodeGuard.is_used_inline(graph.id):
            raise serializers.ValidationError([inline_subflow_refusal()])
        return attrs

    def _drop_settings_outside_the_form(self, attrs: dict) -> None:
        """Fill in the form's settings and clear the options and routes it does not have.

        A form switched in the editor may still send the settings of the old one; they are
        stored empty rather than refused. The same goes for the wait and the Timeout route
        of a timeout that is off.
        """

        def current(field_name: str):
            return attrs.get(field_name, getattr(self.instance, field_name, None))

        response_type = current("response_type") or ApprovalResponseType.BOOLEAN
        attrs["response_type"] = response_type
        attrs.update(
            HumanApprovalNode.choice_settings_of_form(
                response_type,
                choices=current("choices"),
                allow_multiple_choices=current("allow_multiple_choices"),
                allow_other_answer=current("allow_other_answer"),
            )
        )
        timeout_enabled = bool(current("timeout_enabled"))
        attrs["timeout_enabled"] = timeout_enabled
        attrs["timeout_seconds"] = current("timeout_seconds") if timeout_enabled else None
        form_routes = HumanApprovalNode.route_fields_of_form(response_type, timeout_enabled)
        for field_name in HumanApprovalNode.ROUTE_FIELDS:
            attrs[field_name] = current(field_name) if field_name in form_routes else None

    def to_representation(self, node: HumanApprovalNode) -> dict:
        # Read by two fields; a node loaded without the graph view's annotated prefetch
        # needs queries for it, so it is worked out once per node.
        self._active_approvers = OrgApproverDirectory(node.graph.org_id).active_members_among(
            node.approver_users.all()
        )
        return super().to_representation(node)

    @extend_schema_field(HumanApprovalApproverSerializer(many=True))
    def get_approvers(self, node: HumanApprovalNode) -> list[dict]:
        if not self._can_view_members():
            return []
        return [
            {"id": user.pk, "name": member_display_name(user), "email": user.email}
            for user in self._active_approvers
        ]

    def get_has_active_approvers(self, node: HumanApprovalNode) -> bool:
        return bool(self._active_approvers)

    def _can_view_members(self) -> bool:
        # No request (internal use): nobody to show the members to. Resolved once per
        # request, shared with HasOrgPermission, so a graph of many nodes runs no extra query.
        request = self.context.get("request")
        if request is None:
            return False
        return resolve_request_permissions(request).can(ResourceType.MEMBERSHIPS, Permission.READ)


class ClassificationConditionGroupSerializer(serializers.ModelSerializer):
    classification_decision_table_node = serializers.PrimaryKeyRelatedField(read_only=True)
    # prompt_key (preferred) links a same-payload prompt by its per-node key;
    # prompt (pk) is back-compat. Both resolve node-locally.
    prompt = serializers.IntegerField(source="prompt_id", required=False, allow_null=True)
    prompt_key = serializers.CharField(required=False, allow_null=True, write_only=True)
    # section links a same-payload ClassificationConditionGroupSection by its
    # client-generated id; resolved node-locally in the sync service, same
    # reason prompt_key can't be a PrimaryKeyRelatedField (see docstring on
    # _resolve_group_section()).
    section = serializers.CharField(required=False, allow_null=True, write_only=True)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["prompt_key"] = instance.prompt.prompt_key if instance.prompt_id else None
        data["section"] = str(instance.section_id) if instance.section_id else None
        return data

    def validate_group_name(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("group_name may not be blank.")
        return value

    def validate_route_code(self, value):
        # The unique constraint on (node, route_code) skips only NULL.
        return value or None

    class Meta:
        model = ClassificationConditionGroup
        fields = [
            "id",
            "classification_decision_table_node",
            "prompt",
            "prompt_key",
            "created_at",
            "updated_at",
            "metadata",
            "group_name",
            "order",
            "expression",
            "manipulation",
            "continue_flag",
            "next_node_id",
            "dock_visible",
            "field_expressions",
            "field_manipulations",
            "route_code",
            "section",
        ]


class ClassificationConditionGroupSectionSerializer(serializers.ModelSerializer):
    # Declared to drop the UniqueValidator the model serializer adds for the primary key:
    # sections are upserted by id, and it would reject re-saving every stored section. An
    # id that belongs to another node is refused at write time by SectionIdConflictError.
    id = StrictUUIDField()

    class Meta:
        model = ClassificationConditionGroupSection
        fields = ["id", "name", "metadata"]


class ClassificationDecisionTablePromptSerializer(serializers.ModelSerializer):
    """Check a prompt entry of a Classification Decision Table node.

    Nested in the node's serializer it reads the node being saved from there; validated on
    its own, the caller passes that node as `cdt_node` in the context.
    """

    llm_config = KeptLinkPrimaryKeyRelatedField(
        queryset=LLMConfig.objects.all(), required=False, allow_null=True
    )
    decision_config = KeptLinkPrimaryKeyRelatedField(
        queryset=DecisionConfig.objects.all(), required=False, allow_null=True
    )
    questions = serializers.JSONField(required=False)
    input_map = serializers.JSONField(required=False)

    @cached_property
    def _stored_prompts(self) -> list[ClassificationDecisionTablePrompt]:
        # With `many=True` the parent is the list serializer, and the node's is above it.
        node_serializer = getattr(self.parent, "parent", None)
        node = getattr(node_serializer, "instance", None) or self.context.get("cdt_node")
        return list(node.prompt_configs.all()) if node is not None else []

    def get_current_secret_reference(self, source):
        """The config ids any of the node's stored prompts links to, for the kept-link fields.

        Not only the prompt with the same key: a renamed prompt arrives under a new key and
        must keep its link to a binned config.
        """
        config_ids = {getattr(prompt, f"{source}_id") for prompt in self._stored_prompts}
        return config_ids - {None}

    def validate_questions(self, value):
        # A field validator's return value is discarded by DRF; this hook's is kept.
        return validate_decision_questions(value)

    def validate_input_map(self, value):
        return validate_input_map(value)

    class Meta:
        model = ClassificationDecisionTablePrompt
        fields = [
            "id",
            "prompt_key",
            "kind",
            "prompt_text",
            "llm_config",
            "decision_config",
            "questions",
            "input_map",
            "output_schema",
            "result_variable",
            "variable_mappings",
        ]


class ClassificationDecisionTableNodeSerializer(
    UsesDefaultModelConfigSerializerMixin,
    CdtExplanationsSanitizingMixin,
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    serializers.ModelSerializer,
):
    """Create and update a Classification Decision Table node.

    The node's Default LLM is either its own `default_llm_config` or, with
    `use_default_llm_config`, the organization's current Classification Decision Table
    default, resolved when a run starts. A create that sends neither field uses the
    default when the flow's organization has one. Sending a non-null `default_llm_config`
    turns the default off; sending `use_default_llm_config: true` clears
    `default_llm_config`; sending both is a 400. See
    `UsesDefaultModelConfigSerializerMixin`.
    """

    condition_groups = ClassificationConditionGroupSerializer(many=True, required=False)
    sections = ClassificationConditionGroupSectionSerializer(many=True, required=False)
    prompt_configs = ClassificationDecisionTablePromptSerializer(many=True, required=False)
    graph = OrgScopedPrimaryKeyRelatedField(queryset=Graph.objects.all())
    pre_python_code = PythonCodeSerializer(required=False, allow_null=True)
    post_python_code = PythonCodeSerializer(required=False, allow_null=True)
    default_llm_config = KeptLinkPrimaryKeyRelatedField(
        queryset=LLMConfig.objects.all(), required=False, allow_null=True
    )
    fallback_llm_config = KeptLinkPrimaryKeyRelatedField(
        queryset=LLMConfig.objects.all(), required=False, allow_null=True
    )

    class Meta:
        model = ClassificationDecisionTableNode
        fields = [
            "id",
            "uuid",
            "graph",
            "node_name",
            "node_number",
            "pre_python_code",
            "pre_input_map",
            "pre_output_variable_path",
            "post_python_code",
            "post_input_map",
            "post_output_variable_path",
            "pre_storage_grant_read",
            "pre_storage_grant_write",
            "pre_storage_grant_delete",
            "post_storage_grant_read",
            "post_storage_grant_write",
            "post_storage_grant_delete",
            "default_llm_config",
            "use_default_llm_config",
            "fallback_llm_config",
            "default_next_node_id",
            "next_error_node_id",
            "created_by",
            "created_at",
            "updated_at",
            "metadata",
            "condition_groups",
            "sections",
            "prompt_configs",
        ]
        read_only_fields = ["node_number"]

    def default_model_org_id(self, attrs: dict) -> int | None:
        # A node belongs to its flow's organization; the graph field is org-scoped.
        graph = attrs.get("graph") or getattr(self.instance, "graph", None)
        return graph.org_id if graph is not None else None

    def validate(self, attrs):
        graph = attrs.get("graph") or getattr(self.instance, "graph", None)
        for field in ("default_next_node_id", "next_error_node_id"):
            node_id = attrs.get(field, getattr(self.instance, field, None))
            assert_node_ref_in_graph(node_id=node_id, graph=graph, field=field)
        return self.validate_default_model_choice(attrs)

    @transaction.atomic
    def create(self, validated_data):
        condition_groups_data = validated_data.pop("condition_groups", None)
        sections_data = validated_data.pop("sections", None)
        prompt_configs_data = validated_data.pop("prompt_configs", None)
        pre_python_code_data = validated_data.pop("pre_python_code", None)
        post_python_code_data = validated_data.pop("post_python_code", None)

        pre_python_code = None
        if pre_python_code_data is not None:
            pre_python_code = create_python_code(python_code_data=pre_python_code_data)

        post_python_code = None
        if post_python_code_data is not None:
            post_python_code = create_python_code(python_code_data=post_python_code_data)

        node = ClassificationDecisionTableNode.objects.create(
            pre_python_code=pre_python_code,
            post_python_code=post_python_code,
            **validated_data,
        )

        sync_classification_decision_table_children(
            node,
            prompt_configs_data=prompt_configs_data,
            condition_groups_data=condition_groups_data,
            sections_data=sections_data,
        )

        return node

    @transaction.atomic
    def update(self, instance, validated_data):
        condition_groups_data = validated_data.pop("condition_groups", None)
        sections_data = validated_data.pop("sections", None)
        prompt_configs_data = validated_data.pop("prompt_configs", None)
        detached_python_code_ids: set[int] = set()

        if "pre_python_code" in validated_data:
            pre_python_code_data = validated_data.pop("pre_python_code")

            if pre_python_code_data is None:
                if instance.pre_python_code_id is not None:
                    detached_python_code_ids.add(instance.pre_python_code_id)
                instance.pre_python_code = None
            elif instance.pre_python_code is not None:
                python_code = instance.pre_python_code
                expected_hash = pre_python_code_data.pop("content_hash", None)
                if expected_hash is not None:
                    python_code._expected_hash = expected_hash
                apply_python_code_fields(
                    python_code=python_code, python_code_data=pre_python_code_data
                )
            else:
                instance.pre_python_code = create_python_code(python_code_data=pre_python_code_data)

        if "post_python_code" in validated_data:
            post_python_code_data = validated_data.pop("post_python_code")

            if post_python_code_data is None:
                if instance.post_python_code_id is not None:
                    detached_python_code_ids.add(instance.post_python_code_id)
                instance.post_python_code = None
            elif instance.post_python_code is not None:
                python_code = instance.post_python_code
                expected_hash = post_python_code_data.pop("content_hash", None)
                if expected_hash is not None:
                    python_code._expected_hash = expected_hash
                apply_python_code_fields(
                    python_code=python_code, python_code_data=post_python_code_data
                )
            else:
                instance.post_python_code = create_python_code(
                    python_code_data=post_python_code_data
                )

        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()

        PythonCodeCleanupService.delete_orphaned(detached_python_code_ids)

        sync_classification_decision_table_children(
            instance,
            prompt_configs_data=prompt_configs_data,
            condition_groups_data=condition_groups_data,
            sections_data=sections_data,
        )

        return instance
