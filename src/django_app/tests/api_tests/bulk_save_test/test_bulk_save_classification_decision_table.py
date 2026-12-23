import uuid

import pytest
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from ai_models.models import DefaultModels
from rbac.models import Organization
from tables.models.graph_models import (
    ClassificationConditionGroup,
    ClassificationConditionGroupSection,
    ClassificationDecisionTableNode,
    ClassificationDecisionTablePrompt,
    Graph,
)
from tests.error_envelope import details_by_attr, error_codes
from tests.fixtures import *  # noqa: F401,F403


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _save_url(graph_id: int) -> str:
    return reverse("graphs-save-flow", args=[graph_id])


def _cdt_list_url() -> str:
    return reverse("classificationdecisiontablenode-list")


def _make_cdt_node_payload(graph_id, group_name, *, temp_id=None):
    node = {
        "graph": graph_id,
        "node_name": "cdt_test_node",
        "condition_groups": [
            {
                "group_name": group_name,
                "order": 0,
            }
        ],
    }

    if temp_id is not None:
        node["temp_id"] = temp_id

    return node


# ---------------------------------------------------------------------------
# A blank group_name is refused on both write paths
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    "write_path, group_name",
    [("bulk", None), ("bulk", "   "), ("per-node", "   ")],
)
def test_blank_group_name_rejected(auth_client, graph, write_path, group_name):
    if write_path == "bulk":
        payload = {
            "save_version": graph.save_version,
            "classification_decision_table_node_list": [
                _make_cdt_node_payload(graph.id, group_name=group_name),
            ],
        }
        resp = auth_client.post(_save_url(graph.id), payload, format="json")
    else:
        resp = auth_client.post(
            _cdt_list_url(),
            _make_cdt_node_payload(graph.id, group_name=group_name),
            format="json",
        )

    assert resp.status_code == status.HTTP_400_BAD_REQUEST, resp.content
    assert "group_name" in str(resp.content)
    assert not ClassificationDecisionTableNode.objects.filter(graph=graph).exists()


# ---------------------------------------------------------------------------
# Condition group metadata survives an update, on both write paths
# ---------------------------------------------------------------------------


def _cdt_detail_url(node_id: int) -> str:
    return reverse("classificationdecisiontablenode-detail", args=[node_id])


def _bulk_save(client, graph, node: dict):
    graph.refresh_from_db()
    payload = {
        "save_version": graph.save_version,
        "classification_decision_table_node_list": [node],
    }
    return client.post(_save_url(graph.id), payload, format="json")


@pytest.mark.django_db
def test_per_node_update_writes_condition_group_metadata(auth_client, graph):
    create_resp = auth_client.post(
        _cdt_list_url(),
        {
            "graph": graph.id,
            "node_name": "cdt_metadata",
            "condition_groups": [{"group_name": "g1", "order": 0, "metadata": {"color": "red"}}],
        },
        format="json",
    )
    assert create_resp.status_code == status.HTTP_201_CREATED, create_resp.content
    node_id = create_resp.data["id"]

    update_resp = auth_client.patch(
        _cdt_detail_url(node_id),
        {"condition_groups": [{"group_name": "g1", "order": 0, "metadata": {"color": "blue"}}]},
        format="json",
    )

    assert update_resp.status_code == status.HTTP_200_OK, update_resp.content
    group = ClassificationConditionGroup.objects.get(classification_decision_table_node_id=node_id)
    assert group.metadata == {"color": "blue"}


@pytest.mark.django_db
def test_bulk_save_update_writes_condition_group_metadata(auth_client, graph):
    node = {"graph": graph.id, "node_name": "cdt_metadata_bulk"}
    create_resp = _bulk_save(
        auth_client,
        graph,
        {
            **node,
            "condition_groups": [{"group_name": "g1", "order": 0, "metadata": {"color": "red"}}],
        },
    )
    assert create_resp.status_code == status.HTTP_200_OK, create_resp.content
    cdt = ClassificationDecisionTableNode.objects.get(graph=graph)
    group_id = ClassificationConditionGroup.objects.get(classification_decision_table_node=cdt).id

    update_resp = _bulk_save(
        auth_client,
        graph,
        {
            **node,
            "id": cdt.id,
            "condition_groups": [{"group_name": "g1", "order": 0, "metadata": {"color": "blue"}}],
        },
    )

    assert update_resp.status_code == status.HTTP_200_OK, update_resp.content
    group = ClassificationConditionGroup.objects.get(classification_decision_table_node=cdt)
    assert group.id == group_id
    assert group.metadata == {"color": "blue"}


# ---------------------------------------------------------------------------
# Condition group prompt resolution — bulk save matches the single-node path
# ---------------------------------------------------------------------------


@pytest.fixture
def cdt_with_prompted_group(graph):
    node = ClassificationDecisionTableNode.objects.create(graph=graph, node_name="cdt_prompt")
    prompt = ClassificationDecisionTablePrompt.objects.create(cdt_node=node, prompt_key="p1")
    ClassificationConditionGroup.objects.create(
        classification_decision_table_node=node,
        group_name="g1",
        order=0,
        prompt=prompt,
    )
    return node, prompt


@pytest.mark.django_db
@pytest.mark.parametrize(
    "prompt_key",
    # The flow editor sends a null key when a group's prompt is cleared, and keeps a stale
    # key with a null numeric id after the prompt is deleted or renamed.
    [None, "deleted-prompt"],
    ids=["cleared", "unknown-key"],
)
def test_bulk_save_group_without_resolvable_prompt_unlinks_it(
    auth_client, graph, cdt_with_prompted_group, prompt_key
):
    node, _ = cdt_with_prompted_group

    resp = _bulk_save(
        auth_client,
        graph,
        {
            "id": node.id,
            "graph": graph.id,
            "node_name": node.node_name,
            "condition_groups": [
                {"group_name": "g1", "order": 0, "prompt_key": prompt_key, "prompt": None}
            ],
        },
    )

    assert resp.status_code == status.HTTP_200_OK, resp.content
    group = ClassificationConditionGroup.objects.get(classification_decision_table_node=node)
    assert group.prompt_id is None


def _assert_item_rejected_and_rolled_back(resp, graph, version_before, node, *, index):
    assert resp.status_code == status.HTTP_400_BAD_REQUEST, resp.content
    # Only the item at `index` is named: `classification_decision_table_node_list.<index>[.<field>]`.
    rejected_items = {
        attr.split(".")[1]
        for attr in details_by_attr(resp.data)
        if attr and attr.startswith("classification_decision_table_node_list.")
    }
    assert rejected_items == {str(index)}, resp.data
    # The whole save rolls back: the node, its group and the version are untouched.
    node.refresh_from_db()
    assert node.node_name == "cdt_prompt"
    assert not ClassificationDecisionTableNode.objects.filter(node_name="cdt_new").exists()
    graph.refresh_from_db()
    assert graph.save_version == version_before


@pytest.mark.django_db
def test_bulk_save_unknown_group_prompt_id_rejected(auth_client, graph, cdt_with_prompted_group):
    node, prompt = cdt_with_prompted_group
    other_node = ClassificationDecisionTableNode.objects.create(graph=graph, node_name="cdt_other")
    foreign_prompt = ClassificationDecisionTablePrompt.objects.create(
        cdt_node=other_node, prompt_key="p_other"
    )
    graph.refresh_from_db()
    version_before = graph.save_version

    resp = auth_client.post(
        _save_url(graph.id),
        {
            "save_version": version_before,
            "classification_decision_table_node_list": [
                {"graph": graph.id, "node_name": "cdt_new"},
                {
                    "id": node.id,
                    "graph": graph.id,
                    "node_name": "renamed",
                    "condition_groups": [
                        {"group_name": "g1", "order": 0, "prompt": foreign_prompt.id}
                    ],
                },
            ],
        },
        format="json",
    )

    _assert_item_rejected_and_rolled_back(
        resp,
        graph,
        version_before,
        node,
        index=1,
    )
    group = ClassificationConditionGroup.objects.get(classification_decision_table_node=node)
    assert group.prompt_id == prompt.id
    assert not ClassificationConditionGroup.objects.filter(prompt=foreign_prompt).exists()


@pytest.mark.django_db
def test_bulk_save_unknown_group_section_rejected_per_item(
    auth_client, graph, cdt_with_prompted_group
):
    node, _ = cdt_with_prompted_group
    graph.refresh_from_db()
    version_before = graph.save_version
    missing_section_id = "00000000-0000-0000-0000-000000000001"

    resp = auth_client.post(
        _save_url(graph.id),
        {
            "save_version": version_before,
            "classification_decision_table_node_list": [
                {"graph": graph.id, "node_name": "cdt_new"},
                {
                    "id": node.id,
                    "graph": graph.id,
                    "node_name": "renamed",
                    "condition_groups": [
                        {"group_name": "g1", "order": 0, "section": missing_section_id}
                    ],
                },
            ],
        },
        format="json",
    )

    _assert_item_rejected_and_rolled_back(
        resp,
        graph,
        version_before,
        node,
        index=1,
    )
    group = ClassificationConditionGroup.objects.get(classification_decision_table_node=node)
    assert group.section_id is None


@pytest.mark.django_db
def test_per_node_group_prompt_key_wins_over_stale_prompt_id(
    auth_client, graph, cdt_with_prompted_group
):
    node, prompt = cdt_with_prompted_group
    stale_prompt_id = prompt.id + 1_000_000

    resp = auth_client.patch(
        _cdt_detail_url(node.id),
        {
            "condition_groups": [
                {"group_name": "g1", "order": 0, "prompt_key": "p1", "prompt": stale_prompt_id}
            ]
        },
        format="json",
    )

    assert resp.status_code == status.HTTP_200_OK, resp.content
    group = ClassificationConditionGroup.objects.get(classification_decision_table_node=node)
    assert group.prompt_id == prompt.id


def _post_rename_with(client, graph, version_before, node, **node_fields):
    """Bulk save a new node plus an update of `node`; the update carries `node_fields`."""
    return client.post(
        _save_url(graph.id),
        {
            "save_version": version_before,
            "classification_decision_table_node_list": [
                {"graph": graph.id, "node_name": "cdt_new"},
                {"id": node.id, "graph": graph.id, "node_name": "renamed", **node_fields},
            ],
        },
        format="json",
    )


@pytest.mark.django_db
def test_bulk_save_writes_the_validated_group_values(auth_client, graph, cdt_with_prompted_group):
    node, prompt = cdt_with_prompted_group
    group_id = ClassificationConditionGroup.objects.get(classification_decision_table_node=node).id

    # Accepted by the group serializer, but not by the model fields as sent: they must be
    # written in their validated form, the same as the single-node path writes them.
    resp = _bulk_save(
        auth_client,
        graph,
        {
            "id": node.id,
            "graph": graph.id,
            "node_name": node.node_name,
            "condition_groups": [
                {
                    "group_name": "  g1  ",
                    "order": "3.0",
                    "dock_visible": "yes",
                    "continue_flag": "on",
                    "prompt_key": "p1",
                }
            ],
        },
    )

    assert resp.status_code == status.HTTP_200_OK, resp.content
    group = ClassificationConditionGroup.objects.get(classification_decision_table_node=node)
    assert (group.id, group.group_name, group.order) == (group_id, "g1", 3)
    assert (group.dock_visible, group.continue_flag, group.prompt_id) == (True, True, prompt.id)


# ---------------------------------------------------------------------------
# A section id owned by another node is a conflict even when that section is
# soft-deleted: its id still occupies the primary key.
# ---------------------------------------------------------------------------


@pytest.fixture
def foreign_section(other_org) -> ClassificationConditionGroupSection:
    foreign_graph = Graph.objects.create(name="foreign_graph", org=other_org)
    foreign_node = ClassificationDecisionTableNode.objects.create(
        graph=foreign_graph, node_name="foreign_cdt"
    )
    return ClassificationConditionGroupSection.objects.create(
        id=uuid.uuid4(), classification_decision_table_node=foreign_node, name="foreign"
    )


@pytest.fixture
def soft_deleted_foreign_section(foreign_section) -> ClassificationConditionGroupSection:
    ClassificationConditionGroupSection.all_objects.filter(pk=foreign_section.pk).update(
        active=False, soft_deleted_at=timezone.now()
    )
    return foreign_section


def _assert_foreign_section_untouched(section, *, active=False) -> None:
    stored = ClassificationConditionGroupSection.all_objects.get(pk=section.pk)
    assert (stored.classification_decision_table_node_id, stored.name, stored.active) == (
        section.classification_decision_table_node_id,
        "foreign",
        active,
    )


@pytest.mark.django_db
def test_bulk_save_soft_deleted_section_of_another_node_rejected_per_item(
    auth_client, graph, cdt_with_prompted_group, soft_deleted_foreign_section
):
    node, _ = cdt_with_prompted_group
    graph.refresh_from_db()
    version_before = graph.save_version
    section_id = str(soft_deleted_foreign_section.id)

    resp = _post_rename_with(
        auth_client,
        graph,
        version_before,
        node,
        sections=[{"id": section_id, "name": "taken"}],
    )

    _assert_item_rejected_and_rolled_back(
        resp,
        graph,
        version_before,
        node,
        index=1,
    )
    _assert_foreign_section_untouched(soft_deleted_foreign_section)


@pytest.mark.django_db
def test_per_node_post_soft_deleted_section_of_another_node_rejected(
    auth_client, graph, soft_deleted_foreign_section
):
    section_id = str(soft_deleted_foreign_section.id)

    resp = auth_client.post(
        _cdt_list_url(),
        {
            "graph": graph.id,
            "node_name": "cdt_section_conflict",
            "sections": [{"id": section_id, "name": "taken"}],
        },
        format="json",
    )

    assert resp.status_code == status.HTTP_400_BAD_REQUEST, resp.content
    assert error_codes(resp.json()) == ["section_id_conflict"]
    assert not ClassificationDecisionTableNode.objects.filter(
        node_name="cdt_section_conflict"
    ).exists()
    _assert_foreign_section_untouched(soft_deleted_foreign_section)


# ---------------------------------------------------------------------------
# Node fallback LLM config travels through bulk save
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_bulk_save_writes_and_clears_the_fallback_llm_config(auth_client, graph, llm_config):
    node = _make_cdt_node_payload(graph.id, group_name="row")
    node["fallback_llm_config"] = llm_config.id

    create_resp = _bulk_save(auth_client, graph, node)

    assert create_resp.status_code == status.HTTP_200_OK, create_resp.content
    [saved] = create_resp.data["classification_decision_table_node_list"]
    assert saved["fallback_llm_config"] == llm_config.id
    stored = ClassificationDecisionTableNode.objects.get(id=saved["id"])
    assert stored.fallback_llm_config_id == llm_config.id

    clear_resp = _bulk_save(
        auth_client,
        graph,
        {
            "id": stored.id,
            "graph": graph.id,
            "node_name": stored.node_name,
            "fallback_llm_config": None,
        },
    )

    assert clear_resp.status_code == status.HTTP_200_OK, clear_resp.content
    stored.refresh_from_db()
    assert stored.fallback_llm_config_id is None


# ---------------------------------------------------------------------------
# The node's Default LLM: its own config or the organization default
# ---------------------------------------------------------------------------


def _cdt_default(org, config):
    DefaultModels.objects.create(org=org, cdt_llm_config=config)


def _agent_default_only(org, config):
    DefaultModels.objects.create(org=org, agent_llm_config=config)


def _another_org_cdt_default(org, config):
    DefaultModels.objects.create(
        org=Organization.objects.create(name="cdt-default-other-org"), cdt_llm_config=config
    )


@pytest.mark.parametrize(
    "defaults, node_fields, expected",
    [
        (_cdt_default, {}, (True, None)),
        (None, {}, (False, None)),
        (_agent_default_only, {}, (False, None)),
        (_another_org_cdt_default, {}, (False, None)),
        # An explicit null is a choice: the node has no Default LLM.
        (_cdt_default, {"default_llm_config": None}, (False, None)),
    ],
    ids=[
        "org-default-and-nothing-chosen",
        "no-default",
        "only-the-agent-default",
        "only-another-org-has-a-default",
        "explicit-null-config",
    ],
)
@pytest.mark.django_db
def test_bulk_save_new_node_uses_the_org_default_when_it_chooses_nothing(
    auth_client, graph, llm_config, defaults, node_fields, expected
):
    if defaults is not None:
        defaults(graph.org, llm_config)

    resp = _bulk_save(
        auth_client, graph, {**_make_cdt_node_payload(graph.id, group_name="row"), **node_fields}
    )

    assert resp.status_code == status.HTTP_200_OK, resp.content
    [saved] = resp.data["classification_decision_table_node_list"]
    assert (saved["use_default_llm_config"], saved["default_llm_config"]) == expected
    stored = ClassificationDecisionTableNode.objects.get(id=saved["id"])
    assert (stored.use_default_llm_config, stored.default_llm_config_id) == expected


@pytest.mark.parametrize(
    "defaults",
    [None, _agent_default_only, _another_org_cdt_default],
    ids=["no-default", "only-the-agent-default", "only-another-org-has-a-default"],
)
@pytest.mark.django_db
def test_bulk_save_choosing_the_org_default_without_one_is_rejected(
    auth_client, graph, llm_config, defaults
):
    if defaults is not None:
        defaults(graph.org, llm_config)
    version_before = graph.save_version

    resp = _bulk_save(
        auth_client,
        graph,
        {**_make_cdt_node_payload(graph.id, group_name="row"), "use_default_llm_config": True},
    )

    assert resp.status_code == status.HTTP_400_BAD_REQUEST, resp.content
    assert "Your organization has no default model for this." in str(resp.content, "utf-8")
    assert not ClassificationDecisionTableNode.objects.filter(graph=graph).exists()
    graph.refresh_from_db()
    assert graph.save_version == version_before


# ---------------------------------------------------------------------------
# Malformed sections are a 400 naming the section, never a 500
# ---------------------------------------------------------------------------

SECTION_ID = "5ec70000-0000-4000-8000-000000000001"
SECTIONS_ATTR = "classification_decision_table_node_list.0.sections"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "sections, attr_suffix",
    [
        ([{"name": "s"}], ".0.id"),
        ([{"id": "not-a-uuid", "name": "s"}], ".0.id"),
        ([{"id": 7, "name": "s"}], ".0.id"),
        (["s"], ".0"),
        ([{"id": SECTION_ID, "name": None}], ".0.name"),
        ([{"id": SECTION_ID, "name": "n" * 256}], ".0.name"),
        ([{"id": SECTION_ID, "name": "s", "metadata": None}], ".0.metadata"),
        ({"id": SECTION_ID, "name": "s"}, ""),
        ([{"id": SECTION_ID, "name": "ok"}, {"name": "no id"}], ".1.id"),
        ([{"id": SECTION_ID, "name": "first"}, {"id": SECTION_ID, "name": "second"}], ""),
    ],
    ids=[
        "no-id",
        "id-not-a-uuid",
        "integer-id",
        "string-section",
        "null-name",
        "name-too-long",
        "null-metadata",
        "sections-not-a-list",
        "bad-section-after-a-good-one",
        "two-sections-with-one-id",
    ],
)
def test_bulk_save_malformed_section_is_rejected_at_its_own_path(
    auth_client, graph, sections, attr_suffix
):
    graph.refresh_from_db()
    version_before = graph.save_version

    resp = _bulk_save(
        auth_client, graph, {**_make_cdt_node_payload(graph.id, "g"), "sections": sections}
    )

    assert resp.status_code == status.HTTP_400_BAD_REQUEST, resp.content
    assert SECTIONS_ATTR + attr_suffix in details_by_attr(resp.json()), resp.json()
    assert not ClassificationDecisionTableNode.objects.filter(graph=graph).exists()
    assert not ClassificationConditionGroupSection.objects.exists()
    graph.refresh_from_db()
    assert graph.save_version == version_before


@pytest.fixture
def cdt_with_section(graph):
    node = ClassificationDecisionTableNode.objects.create(graph=graph, node_name="cdt_sections")
    section = ClassificationConditionGroupSection.objects.create(
        id=SECTION_ID, classification_decision_table_node=node, name="before"
    )
    return node, section


def _resave(client, graph, node, **fields):
    return _bulk_save(
        client, graph, {"id": node.id, "graph": graph.id, "node_name": node.node_name, **fields}
    )


@pytest.mark.django_db
def test_bulk_save_resaving_existing_section_updates_it(auth_client, graph, cdt_with_section):
    node, section = cdt_with_section

    resp = _resave(
        auth_client, graph, node, sections=[{"id": SECTION_ID, "name": "after", "metadata": {}}]
    )

    assert resp.status_code == status.HTTP_200_OK, resp.content
    section.refresh_from_db()
    assert section.name == "after"
    assert node.sections.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    "fields, expected_count",
    [({}, 1), ({"sections": []}, 0)],
    ids=["omitted-keeps-sections", "empty-list-removes-them"],
)
def test_bulk_save_omitted_or_empty_sections(
    auth_client, graph, cdt_with_section, fields, expected_count
):
    node, _ = cdt_with_section

    resp = _resave(auth_client, graph, node, **fields)

    assert resp.status_code == status.HTTP_200_OK, resp.content
    assert node.sections.count() == expected_count


@pytest.mark.django_db
def test_bulk_save_uppercase_section_id_links_the_group(auth_client, graph):
    upper_id = SECTION_ID.upper()

    resp = _bulk_save(
        auth_client,
        graph,
        {
            **_make_cdt_node_payload(graph.id, "g"),
            "sections": [{"id": upper_id, "name": "s"}],
            "condition_groups": [{"group_name": "g", "order": 0, "section": upper_id}],
        },
    )

    assert resp.status_code == status.HTTP_200_OK, resp.content
    group = ClassificationConditionGroup.objects.get(
        classification_decision_table_node__graph=graph
    )
    assert str(group.section_id) == SECTION_ID


# ---------------------------------------------------------------------------
# Sections on the single-node path: upserted by id, like in a bulk save
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["patch", "put"])
def test_per_node_resending_a_stored_section_updates_it(
    auth_client, graph, cdt_with_section, method
):
    node, _ = cdt_with_section

    resp = getattr(auth_client, method)(
        _cdt_detail_url(node.id),
        {
            "graph": graph.id,
            "node_name": node.node_name,
            "sections": [{"id": SECTION_ID, "name": "after"}],
        },
        format="json",
    )

    assert resp.status_code == status.HTTP_200_OK, resp.content
    [stored] = node.sections.all()
    assert (str(stored.id), stored.name) == (SECTION_ID, "after")


@pytest.mark.django_db
def test_per_node_patch_section_of_another_node_rejected(
    auth_client, cdt_with_section, foreign_section
):
    node, _ = cdt_with_section

    resp = auth_client.patch(
        _cdt_detail_url(node.id),
        {"sections": [{"id": str(foreign_section.id), "name": "taken"}]},
        format="json",
    )

    assert resp.status_code == status.HTTP_400_BAD_REQUEST, resp.content
    _assert_foreign_section_untouched(foreign_section, active=True)
    [stored] = node.sections.all()
    assert (str(stored.id), stored.name) == (SECTION_ID, "before")


# Not stored on `cdt_with_section`: a save that got through would replace its section.
NEW_SECTION_ID = "5ec70000-0000-4000-8000-000000000002"

sections_without_distinct_ids = pytest.mark.parametrize(
    "sections",
    [
        [{"id": NEW_SECTION_ID, "name": "first"}, {"id": NEW_SECTION_ID, "name": "second"}],
        [{"name": "no id"}],
    ],
    ids=["two-sections-with-one-id", "no-id"],
)


@pytest.mark.django_db
@sections_without_distinct_ids
def test_per_node_post_sections_without_distinct_ids_rejected(auth_client, graph, sections):
    resp = auth_client.post(
        _cdt_list_url(),
        {"graph": graph.id, "node_name": "cdt_sections", "sections": sections},
        format="json",
    )

    assert resp.status_code == status.HTTP_400_BAD_REQUEST, resp.content
    assert "sections" in details_by_attr(resp.json()), resp.json()
    assert not ClassificationDecisionTableNode.objects.filter(graph=graph).exists()
    assert not ClassificationConditionGroupSection.objects.exists()


@pytest.mark.django_db
@sections_without_distinct_ids
def test_per_node_patch_sections_without_distinct_ids_keeps_the_stored_ones(
    auth_client, graph, cdt_with_section, sections
):
    node, _ = cdt_with_section

    resp = auth_client.patch(
        _cdt_detail_url(node.id), {"node_name": "renamed", "sections": sections}, format="json"
    )

    assert resp.status_code == status.HTTP_400_BAD_REQUEST, resp.content
    assert "sections" in details_by_attr(resp.json()), resp.json()
    [stored] = node.sections.all()
    assert (str(stored.id), stored.name) == (SECTION_ID, "before")
    node.refresh_from_db()
    assert node.node_name == "cdt_sections"


# ---------------------------------------------------------------------------
# Condition groups are upserted by route code, so one payload may not repeat a code
# ---------------------------------------------------------------------------

both_write_paths = pytest.mark.parametrize(
    "write_path, groups_attr",
    [
        ("bulk", "classification_decision_table_node_list.0.condition_groups"),
        ("per-node", "condition_groups"),
    ],
    ids=["bulk", "per-node"],
)


def _two_groups(route_code):
    return [
        {"group_name": "first", "order": 0, "route_code": route_code},
        {"group_name": "second", "order": 1, "route_code": route_code},
    ]


def _write_groups(client, graph, write_path, groups, *, node=None):
    """Create a node with `groups`, or rename `node` and send it `groups`."""
    data = {"graph": graph.id, "node_name": "written", "condition_groups": groups}
    if write_path == "bulk":
        return _bulk_save(client, graph, data if node is None else {**data, "id": node.id})
    if node is None:
        return client.post(_cdt_list_url(), data, format="json")
    return client.patch(_cdt_detail_url(node.id), data, format="json")


@pytest.mark.django_db
@both_write_paths
def test_repeated_route_code_on_a_new_node_rejected(auth_client, graph, write_path, groups_attr):
    resp = _write_groups(auth_client, graph, write_path, _two_groups("route_a"))

    assert resp.status_code == status.HTTP_400_BAD_REQUEST, resp.content
    assert groups_attr in details_by_attr(resp.json()), resp.json()
    assert not ClassificationDecisionTableNode.objects.filter(graph=graph).exists()
    assert not ClassificationConditionGroup.objects.exists()


@pytest.mark.django_db
@both_write_paths
def test_repeated_stored_route_code_keeps_the_stored_group(
    auth_client, graph, write_path, groups_attr
):
    node = ClassificationDecisionTableNode.objects.create(graph=graph, node_name="cdt_routed")
    group = ClassificationConditionGroup.objects.create(
        classification_decision_table_node=node, group_name="stored", route_code="route_a"
    )

    resp = _write_groups(auth_client, graph, write_path, _two_groups("route_a"), node=node)

    assert resp.status_code == status.HTTP_400_BAD_REQUEST, resp.content
    assert groups_attr in details_by_attr(resp.json()), resp.json()
    [stored] = node.condition_groups.all()
    assert (stored.id, stored.group_name) == (group.id, "stored")
    node.refresh_from_db()
    assert node.node_name == "cdt_routed"


@pytest.mark.django_db
@pytest.mark.parametrize("write_path", ["bulk", "per-node"])
@pytest.mark.parametrize("route_code", [None, ""], ids=["null", "empty"])
def test_groups_without_a_route_code_are_not_a_repeat(auth_client, graph, write_path, route_code):
    resp = _write_groups(auth_client, graph, write_path, _two_groups(route_code))

    assert resp.status_code in (status.HTTP_200_OK, status.HTTP_201_CREATED), resp.content
    names = ClassificationConditionGroup.objects.values_list("group_name", flat=True)
    assert list(names) == ["first", "second"]
