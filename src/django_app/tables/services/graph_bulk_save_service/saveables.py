from tables.constants.decision_table_constants import (
    CONDITION_GROUP_INPUT_FIELDS,
    CONDITION_INPUT_FIELDS,
)
from tables.exceptions import (
    BulkSaveValidationError,
    NodeChildValidationError,
    SectionIdConflictError,
    SectionNotFoundError,
)
from tables.models.base_models import NumberedNode
from tables.models.graph_models import (
    ClassificationConditionGroup,
    ClassificationConditionGroupSection,
    ClassificationDecisionTableNode,
    Condition,
    ConditionGroup,
    DecisionTableNode,
    HumanApprovalNode,
)
from tables.services.classification_decision_table_node_children import (
    CLASSIFICATION_CONDITION_GROUP_INPUT_FIELDS,
    CLASSIFICATION_CONDITION_GROUP_UPDATE_FIELDS,
    resolve_group_prompt,
)
from tables.services.graph_bulk_save_service.data_types import NodeRef
from tables.services.rag_assignment_service import SearchConfigService
from tables.validators.knowledge_node_validator import KnowledgeNodeValidator

"""
Fields present on the wire (bulk-save payload) that must never reach DB.
Add new wire-only fields here; all saveable classes
strip them automatically via _clean_for_write().
"""
_WIRE_ONLY_FIELDS: frozenset[str] = frozenset(
    {
        "temp_id",  # client-side temp node reference, not a model field, never persisted
        "start_temp_id",
        "end_temp_id",
        "source_temp_id",
        "default_next_node_temp_id",
        "next_error_node_temp_id",
        "next_node_temp_id",
        "approved_next_node_temp_id",
        "rejected_next_node_temp_id",
        "answered_next_node_temp_id",
        "timeout_next_node_temp_id",
        "node_number_hint",
    }
)


def _clean_for_write(validated: dict) -> None:
    """Strip wire-only fields from a validated-data dict before any ORM write."""
    for field in _WIRE_ONLY_FIELDS:
        validated.pop(field, None)


class _SerializerSaveable:
    """
    Wraps a validated DRF serializer and calls create/update directly.

    DRF's .save() raises AssertionError if .data was ever accessed on the
    serializer instance (e.g. by an IDE debugger during Pass 1). Calling
    create/update directly bypasses that guard so the code works identically
    in debug and production modes.

    Returns the saved model instance so callers can register temp_id mappings.

    Node saveables with nested rows subclass it and write the node row through
    super().save(), so every node type honours assigned_node_number on create.
    """

    def __init__(self, serializer):
        self._serializer = serializer
        # Set by the service before the write; None lets the model mint its own number.
        self.assigned_node_number: int | None = None

    @property
    def is_create(self) -> bool:
        return self._serializer.instance is None

    @property
    def node_number_hint(self) -> int | None:
        return self._serializer.validated_data.get("node_number_hint")

    def save(self):
        s = self._serializer
        validated = dict(s.validated_data)
        _clean_for_write(validated)
        if s.instance is None:
            if self.assigned_node_number is not None:
                validated["node_number"] = self.assigned_node_number
            return s.create(validated)
        return s.update(s.instance, validated)


def _real_ref_ids(*refs: NodeRef | None) -> set[int]:
    return {ref.value for ref in refs if ref is not None and not ref.is_temp}


class _DecisionTableNodeRefsSaveable:
    """
    Deferred resolver for the three routing node-id fields of DecisionTableNode
    that may reference a temp_id belonging to a node created in the same request:
        - DecisionTableNode.default_next_node_id
        - DecisionTableNode.next_error_node_id
        - ConditionGroup.next_node_id  (one per condition group)

    resolve_and_save() is called after ALL _NodeSaveable instances have run, so
    temp_id_map is fully populated regardless of node ordering in the payload.

    Uses QuerySet.update() — bypasses model.save() / clean() intentionally.
    content_hash is a dynamic @property on both models so no stale-hash issue.
    """

    def __init__(
        self,
        default_next_ref: NodeRef | None,
        next_error_ref: NodeRef | None,
        group_refs: list[NodeRef | None],
    ):
        self._default_next_ref = default_next_ref
        self._next_error_ref = next_error_ref
        self._group_refs = group_refs

        # Populated by DecisionTableNodeSaveable.save() after DB writes.
        self._decision_table_node_id: int | None = None
        self._group_ids: list[int] = []

    def set_node_id(self, node_id: int) -> None:
        """Called by DecisionTableNodeSaveable after the node is saved."""
        self._decision_table_node_id = node_id

    def real_routing_refs(self) -> dict[str | None, set[int]]:
        return {
            None: _real_ref_ids(self._default_next_ref, self._next_error_ref, *self._group_refs)
        }

    def set_group_ids(self, groups: list) -> None:
        """
        Called by DecisionTableNodeSaveable after bulk_create returns.
        groups is the list of ConditionGroup instances in the same positional
        order as group_refs.
        """
        self._group_ids = [g.id for g in groups]

    def resolve_and_save(self, temp_id_map: dict) -> None:
        node_updates: dict = {}

        if self._default_next_ref is not None:
            ref = self._default_next_ref
            node_updates["default_next_node_id"] = (
                temp_id_map[str(ref.value)] if ref.is_temp else ref.value
            )

        if self._next_error_ref is not None:
            ref = self._next_error_ref
            node_updates["next_error_node_id"] = (
                temp_id_map[str(ref.value)] if ref.is_temp else ref.value
            )

        if node_updates:
            DecisionTableNode.objects.filter(id=self._decision_table_node_id).update(**node_updates)

        for group_id, ref in zip(self._group_ids, self._group_refs, strict=False):
            if ref is not None:
                ConditionGroup.objects.filter(id=group_id).update(
                    next_node_id=temp_id_map[str(ref.value)] if ref.is_temp else ref.value
                )


class _ClassificationDecisionTableNodeRefsSaveable:
    """
    Deferred resolver for the routing node-id fields of ClassificationDecisionTableNode
    that may reference a temp_id belonging to a node created in the same request:
        - ClassificationDecisionTableNode.default_next_node_id
        - ClassificationDecisionTableNode.next_error_node_id
        - ClassificationConditionGroup.next_node_id  (one per condition group)
    """

    def __init__(
        self,
        default_next_ref: NodeRef | None,
        next_error_ref: NodeRef | None,
        group_refs: list[NodeRef | None],
    ):
        self._default_next_ref = default_next_ref
        self._next_error_ref = next_error_ref
        self._group_refs = group_refs

        self._cdt_node_id: int | None = None
        self._group_ids: list[int] = []

    def set_node_id(self, node_id: int) -> None:
        self._cdt_node_id = node_id

    def real_routing_refs(self) -> dict[str | None, set[int]]:
        return {
            None: _real_ref_ids(self._default_next_ref, self._next_error_ref, *self._group_refs)
        }

    def set_group_ids(self, groups: list) -> None:
        self._group_ids = [g.id for g in groups]

    def resolve_and_save(self, temp_id_map: dict) -> None:
        node_updates: dict = {}

        if self._default_next_ref is not None:
            ref = self._default_next_ref
            node_updates["default_next_node_id"] = (
                temp_id_map[str(ref.value)] if ref.is_temp else ref.value
            )

        if self._next_error_ref is not None:
            ref = self._next_error_ref
            node_updates["next_error_node_id"] = (
                temp_id_map[str(ref.value)] if ref.is_temp else ref.value
            )

        if node_updates:
            ClassificationDecisionTableNode.objects.filter(id=self._cdt_node_id).update(
                **node_updates
            )

        for group_id, ref in zip(self._group_ids, self._group_refs, strict=False):
            if ref is not None:
                ClassificationConditionGroup.objects.filter(id=group_id).update(
                    next_node_id=temp_id_map[str(ref.value)] if ref.is_temp else ref.value
                )


class _HumanApprovalNodeRoutesSaveable:
    """
    Deferred resolver for the route fields of a HumanApprovalNode
    (approved / rejected / answered / timeout next node id) that reference a temp_id of a node
    created in the same request. Runs after every node is saved, like the decision
    table one; real ids are already written by the node's serializer.
    """

    def __init__(self, route_refs: dict[str, NodeRef]):
        self._route_refs = route_refs
        # Set by HumanApprovalNodeSaveable after the node is written.
        self._node_id: int | None = None

    def set_node_id(self, node_id: int) -> None:
        self._node_id = node_id

    def real_routing_refs(self) -> dict[str | None, set[int]]:
        """Real target ids by route field, so a bad one is reported on that field."""
        return {
            field_name: {ref.value}
            for field_name, ref in self._route_refs.items()
            if not ref.is_temp
        }

    def resolve_and_save(self, temp_id_map: dict) -> None:
        updates = {
            field_name: temp_id_map[str(ref.value)]
            for field_name, ref in self._route_refs.items()
            if ref.is_temp
        }
        if updates:
            HumanApprovalNode.objects.filter(id=self._node_id).update(**updates)


class HumanApprovalNodeSaveable(_SerializerSaveable):
    """Writes a HumanApprovalNode and hands its id to the deferred route resolver."""

    def __init__(self, serializer):
        super().__init__(serializer)
        # _HumanApprovalNodeRoutesSaveable | None, wired in by the factory's build_deferred.
        self._deferred = None

    @property
    def form_route_fields(self) -> tuple[str, ...]:
        validated_data = self._serializer.validated_data
        return HumanApprovalNode.route_fields_of_form(
            validated_data["response_type"], validated_data["timeout_enabled"]
        )

    def save(self):
        node = super().save()
        if self._deferred is not None:
            self._deferred.set_node_id(node.id)
        return node


class DecisionTableNodeSaveable(_SerializerSaveable):
    """
    Wraps a validated DecisionTableNodeBulkSerializer and its condition_groups data.

    Defers the actual save so it can be executed inside the atomic write phase.
    Replicates the nested logic from DecisionTableNodeModelViewSet._create_or_update_node.

    If any routing field (default_next_node_id, next_error_node_id, or a
    condition group's next_node_id) references a temp_id, a
    _DecisionTableNodeRefsSaveable is wired in via the deferred_refs_saveable
    argument. That saveable runs after all nodes are saved (alongside edge
    saveables) and performs a QuerySet.update() to resolve the deferred ids.
    """

    def __init__(
        self,
        serializer,
        condition_groups_data,
        deferred_refs_saveable=None,
        instance=None,
    ):
        super().__init__(serializer)
        self._condition_groups_data = condition_groups_data
        self._deferred = deferred_refs_saveable  # _DecisionTableNodeRefsSaveable | None
        self._instance = instance

    def save(self):
        node = super().save()

        if self._instance is not None:
            Condition.objects.filter(condition_group__decision_table_node=node).delete()
            ConditionGroup.objects.filter(decision_table_node=node).delete()

        # Inform the deferred saveable of the saved node id before group creation,
        # so it is always set even when condition_groups_data is empty.
        if self._deferred is not None:
            self._deferred.set_node_id(node.id)

        created_groups = []
        if self._condition_groups_data:
            created_groups = self._create_condition_groups(node, self._condition_groups_data)

        if self._deferred is not None:
            self._deferred.set_group_ids(created_groups)

        return node

    @staticmethod
    def _create_condition_groups(node, groups_data: list[dict]) -> list:
        """Create ConditionGroup and Condition records. Returns the created groups list."""
        groups_to_create = []
        conditions_map = []

        for group_data in groups_data:
            group_fields = {
                k: v for k, v in group_data.items() if k in CONDITION_GROUP_INPUT_FIELDS
            }
            groups_to_create.append(ConditionGroup(decision_table_node=node, **group_fields))
            conditions_map.append(group_data.get("conditions", []))

        created_groups = ConditionGroup.objects.bulk_create(groups_to_create)

        conditions_to_create = []
        for group, conditions_data in zip(created_groups, conditions_map, strict=False):
            for cond_data in conditions_data:
                condition_fields = {
                    k: v for k, v in cond_data.items() if k in CONDITION_INPUT_FIELDS
                }
                conditions_to_create.append(Condition(condition_group=group, **condition_fields))

        if conditions_to_create:
            Condition.objects.bulk_create(conditions_to_create)

        return created_groups


class ClassificationDecisionTableNodeSaveable(_SerializerSaveable):
    """
    Wraps a validated ClassificationDecisionTableNodeBulkSerializer and its condition_groups data.
    On update, deletes old ClassificationConditionGroup records and bulk_creates new ones.
    """

    def __init__(
        self,
        serializer,
        condition_groups_data,
        sections_data,
        deferred_refs_saveable=None,
        instance=None,
    ):
        super().__init__(serializer)
        self._condition_groups_data = condition_groups_data
        self._sections_data = sections_data
        self._deferred = (
            deferred_refs_saveable  # _ClassificationDecisionTableNodeRefsSaveable | None
        )
        self._instance = instance

    def save(self):
        node = super().save()
        # NOTE: the serializer's update upserts prompt_configs by prompt_key (stable IDs).

        if self._deferred is not None:
            self._deferred.set_node_id(node.id)

        created_groups = []

        sections_by_id: dict = {}
        if self._sections_data is not None:
            incoming_section_ids = {s["id"] for s in self._sections_data}
            node.sections.exclude(id__in=incoming_section_ids).delete()
            for section_data in self._sections_data:
                # all_objects: a soft-deleted section's id still occupies the primary key.
                existing_section = ClassificationConditionGroupSection.all_objects.filter(
                    id=section_data["id"]
                ).first()
                if (
                    existing_section is not None
                    and existing_section.classification_decision_table_node_id != node.id
                ):
                    raise SectionIdConflictError(section_data["id"])
                section, _ = ClassificationConditionGroupSection.objects.update_or_create(
                    id=section_data["id"],
                    defaults={
                        "classification_decision_table_node": node,
                        "name": section_data.get("name", ""),
                        "metadata": section_data.get("metadata", {}),
                    },
                )
                sections_by_id[str(section.id)] = section
        elif self._instance is not None:
            sections_by_id = {str(s.id): s for s in node.sections.all()}

        if self._condition_groups_data is not None:
            # Build prompt map keyed by old prompt ID → new prompt instance,
            # using prompt_key as the stable bridge.
            # The serializer's update upserts the prompts, so their IDs are stable
            # across saves. We still need to map the frontend's integer prompt PK
            # to the current DB instance in case this is a newly-created node.
            node_prompts = list(node.prompt_configs.all())
            prompt_by_id = {p.id: p for p in node_prompts}
            # prompt_key is the preferred bridge: it links a group to a prompt
            # created in this same payload (which has no stable pk yet on create).
            prompt_by_key = {p.prompt_key: p for p in node_prompts}

            incoming_route_codes = {
                gd["route_code"] for gd in self._condition_groups_data if gd.get("route_code")
            }

            if self._instance is not None:
                incoming_names = {
                    gd["group_name"]
                    for gd in self._condition_groups_data
                    if not gd.get("route_code") and gd.get("group_name")
                }
                # Delete groups that are no longer in the payload.
                node.condition_groups.exclude(route_code__isnull=True).exclude(
                    route_code__in=incoming_route_codes
                ).delete()
                node.condition_groups.filter(route_code__isnull=True).exclude(
                    group_name__in=incoming_names
                ).delete()

            # ordered_groups preserves input order for deferred ref resolution.
            ordered_groups: list = [None] * len(self._condition_groups_data)
            to_bulk_create: list[tuple[int, ClassificationConditionGroup]] = []
            to_bulk_update: list[ClassificationConditionGroup] = []

            existing_by_rc = {}
            existing_by_name = {}
            if self._instance is not None:
                for g in node.condition_groups.all():
                    if g.route_code:
                        existing_by_rc[g.route_code] = g
                    else:
                        existing_by_name[g.group_name] = g

            for idx, group_data in enumerate(self._condition_groups_data):
                gd = {
                    k: v
                    for k, v in group_data.items()
                    if k in CLASSIFICATION_CONDITION_GROUP_INPUT_FIELDS
                }

                # `prompt` and `section` are never input columns; both resolve among
                # this node's own rows. The raw request dict carries the numeric
                # prompt pk under `prompt` (the single-node serializer maps it to
                # `prompt_id`).
                gd["prompt"] = resolve_group_prompt(
                    group_data.get("prompt_key"),
                    group_data.get("prompt"),
                    prompt_by_key,
                    prompt_by_id,
                )

                # Resolve the section FK node-locally, mirroring the prompt
                # resolution above: the section may have just been created in
                # this same payload (see sections_by_id above).
                section_id = group_data.get("section")
                if section_id:
                    section = sections_by_id.get(str(section_id))
                    if section is None:
                        raise SectionNotFoundError(section_id)
                    gd["section"] = section
                else:
                    gd["section"] = None

                rc = gd.get("route_code")
                existing = (
                    existing_by_rc.get(rc) if rc else existing_by_name.get(gd.get("group_name"))
                )

                if existing is not None:
                    for attr, val in gd.items():
                        setattr(existing, attr, val)
                    to_bulk_update.append(existing)
                    ordered_groups[idx] = existing
                else:
                    obj = ClassificationConditionGroup(
                        classification_decision_table_node=node, **gd
                    )
                    to_bulk_create.append((idx, obj))
                    ordered_groups[idx] = obj  # will have .id after bulk_create

            if to_bulk_update:
                ClassificationConditionGroup.objects.bulk_update(
                    to_bulk_update, CLASSIFICATION_CONDITION_GROUP_UPDATE_FIELDS
                )

            if to_bulk_create:
                new_objs = ClassificationConditionGroup.objects.bulk_create(
                    [obj for _, obj in to_bulk_create]
                )
                for (idx, _), new_obj in zip(to_bulk_create, new_objs, strict=False):
                    ordered_groups[idx] = new_obj

            created_groups = ordered_groups

        if self._deferred is not None:
            self._deferred.set_group_ids(created_groups)

        return node


class KnowledgeNodeSaveable(_SerializerSaveable):
    """Wraps a validated KnowledgeNodeBulkSerializer plus the node's already
    validated nested search_configs (validated by the factory via
    NestedSearchConfigSerializer). Config rows are reverse OneToOne relations, not
    node fields, so they are written through the shared SearchConfigService — the
    same non-destructive merge path the CRUD serializer uses.
    """

    def __init__(self, serializer, search_configs, instance=None):
        super().__init__(serializer)
        self._search_configs = search_configs
        self._instance = instance

    def save(self):
        KnowledgeNodeValidator().validate_serializer(self._serializer)
        node = super().save()

        if self._search_configs:
            SearchConfigService.apply_node_search_configs(node, self._search_configs)

        return node


class _NodeSaveable:
    """
    Wraps an inner saveable (any node type) and an optional temp_id.

    After the inner save(), if temp_id is set the real DB id is registered
    in the shared temp_id_map so edge saveables can resolve it.

    list_key and index locate the item in the request, so an error that can
    only be detected while writing is reported like a Pass 1 item error.

    model_class is the registry's model for the list, because not every node
    serializer is a ModelSerializer that could name it.
    """

    def __init__(
        self,
        inner: _SerializerSaveable,
        temp_id: str | None,
        list_key: str,
        index: int,
        model_class: type,
    ):
        self._inner = inner
        self._temp_id = temp_id
        self._list_key = list_key
        self._index = index
        self._model_class = model_class

    @property
    def is_create(self) -> bool:
        return self._inner.is_create

    @property
    def is_numbered(self) -> bool:
        return issubclass(self._model_class, NumberedNode)

    @property
    def node_number_hint(self) -> int | None:
        return self._inner.node_number_hint

    @property
    def assigned_node_number(self) -> int | None:
        return self._inner.assigned_node_number

    @assigned_node_number.setter
    def assigned_node_number(self, number: int) -> None:
        self._inner.assigned_node_number = number

    def save(self, temp_id_map: dict):
        try:
            instance = self._inner.save()
        except NodeChildValidationError as exc:
            # Nested child rows (e.g. a group's prompt or section) resolve against
            # rows synced by this same save, so they cannot be checked before the
            # write. Raising rolls the whole save back.
            raise BulkSaveValidationError({self._list_key: {str(self._index): exc.detail}}) from exc
        if self._temp_id and instance is not None:
            temp_id_map[self._temp_id] = instance.id


class _EdgeSaveable:
    """
    Wraps a validated EdgeBulkSerializer and the parsed NodeRef for each end.
    At write time, temp refs are resolved from temp_id_map to real DB ids.
    """

    def __init__(self, serializer, start_ref: NodeRef, end_ref: NodeRef, instance=None):
        self._s = serializer
        self._start_ref = start_ref
        self._end_ref = end_ref
        self._instance = instance

    def resolve_and_save(self, temp_id_map: dict):
        s = self._s
        validated = dict(s.validated_data)

        _clean_for_write(validated)
        validated.pop("start_temp_id", None)
        validated.pop("end_temp_id", None)

        validated["start_node_id"] = (
            temp_id_map[str(self._start_ref.value)]
            if self._start_ref.is_temp
            else self._start_ref.value
        )
        validated["end_node_id"] = (
            temp_id_map[str(self._end_ref.value)] if self._end_ref.is_temp else self._end_ref.value
        )

        if self._instance is None:
            s.create(validated)
        else:
            s.update(self._instance, validated)
