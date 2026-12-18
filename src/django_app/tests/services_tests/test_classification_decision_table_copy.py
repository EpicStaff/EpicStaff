import uuid

import pytest

from tables.models import SystemOneConfig
from tables.models.graph_models import (
    ClassificationConditionGroup,
    ClassificationConditionGroupSection,
    ClassificationDecisionTableNode,
    ClassificationDecisionTablePrompt,
    Graph,
)
from tables.services.copy_services.graph_copy_service import GraphCopyService


@pytest.mark.django_db
def test_copy_classification_decision_table_node_clones_section_with_new_id(
    default_org,
):
    src = Graph.objects.create(name="src", org=default_org)
    cdt_node = ClassificationDecisionTableNode.objects.create(
        graph=src, node_name="cdt"
    )
    section = ClassificationConditionGroupSection.objects.create(
        id=uuid.uuid4(),
        classification_decision_table_node=cdt_node,
        name="Section A",
        metadata={"color": "red"},
    )
    ClassificationConditionGroup.objects.create(
        classification_decision_table_node=cdt_node,
        group_name="group1",
        order=0,
        section=section,
    )

    new_graph = GraphCopyService().copy(src, org_id=default_org.id).instance

    new_cdt_node = ClassificationDecisionTableNode.objects.get(graph=new_graph)
    new_group = ClassificationConditionGroup.objects.get(
        classification_decision_table_node=new_cdt_node
    )

    assert new_group.section_id is not None
    assert new_group.section_id != section.id

    new_section = new_group.section
    assert new_section.name == section.name
    assert new_section.metadata == section.metadata
    assert new_section.classification_decision_table_node_id == new_cdt_node.id


@pytest.mark.django_db
def test_copy_classification_decision_table_node_remaps_next_node_id(
    default_org,
):
    src = Graph.objects.create(name="src", org=default_org)
    target_node = ClassificationDecisionTableNode.objects.create(
        graph=src, node_name="target"
    )
    cdt_node = ClassificationDecisionTableNode.objects.create(
        graph=src, node_name="cdt"
    )
    cd_group = ClassificationConditionGroup.objects.create(
        classification_decision_table_node=cdt_node,
        group_name="group1",
        order=0,
        next_node_id=target_node.id,
        route_code="route-a",
        metadata={"color": "blue"},
    )

    new_graph = GraphCopyService().copy(src, org_id=default_org.id).instance

    new_cdt_node = ClassificationDecisionTableNode.objects.get(
        graph=new_graph, node_name="cdt"
    )
    new_target_node = ClassificationDecisionTableNode.objects.get(
        graph=new_graph, node_name="target"
    )
    new_group = ClassificationConditionGroup.objects.get(
        classification_decision_table_node=new_cdt_node
    )

    assert new_group.next_node_id is not None
    assert new_group.next_node_id != target_node.id
    assert new_group.next_node_id == new_target_node.id
    assert new_group.route_code == cd_group.route_code
    assert new_group.metadata == cd_group.metadata


@pytest.mark.django_db
def test_copy_keeps_system_one_entries(default_org):
    config = SystemOneConfig.objects.create(
        org=default_org, custom_name="jev", provider="typesafe", model_name="jev-1.14.0"
    )
    src = Graph.objects.create(name="src", org=default_org)
    cdt_node = ClassificationDecisionTableNode.objects.create(graph=src, node_name="cdt")
    questions = {"is_engineering": {"type": "noul", "instructions": "Engineering?"}}
    ClassificationDecisionTablePrompt.objects.create(
        cdt_node=cdt_node,
        prompt_key="company_check",
        kind="system_one",
        system_one_config=config,
        questions=questions,
        input_map={"company": "variables.company"},
    )

    new_graph = GraphCopyService().copy(src, org_id=default_org.id).instance

    new_prompt = ClassificationDecisionTablePrompt.objects.get(cdt_node__graph=new_graph)
    assert new_prompt.cdt_node_id != cdt_node.id
    assert (
        new_prompt.kind,
        new_prompt.system_one_config_id,
        new_prompt.questions,
        new_prompt.input_map,
    ) == ("system_one", config.id, questions, {"company": "variables.company"})
    assert SystemOneConfig.objects.count() == 1


@pytest.mark.parametrize("uses_default", [True, False], ids=["org-default", "own-config"])
@pytest.mark.django_db
def test_copy_keeps_the_choice_of_default_llm(default_org, llm_config, uses_default):
    src = Graph.objects.create(name="src", org=default_org)
    ClassificationDecisionTableNode.objects.create(
        graph=src,
        node_name="cdt",
        use_default_llm_config=uses_default,
        default_llm_config=None if uses_default else llm_config,
    )

    new_graph = GraphCopyService().copy(src, org_id=default_org.id).instance

    copied = ClassificationDecisionTableNode.objects.get(graph=new_graph)
    assert (copied.use_default_llm_config, copied.default_llm_config_id) == (
        (True, None) if uses_default else (False, llm_config.id)
    )
