"""Database rules of the storage grant columns and of the temporary account table."""

import pytest
from django.db import IntegrityError, transaction

from storage_credentials.models import TemporaryStorageAccount
from tables.models import Graph, PythonCode, Session
from tables.models.graph_models import (
    AgentNode,
    AudioTranscriptionNode,
    ClassificationDecisionTableNode,
    FileExtractorNode,
    PythonNode,
    TaskNode,
    WebhookTriggerNode,
)

# The flag columns of each model carrying them, by column prefix ("" for a node with one set).
GRANT_PREFIXES = {
    PythonNode: ("",),
    WebhookTriggerNode: ("",),
    ClassificationDecisionTableNode: ("pre_", "post_"),
}
CASES = [
    pytest.param(
        model,
        tuple(f"{prefix}storage_grant_{name}" for name in ("read", "write", "delete")),
        id=f"{model.__name__}-{prefix or 'node'}",
    )
    for model, prefixes in GRANT_PREFIXES.items()
    for prefix in prefixes
]


def _create(model, graph, **flags):
    code = PythonCode.objects.create(code="x", entrypoint="main")
    extra = {
        PythonNode: {"python_code": code},
        WebhookTriggerNode: {"python_code": code, "node_name": "hook"},
    }.get(model, {})
    return model.objects.create(graph=graph, **extra, **flags)


@pytest.fixture
def graph(default_org):
    return Graph.objects.create(name="grant-models", org=default_org)


@pytest.mark.django_db
@pytest.mark.parametrize(("model", "flag_names"), CASES)
def test_a_row_starts_with_every_box_unticked(model, flag_names, graph):
    node = _create(model, graph)

    node.refresh_from_db()
    assert [getattr(node, name) for name in flag_names] == [False] * len(flag_names)


@pytest.mark.django_db
@pytest.mark.parametrize(("model", "flag_names"), CASES)
def test_ticked_boxes_are_stored_as_given(model, flag_names, graph):
    values = (True, False, True)[: len(flag_names)]
    flags = dict(zip(flag_names, values, strict=True))

    node = _create(model, graph, **flags)

    node.refresh_from_db()
    assert [getattr(node, name) for name in flag_names] == list(values)


@pytest.mark.parametrize(
    "model", [AgentNode, TaskNode, FileExtractorNode, AudioTranscriptionNode]
)
def test_agent_task_and_file_nodes_have_no_grant(model):
    assert not [field.name for field in model._meta.fields if "storage_grant" in field.name]


@pytest.mark.django_db
def test_the_two_code_slots_of_a_classification_table_are_independent(graph):
    node = ClassificationDecisionTableNode.objects.create(
        graph=graph,
        pre_storage_grant_read=True,
        pre_storage_grant_write=True,
        pre_storage_grant_delete=True,
    )

    node.refresh_from_db()
    assert node.post_storage_grant_read is False


@pytest.mark.django_db
def test_a_session_may_hold_several_temporary_accounts(default_org):
    graph = Graph.objects.create(name="many-accounts", org=default_org)
    session = Session.objects.create(graph=graph, status=Session.SessionStatus.PENDING)

    TemporaryStorageAccount.objects.create(session=session, access_key="first", shared_actions=["read"])
    TemporaryStorageAccount.objects.create(session=session, access_key="second", shared_actions=[])

    assert TemporaryStorageAccount.objects.filter(session=session).count() == 2


@pytest.mark.django_db
def test_an_account_still_has_exactly_one_owner(default_org):
    with pytest.raises(IntegrityError), transaction.atomic():
        TemporaryStorageAccount.objects.create(access_key="ownerless")

