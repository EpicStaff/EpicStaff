"""What each kind of export job writes into its archive, and which lane runs it.

The runner resolves the job's items again with its creator's current rights, writes the
archive the job's definition describes, and names the download. Light exports go to
their own stream, so a large export never holds them up.
"""

import csv
import io
import json
import uuid
from unittest.mock import patch

import fakeredis
import pytest
from django.utils import timezone

from rbac.models.enums import Permission, ResourceType
from src.shared.redis_streams import (
    TRANSFER_JOB_CONSUMER_GROUP,
    TRANSFER_JOB_LIGHT_CONSUMER_GROUP,
    TRANSFER_JOB_LIGHT_STREAM,
    TRANSFER_JOB_STREAM,
)
from import_export.exceptions import ExportEntitiesNotFoundError
from import_export.enums import EntityType
from tables.models import (
    ClassificationDecisionTableNode,
    Graph,
    GraphSessionMessage,
    PythonCode,
    PythonNode,
    Session,
)
from import_export.models import TransferJob
from import_export.transfer_jobs.consumer import HeavyTransferJobConsumer, LightTransferJobConsumer
from import_export.transfer_jobs.export_definitions import export_definition
from import_export.transfer_jobs.job_service import TransferJobService
from import_export.transfer_jobs.queue import enqueue_transfer_job
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.import_export_tests.test_custom_library_export import custom_venv
from tests.import_export_tests.venv_fakes import (
    LIBRARY_CLIENT,
    SANDBOX_CLIENT,
    FakeLibrarySandbox,
    FakeSandbox,
    upstream_library,
    upstream_wheel,
)
from tests.transfer_job_helpers import run_job
from tools.models import McpTool, PythonCodeTool

pytestmark = pytest.mark.django_db

FLOW_EXPORT_RIGHTS = {
    ResourceType.FLOWS: Permission.READ | Permission.EXPORT,
    ResourceType.TOOLS: Permission.READ | Permission.EXPORT,
}


@pytest.fixture
def exporter(custom_role_user, acme):
    return custom_role_user(acme, "definitions@example.com", FLOW_EXPORT_RIGHTS)


@pytest.fixture
def flow(acme):
    return Graph.objects.create(name="Support Flow", metadata={"nodes": [], "edges": []}, org=acme)


@pytest.fixture(autouse=True)
def no_queue(monkeypatch):
    # Jobs are run by hand here; the lane tests enqueue explicitly.
    from import_export.transfer_jobs import job_service

    monkeypatch.setattr(job_service, "enqueue_transfer_job", lambda job: None)


def _start(user, org, main_entity, **validated_data) -> TransferJob:
    return TransferJobService().start_export(
        user=user,
        org_id=org.id,
        definition=export_definition(main_entity),
        validated_data=validated_data,
    )


def _session(flow, *, outputs: list[str]) -> Session:
    session = Session.objects.create(graph=flow, status=Session.SessionStatus.END, variables={})
    for order, output in enumerate(outputs):
        GraphSessionMessage.objects.create(
            session=session,
            created_at=timezone.now(),
            name="python_node",
            execution_order=order,
            node_type="PythonNode",
            message_data={"message_type": "finish", "output": output},
            uuid=uuid.uuid4(),
        )
    return session


# --- tools ----------------------------------------------------------------------------------


def test_a_built_in_tool_export_completes_for_any_org(exporter, acme):
    tool = PythonCodeTool.objects.create(
        name="Web Search",
        description="",
        python_code=PythonCode.objects.create(code="def main(): return 1", entrypoint="main"),
        org=None,
        built_in=True,
    )
    job = _start(exporter, acme, TransferJob.MainEntity.PYTHON_CODE_TOOL, ids=[tool.id])

    exported = run_job(job.id)

    assert exported.job.status == TransferJob.Status.COMPLETED, exported.job.error
    assert set(exported.members) == {"export.json"}
    assert [entry["name"] for entry in exported.envelope[EntityType.PYTHON_CODE_TOOL]] == [
        "Web Search"
    ]


@pytest.mark.parametrize("deleted_kind", ["python", "mcp"])
def test_a_tool_deleted_after_a_mixed_export_started_fails_the_job(exporter, acme, deleted_kind):
    tools = {
        "python": PythonCodeTool.objects.create(
            name="Lookup",
            description="",
            python_code=PythonCode.objects.create(code="def main(): return 1", entrypoint="main"),
            org=acme,
        ),
        "mcp": McpTool.objects.create(
            name="Search", transport="https://example.com/mcp", tool_name="search", org=acme
        ),
    }
    job = _start(
        exporter,
        acme,
        TransferJob.MainEntity.TOOLS,
        python_code_tools=[tools["python"].id],
        mcp_tools=[tools["mcp"].id],
    )
    tools[deleted_kind].delete()

    exported = run_job(job.id)

    assert (exported.job.status, exported.job.error["code"]) == (
        TransferJob.Status.FAILED,
        "not_found",
    )


# --- sessions -------------------------------------------------------------------------------


def test_a_json_session_export_holds_sessions_json_only(exporter, acme, flow):
    first = _session(flow, outputs=["hello"])
    second = _session(flow, outputs=["world"])
    job = _start(
        exporter,
        acme,
        TransferJob.MainEntity.SESSION,
        ids=[first.id, second.id],
        export_format="json",
    )

    exported = run_job(job.id)

    assert exported.job.status == TransferJob.Status.COMPLETED, exported.job.error
    assert set(exported.members) == {"sessions.json"}
    sessions = json.loads(exported.members["sessions.json"])[EntityType.SESSION]
    assert {entry["session"]["id"] for entry in sessions} == {first.id, second.id}


def test_a_session_of_a_flow_binned_after_the_export_started_fails_the_job(exporter, acme, flow):
    session = _session(flow, outputs=["x"])
    job = _start(
        exporter, acme, TransferJob.MainEntity.SESSION, ids=[session.id], export_format="json"
    )
    flow.delete()  # into the recycle bin

    exported = run_job(job.id)

    assert (exported.job.status, exported.job.error["code"]) == (
        TransferJob.Status.FAILED,
        "not_found",
    )


# --- classification decision tables --------------------------------------------------------


def test_a_json_decision_table_export_holds_the_partial_export(exporter, acme, flow):
    node = ClassificationDecisionTableNode.objects.create(graph=flow, node_name="Router")
    job = _start(
        exporter,
        acme,
        TransferJob.MainEntity.CLASSIFICATION_DECISION_TABLE_NODE,
        ids=[node.id],
        export_format="json",
    )

    exported = run_job(job.id)

    assert exported.job.status == TransferJob.Status.COMPLETED, exported.job.error
    assert set(exported.members) == {"export.json"}
    entries = exported.envelope[EntityType.CLASSIFICATION_DECISION_TABLE_NODE]
    assert [entry["node_name"] for entry in entries] == ["Router"]


def test_a_csv_decision_table_export_holds_the_readable_csv(exporter, acme, flow):
    node = ClassificationDecisionTableNode.objects.create(graph=flow, node_name="Router")
    job = _start(
        exporter,
        acme,
        TransferJob.MainEntity.CLASSIFICATION_DECISION_TABLE_NODE,
        ids=[node.id],
        export_format="csv",
    )

    exported = run_job(job.id)

    assert exported.job.status == TransferJob.Status.COMPLETED, exported.job.error
    [(member, content)] = exported.members.items()
    assert member.endswith(".csv")
    rows = list(csv.reader(io.StringIO(content.decode("utf-8"))))
    assert rows[0] == ["CLASSIFICATION DECISION TABLE"]


# --- lanes ----------------------------------------------------------------------------------


@pytest.fixture
def redis_client():
    client = fakeredis.FakeRedis(decode_responses=True)
    yield client
    client.close()


def _stream_job_ids(redis_client, stream: str) -> list[str]:
    return [fields["job_id"] for _entry_id, fields in redis_client.xrange(stream)]


@pytest.mark.parametrize(
    ("main_entity", "kind", "stream"),
    [
        # The consumer test below pins flow export (heavy) and tool export (light).
        (TransferJob.MainEntity.SESSION, TransferJob.Kind.EXPORT, TRANSFER_JOB_STREAM),
        # An agent's archive may carry its surfaces' collection files, which can be large.
        (TransferJob.MainEntity.AGENT_DEFINITION, TransferJob.Kind.IMPORT, TRANSFER_JOB_STREAM),
        (TransferJob.MainEntity.AUDIT_FILTER_PRESET, TransferJob.Kind.EXPORT, TRANSFER_JOB_LIGHT_STREAM),
        (TransferJob.MainEntity.FLOW_NODES, TransferJob.Kind.EXPORT, TRANSFER_JOB_LIGHT_STREAM),
    ],
)
def test_a_job_is_queued_on_the_stream_of_its_lane(
    redis_client, exporter, acme, main_entity, kind, stream
):
    job = TransferJob.objects.create(
        org=acme, created_by=exporter, kind=kind, main_entity=main_entity
    )

    enqueue_transfer_job(job, redis_client=redis_client)

    other = TRANSFER_JOB_LIGHT_STREAM if stream == TRANSFER_JOB_STREAM else TRANSFER_JOB_STREAM
    assert _stream_job_ids(redis_client, stream) == [str(job.id)]
    assert _stream_job_ids(redis_client, other) == []


class RecordingRunner:
    def __init__(self):
        self.job_ids = []

    def run(self, job_id):
        self.job_ids.append(job_id)


def test_each_lanes_consumer_runs_only_its_own_jobs(redis_client, exporter, acme):
    heavy_runner, light_runner = RecordingRunner(), RecordingRunner()
    heavy = HeavyTransferJobConsumer(redis_client, "host-a", runner=heavy_runner)
    light = LightTransferJobConsumer(redis_client, "host-a", runner=light_runner)
    heavy.start()
    light.start()
    flow_job = TransferJob.objects.create(
        org=acme, created_by=exporter, kind="export", main_entity=TransferJob.MainEntity.FLOW
    )
    tool_job = TransferJob.objects.create(
        org=acme,
        created_by=exporter,
        kind="export",
        main_entity=TransferJob.MainEntity.PYTHON_CODE_TOOL,
    )
    enqueue_transfer_job(flow_job, redis_client=redis_client)
    enqueue_transfer_job(tool_job, redis_client=redis_client)

    heavy.process_new(block_milliseconds=None)
    light.process_new(block_milliseconds=None)

    assert heavy_runner.job_ids == [flow_job.id]
    assert light_runner.job_ids == [tool_job.id]
    for stream, group in (
        (TRANSFER_JOB_STREAM, TRANSFER_JOB_CONSUMER_GROUP),
        (TRANSFER_JOB_LIGHT_STREAM, TRANSFER_JOB_LIGHT_CONSUMER_GROUP),
    ):
        assert redis_client.xpending(stream, group)["pending"] == 0


def test_nodes_of_another_orgs_flow_are_no_export_of_the_active_org(exporter, acme, beta):
    # The graphs viewset refuses another org's flow first; this is the check that holds
    # for every other caller of the flow-nodes definition.
    foreign_flow = Graph.objects.create(
        name="Other org flow", metadata={"nodes": [], "edges": []}, org=beta
    )
    node = PythonNode.objects.create(
        graph=foreign_flow, python_code=PythonCode.objects.create(code="x"), node_name="py"
    )

    with pytest.raises(ExportEntitiesNotFoundError):
        _start(
            exporter,
            acme,
            TransferJob.MainEntity.FLOW_NODES,
            ids=[foreign_flow.id],
            python_node_list=[node.id],
        )

    assert not TransferJob.objects.exists()


# --- custom libraries in node exports --------------------------------------------------------
#
# A node export imports through partial import, which now reads custom library wheels out
# of the archive, so it must carry them like a full export does: only the versions a
# venv's specification matches.


@pytest.fixture
def sandbox():
    fake = FakeSandbox()
    with patch(SANDBOX_CLIENT, fake):
        yield fake


@pytest.fixture
def library_sandbox():
    fake = FakeLibrarySandbox()
    with patch(LIBRARY_CLIENT, fake):
        yield fake


@pytest.fixture
def library_exporter(custom_role_user, acme):
    """May export flows and read custom libraries, which an export carrying them needs."""
    return custom_role_user(
        acme,
        "library-definitions@example.com",
        {**FLOW_EXPORT_RIGHTS, ResourceType.CUSTOM_LIBRARIES: Permission.READ},
    )


@pytest.fixture
def venv_with_library(acme, sandbox, library_sandbox):
    """A venv of `acme` installing `acme-core==1.0`; the library also has 0.9."""
    library = upstream_library(library_sandbox, acme, library_id=77)
    upstream_wheel(library_sandbox, 77, "0.9", wheel_id=500)
    upstream_wheel(library_sandbox, 77, "1.0", wheel_id=501)
    venv = custom_venv(sandbox, acme, specification="==1.0", venv_id=4711)
    return venv, library


def _carries_only_version_1_0(exported) -> None:
    member = "custom_libraries/acme-core/acme_core-1.0-py3-none-any.whl"
    [entry] = exported.envelope[EntityType.CUSTOM_LIBRARY]
    assert [version["file"] for version in entry["versions"]] == [member]
    assert exported.members[member] == b"wheel 77 1.0"


def test_a_nodes_export_carries_custom_library_wheels(
    library_exporter, acme, flow, venv_with_library
):
    venv, _library = venv_with_library
    node = PythonNode.objects.create(
        graph=flow, python_code=PythonCode.objects.create(code="# x", venv=venv), node_name="py"
    )
    job = _start(
        library_exporter,
        acme,
        TransferJob.MainEntity.FLOW_NODES,
        ids=[flow.id],
        python_node_list=[node.id],
    )

    exported = run_job(job.id)

    assert exported.job.status == TransferJob.Status.COMPLETED, exported.job.error
    _carries_only_version_1_0(exported)


def test_a_json_decision_table_export_carries_custom_library_wheels(
    library_exporter, acme, flow, venv_with_library
):
    venv, _library = venv_with_library
    node = ClassificationDecisionTableNode.objects.create(
        graph=flow,
        node_name="Router",
        pre_python_code=PythonCode.objects.create(code="# x", venv=venv),
    )
    job = _start(
        library_exporter,
        acme,
        TransferJob.MainEntity.CLASSIFICATION_DECISION_TABLE_NODE,
        ids=[node.id],
        export_format="json",
    )

    exported = run_job(job.id)

    assert exported.job.status == TransferJob.Status.COMPLETED, exported.job.error
    _carries_only_version_1_0(exported)


def test_a_nodes_export_with_a_lost_wheel_file_fails_with_a_message_naming_it(
    library_exporter, acme, flow, venv_with_library, library_sandbox
):
    """What the user reads in the jobs panel: the library and the version, not the
    generic "The job failed unexpectedly"."""
    venv, _library = venv_with_library
    node = PythonNode.objects.create(
        graph=flow, python_code=PythonCode.objects.create(code="# x", venv=venv), node_name="py"
    )
    library_sandbox.missing_files.add(501)
    job = _start(
        library_exporter,
        acme,
        TransferJob.MainEntity.FLOW_NODES,
        ids=[flow.id],
        python_node_list=[node.id],
    )

    exported = run_job(job.id)

    assert exported.job.status == TransferJob.Status.FAILED
    assert exported.job.error == {
        "code": "custom_library_file_missing",
        "message": (
            "Version 1.0 of the custom library 'acme-core' has no file in storage, so it "
            "cannot be exported."
        ),
    }
