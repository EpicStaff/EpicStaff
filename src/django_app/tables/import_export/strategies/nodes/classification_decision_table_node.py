import uuid

from import_export.constants import SOURCE_DEFAULT_LLM_CONFIG_KEY
from import_export.enums import EntityType
from import_export.id_mapper import IDMapper
from import_export.strategies.base import EntityImportExportStrategy
from proxies.import_export.python_code_venv import python_code_venv_ids
from rbac.authorship import resolve_author
from rest_framework import serializers
from src.shared.models.decision_models import DECISION_PROMPT_KIND, LLM_PROMPT_KIND

from tables.import_export.default_model_choices import source_default_llm_config_id
from tables.import_export.serializers.classification_decision_table_node import (
    ClassificationConditionGroupImportSerializer,
    ClassificationDecisionTableNodeImportSerializer,
)
from tables.import_export.utils import create_imported_python_code
from tables.models import ClassificationDecisionTableNode, PythonCode
from tables.models.graph_models import (
    ClassificationConditionGroupSection,
    ClassificationDecisionTablePrompt,
)
from tables.services.secrets.declaration_binder import SecretBindingOwner
from tables.validators.decision_questions_validator import (
    validate_decision_questions,
    validate_input_map,
)


class ClassificationDecisionTableNodeStrategy(EntityImportExportStrategy):
    entity_type = EntityType.CLASSIFICATION_DECISION_TABLE_NODE
    serializer_class = ClassificationDecisionTableNodeImportSerializer

    def get_instance(self, entity_id: int) -> ClassificationDecisionTableNode | None:
        return ClassificationDecisionTableNode.objects.filter(id=entity_id).first()

    def get_preview_data(self, instance: ClassificationDecisionTableNode) -> dict:
        return {"id": instance.id, "graph": instance.graph_id}

    def extract_dependencies_from_instance(self, instance: ClassificationDecisionTableNode) -> dict:
        return self._dependencies(instance, org_id=None)

    def extract_org_scoped_dependencies(
        self, instance: ClassificationDecisionTableNode, org_id: int
    ) -> dict:
        return self._dependencies(instance, org_id=org_id)

    @staticmethod
    def _dependencies(instance: ClassificationDecisionTableNode, *, org_id: int | None) -> dict:
        deps = {
            EntityType.GRAPH: [instance.graph_id],
            EntityType.VENV: python_code_venv_ids(
                instance.pre_python_code, instance.post_python_code, org_id=org_id
            ),
        }
        llm_config_ids = {instance.default_llm_config_id, instance.fallback_llm_config_id}
        # Only an org-scoped export carries the default the node runs on.
        if org_id is not None:
            llm_config_ids.add(
                ClassificationDecisionTableNodeStrategy._carried_default_id(instance)
            )
        llm_config_ids |= set(
            ClassificationDecisionTablePrompt.objects.filter(cdt_node=instance).values_list(
                "llm_config_id", flat=True
            )
        )
        llm_config_ids.discard(None)
        if llm_config_ids:
            deps[EntityType.LLM_CONFIG] = list(llm_config_ids)
        decision_config_ids = set(
            ClassificationDecisionTablePrompt.objects.filter(cdt_node=instance).values_list(
                "decision_config_id", flat=True
            )
        )
        decision_config_ids.discard(None)
        if decision_config_ids:
            deps[EntityType.DECISION_CONFIG] = list(decision_config_ids)
        return deps

    def export_entity(self, instance: ClassificationDecisionTableNode) -> dict:
        return self.serializer_class(instance).data

    def export_entity_org_scoped(
        self, instance: ClassificationDecisionTableNode, org_id: int
    ) -> dict:
        """Export the node with the default config it runs on, for another organization.

        See `tables.import_export.default_model_choices`.
        """
        data = self.export_entity(instance)
        carried_id = self._carried_default_id(instance)
        if carried_id is not None:
            data[SOURCE_DEFAULT_LLM_CONFIG_KEY] = carried_id
        return data

    @staticmethod
    def _carried_default_id(instance: ClassificationDecisionTableNode) -> int | None:
        # Checked here as well, so a node off the default never loads its graph.
        if not instance.use_default_llm_config:
            return None
        return source_default_llm_config_id(instance, org_id=instance.graph.org_id)

    def create_entity(
        self, data: dict, id_mapper: IDMapper, **kwargs
    ) -> ClassificationDecisionTableNode:
        graph_id = id_mapper.get_or_none(EntityType.GRAPH, data.pop("graph", None))
        condition_groups_data = data.pop("condition_groups", [])
        sections_data = data.pop("sections", [])
        prompt_configs_data = data.pop("prompt_configs", [])

        # The import file is untrusted. PythonCode rows carry no org, so a raw id from
        # the file could bind this node to a built-in tool's or another organization's
        # code, which a later node PATCH would then rewrite in place. The node only
        # ever gets code created here from the file's code body.
        data.pop("pre_python_code_id", None)
        data.pop("post_python_code_id", None)
        pre_python_code = self._create_python_code(data, "pre_python_code", id_mapper)
        post_python_code = self._create_python_code(data, "post_python_code", id_mapper)

        old_llm_config_id = data.pop("default_llm_config", None)
        data["default_llm_config"] = id_mapper.get_or_none(EntityType.LLM_CONFIG, old_llm_config_id)
        old_fallback_llm_config_id = data.pop("fallback_llm_config", None)
        data["fallback_llm_config"] = id_mapper.get_or_none(
            EntityType.LLM_CONFIG, old_fallback_llm_config_id
        )

        serializer = self.serializer_class(data={**data, "graph": graph_id})
        serializer.is_valid(raise_exception=True)
        # The file is untrusted: a node that uses the organization default keeps no own
        # Default LLM, so the check constraint can never fail the import.
        own_default_llm_config = (
            {"default_llm_config": None}
            if serializer.validated_data.get("use_default_llm_config")
            else {}
        )
        node = serializer.save(
            created_by=resolve_author(kwargs.get("user")),
            node_number=kwargs.get("node_number"),
            pre_python_code=pre_python_code,
            post_python_code=post_python_code,
            **own_default_llm_config,
        )

        keepable_section_ids = (
            self._free_section_ids(section.get("id") for section in sections_data)
            if kwargs.get("keep_client_given_ids")
            else set()
        )
        section_id_mapping = {}
        for s in sections_data:
            old_section_id = s.get("id")
            new_section = ClassificationConditionGroupSection.objects.create(
                id=old_section_id if old_section_id in keepable_section_ids else uuid.uuid4(),
                classification_decision_table_node=node,
                name=s.get("name", ""),
                metadata=s.get("metadata", {}),
            )
            if old_section_id is not None:
                section_id_mapping[str(old_section_id)] = new_section.id

        prompt_id_mapping = {}
        for pc in prompt_configs_data:
            old_id = pc.get("id")
            kind = pc.get("kind", LLM_PROMPT_KIND)
            if kind not in (LLM_PROMPT_KIND, DECISION_PROMPT_KIND):
                raise serializers.ValidationError({"kind": f"Unknown prompt kind '{kind}'."})
            # The file is untrusted: the other kind's config is dropped so the
            # database check constraint can never fail the import.
            llm_config_id = decision_config_id = None
            if kind == DECISION_PROMPT_KIND:
                decision_config_id = id_mapper.get_or_none(
                    EntityType.DECISION_CONFIG, pc.get("decision_config")
                )
            else:
                llm_config_id = id_mapper.get_or_none(EntityType.LLM_CONFIG, pc.get("llm_config"))
            prompt = ClassificationDecisionTablePrompt.objects.create(
                cdt_node=node,
                prompt_key=pc["prompt_key"],
                prompt_text=pc.get("prompt_text", ""),
                llm_config_id=llm_config_id,
                kind=kind,
                decision_config_id=decision_config_id,
                questions=self._validated(
                    validate_decision_questions, pc.get("questions", {}), "questions"
                ),
                input_map=self._validated(validate_input_map, pc.get("input_map", {}), "input_map"),
                output_schema=pc.get("output_schema", {}),
                result_variable=pc.get("result_variable", "prompt_result"),
                variable_mappings=pc.get("variable_mappings", {}),
            )
            if old_id is not None:
                prompt_id_mapping[old_id] = prompt.id

        for group_data in condition_groups_data:
            group_data["classification_decision_table_node_id"] = node.id
            old_prompt_id = group_data.get("prompt")
            if old_prompt_id is not None:
                group_data["prompt"] = prompt_id_mapping.get(old_prompt_id)
            old_section_id = group_data.get("section")
            group_data["section"] = (
                section_id_mapping.get(str(old_section_id)) if old_section_id is not None else None
            )
            group_serializer = ClassificationConditionGroupImportSerializer(data=group_data)
            group_serializer.is_valid(raise_exception=True)
            group_serializer.save()

        return node

    @staticmethod
    def _free_section_ids(section_ids) -> set:
        """The section ids among these, as the data writes them, that are valid and no row holds.

        Binned rows count: a section of a node in the recycle bin keeps its id. An id the
        data carries twice is kept for none of them. One query.
        """
        valid: dict[uuid.UUID, str] = {}
        repeated = set()
        for section_id in section_ids:
            try:
                parsed = uuid.UUID(str(section_id))
            except ValueError:
                continue
            if parsed in valid:
                repeated.add(parsed)
            valid[parsed] = section_id
        taken = set(
            ClassificationConditionGroupSection.all_objects.filter(pk__in=valid).values_list(
                "pk", flat=True
            )
        )
        return {
            written
            for parsed, written in valid.items()
            if parsed not in taken and parsed not in repeated
        }

    @staticmethod
    def _validated(validator, value, field: str):
        try:
            return validator(value)
        except serializers.ValidationError as error:
            raise serializers.ValidationError({field: error.detail}) from error

    def _create_python_code(self, data: dict, field: str, id_mapper: IDMapper) -> PythonCode | None:
        """Pop the node's code object `field` from `data` and save it, bound to its secrets."""
        python_code_data = data.pop(field, None)
        if not python_code_data:
            return None
        return create_imported_python_code(
            python_code_data,
            id_mapper,
            owner=SecretBindingOwner(
                entity_type=self.entity_type.value, name=data.get("node_name"), field=field
            ),
        )
