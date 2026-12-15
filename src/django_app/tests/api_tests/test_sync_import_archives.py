"""Synchronous imports take the `.zip` an export job produced as well as an older `.json`.

Only an import job reads a knowledge collection's files out of an archive, so a `.zip`
carrying collections sent to a synchronous import is refused with `use_import_job`.
"""

import io
import json
import os
import zipfile
from unittest.mock import patch

import pytest
from proxies.sandbox.models import SandboxCustomLibraryBinding

from tables.import_export.archive import ENVELOPE_MEMBER
from tables.import_export.constants import IMPORT_VERSION, MAIN_ENTITY_KEY
from tables.import_export.enums import EntityType
from tables.import_export.export_format_strategies import ArchiveExportFormatStrategy
from tables.import_export.registry import entity_registry
from tables.import_export.services.export_service import ExportService
from tables.import_export.services.partial_export_service import (
    GraphPartialExportService,
    NodeRef,
)
from tables.models import (
    ClassificationDecisionTableNode,
    Graph,
    PythonCode,
    PythonCodeTool,
    PythonNode,
)
from tables.services.transfer_jobs import job_service
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.transfer_job_helpers import export_via_job
from tests.error_envelope import attr_details, error_codes
from tests.helpers import UNRESTRICTED_EXPORT_POLICY
from tests.import_export_tests.test_custom_library_export import custom_venv, tool_on
from tests.import_export_tests.venv_fakes import (
    LIBRARY_CLIENT,
    SANDBOX_CLIENT,
    FakeLibrarySandbox,
    FakeSandbox,
    upstream_library,
    upstream_wheel,
)

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def no_queue(monkeypatch):
    monkeypatch.setattr(job_service, "enqueue_transfer_job", lambda job: None)


@pytest.fixture
def client(client_as, admin_acme, acme):
    api_client = client_as(admin_acme)
    api_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return api_client


@pytest.fixture
def flow(acme):
    return Graph.objects.create(name="Source flow", metadata={"nodes": [], "edges": []}, org=acme)


@pytest.fixture
def target_flow(acme):
    return Graph.objects.create(name="Target flow", metadata={"nodes": [], "edges": []}, org=acme)


def _upload(data: bytes, name: str) -> io.BytesIO:
    file = io.BytesIO(data)
    file.name = name
    return file


def _zip(envelope: dict) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(ENVELOPE_MEMBER, json.dumps(envelope))
    return buffer.getvalue()


def _flow_envelope_with_a_collection() -> dict:
    return {
        MAIN_ENTITY_KEY: EntityType.GRAPH,
        "version": IMPORT_VERSION,
        EntityType.GRAPH: [],
        EntityType.SOURCE_COLLECTION: [{"collection_id": 1, "collection_name": "Handbook"}],
    }


def _collection_envelope() -> dict:
    return {
        MAIN_ENTITY_KEY: EntityType.SOURCE_COLLECTION,
        "version": IMPORT_VERSION,
        EntityType.SOURCE_COLLECTION: [{"collection_id": 1, "collection_name": "Handbook"}],
    }


def _python_node(flow) -> PythonNode:
    return PythonNode.objects.create(
        graph=flow, python_code=PythonCode.objects.create(code="# pasted"), node_name="py"
    )


# --- importing whole items -------------------------------------------------------------------


@pytest.mark.parametrize("file_kind", ["zip", "json"])
def test_a_flow_export_imports_synchronously_from_a_zip_or_its_json(client, acme, flow, file_kind):
    exported = export_via_job(
        client, "/api/graphs/export-jobs/", {"ids": [flow.id], "include_knowledge": False}
    )
    upload = (
        exported.upload("flow.zip")
        if file_kind == "zip"
        else _upload(exported.members[ENVELOPE_MEMBER], "flow.json")
    )

    response = client.post("/api/graphs/import/", {"file": upload}, format="multipart")

    assert response.status_code == 200, response.content
    assert Graph.objects.filter(org=acme, name__startswith="Source flow").count() == 2


def test_a_flow_zip_carrying_collections_is_sent_to_the_flow_import_job(client, acme):
    graphs_before = Graph.objects.count()

    response = client.post(
        "/api/graphs/import/",
        {"file": _upload(_zip(_flow_envelope_with_a_collection()), "flow.zip")},
        format="multipart",
    )

    assert response.status_code == 400
    assert error_codes(response.json()) == ["use_import_job"]
    assert Graph.objects.count() == graphs_before


@pytest.mark.parametrize(
    ("url", "envelope"),
    [
        pytest.param(
            "/api/python-code-tool/import/", _flow_envelope_with_a_collection(), id="flow to tools"
        ),
        pytest.param("/api/mcp-tools/import/", _collection_envelope(), id="collection to mcp"),
        pytest.param("/api/graphs/import/", _collection_envelope(), id="collection to flows"),
    ],
)
def test_a_zip_of_another_entity_carrying_collections_is_the_wrong_entity(client, url, envelope):
    response = client.post(
        url, {"file": _upload(_zip(envelope), "export.zip")}, format="multipart"
    )

    assert response.status_code == 400
    assert response.json()["errors"][0]["code"] != "use_import_job"


@pytest.mark.parametrize(
    ("over_the_cap", "status"),
    [pytest.param(False, 200, id="at the cap"), pytest.param(True, 400, id="one byte over")],
)
def test_a_sync_import_zip_is_capped_in_size(client, acme, settings, over_the_cap, status):
    tool = PythonCodeTool.objects.create(
        name="Lookup",
        description="Looks a value up.",
        python_code=PythonCode.objects.create(code="def main(): return 1", entrypoint="main"),
        org=acme,
    )
    exported = export_via_job(client, "/api/python-code-tool/export-jobs/", {"ids": [tool.id]})
    settings.MAX_KNOWLEDGE_ARCHIVE_SIZE = len(exported.archive) - (1 if over_the_cap else 0)

    response = client.post(
        "/api/python-code-tool/import/", {"file": exported.upload("tool.zip")}, format="multipart"
    )

    assert response.status_code == status, response.content
    assert PythonCodeTool.objects.filter(org=acme).count() == (1 if over_the_cap else 2)


@pytest.mark.parametrize(
    ("content", "name"),
    [
        pytest.param(b"not json {{{", "broken.json", id="broken json"),
        pytest.param(b"PK\x03\x04 not really a zip", "broken.zip", id="broken zip"),
    ],
)
def test_an_unreadable_upload_is_refused(client, content, name):
    response = client.post(
        "/api/python-code-tool/import/", {"file": _upload(content, name)}, format="multipart"
    )

    assert response.status_code == 400


# --- partial import into a flow ----------------------------------------------------------


@pytest.mark.parametrize("file_kind", ["zip", "json"])
def test_nodes_exported_as_a_job_paste_into_another_flow(client, flow, target_flow, file_kind):
    node = _python_node(flow)
    exported = export_via_job(
        client, f"/api/graphs/{flow.id}/partial-export-jobs/", {"python_node_list": [node.id]}
    )
    upload = (
        exported.upload("nodes.zip")
        if file_kind == "zip"
        else _upload(exported.members[ENVELOPE_MEMBER], "nodes.json")
    )

    response = client.post(
        f"/api/graphs/{target_flow.id}/partial-import/", {"file": upload}, format="multipart"
    )

    assert response.status_code == 200, response.content
    pasted = response.json()["content"]["python_node_list"]
    assert [pasted_node["python_code"]["code"] for pasted_node in pasted] == ["# pasted"]


def test_a_decision_table_json_export_pastes_into_a_flow(client, flow, target_flow):
    node = ClassificationDecisionTableNode.objects.create(graph=flow, node_name="Router")
    exported = export_via_job(
        client,
        "/api/classification-decision-table-node/export-jobs/",
        {"ids": [node.id], "export_format": "json"},
    )

    response = client.post(
        f"/api/graphs/{target_flow.id}/partial-import/",
        {"file": exported.upload("router.zip")},
        format="multipart",
    )

    assert response.status_code == 200, response.content
    pasted = response.json()["content"]["classification_decision_table_node_list"]
    assert [pasted_node["node_name"] for pasted_node in pasted] == ["Router"]


@pytest.mark.parametrize(
    ("content", "code"),
    [
        pytest.param(_zip(_flow_envelope_with_a_collection()), "use_import_job", id="flow"),
        pytest.param(_zip(_collection_envelope()), "use_import_job", id="collection"),
        pytest.param(b"[1, 2]", "invalid", id="not an object"),
        pytest.param(b"not json", "invalid", id="broken json"),
    ],
)
def test_a_partial_import_refuses_what_it_cannot_paste(client, target_flow, content, code):
    response = client.post(
        f"/api/graphs/{target_flow.id}/partial-import/",
        {"file": _upload(content, "nodes")},
        format="multipart",
    )

    assert response.status_code == 400
    assert response.json()["errors"][0]["code"] == code


# --- custom libraries ------------------------------------------------------------------------
#
# The wheels of a custom library are archive members, so a synchronous import must read
# them out of the uploaded `.zip`, not only its `export.json`. Each archive is exported
# from `beta`, where the library lives, and imported into `acme`, where it does not.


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
def beta_venv(beta, sandbox, library_sandbox):
    """A venv of `beta` installing its custom library `acme-core` 1.0."""
    upstream_library(library_sandbox, beta, library_id=77)
    upstream_wheel(library_sandbox, 77, "1.0", wheel_id=501)
    return custom_venv(sandbox, beta, venv_id=4711)


def _archive_upload(result, name: str) -> io.BytesIO:
    path = ArchiveExportFormatStrategy().render_to_file(result)
    try:
        with open(path, "rb") as file:
            return _upload(file.read(), name)
    finally:
        os.unlink(path)


def _export(entity_type, ids, org):
    return ExportService(entity_registry).export_entities(
        entity_type, ids, org_id=org.id, policy=UNRESTRICTED_EXPORT_POLICY
    )


def _acme_library_uploads(acme, library_sandbox) -> list[str]:
    """The wheel files uploaded to custom libraries of `acme`."""
    library_ids = {
        int(binding.resource_id)
        for binding in SandboxCustomLibraryBinding.objects.filter(org_id=acme.id)
    }
    return [filename for library_id, filename in library_sandbox.uploads if library_id in library_ids]


def test_a_tool_zip_brings_its_custom_library(client, acme, beta, beta_venv, library_sandbox):
    tool = tool_on(beta, beta_venv)

    response = client.post(
        "/api/python-code-tool/import/",
        {"file": _archive_upload(_export(EntityType.PYTHON_CODE_TOOL, [tool.id], beta), "tool.zip")},
        format="multipart",
    )

    assert response.status_code == 200, response.content
    assert _acme_library_uploads(acme, library_sandbox) == ["acme_core-1.0-py3-none-any.whl"]


def test_a_flow_zip_brings_its_custom_library(client, acme, beta, beta_venv, library_sandbox):
    flow = Graph.objects.create(name="Beta flow", metadata={"nodes": [], "edges": []}, org=beta)
    PythonNode.objects.create(
        graph=flow,
        python_code=PythonCode.objects.create(code="# uses acme-core", venv=beta_venv),
        node_name="py",
    )

    response = client.post(
        "/api/graphs/import/",
        {"file": _archive_upload(_export(EntityType.GRAPH, [flow.id], beta), "flow.zip")},
        format="multipart",
    )

    assert response.status_code == 200, response.content
    assert _acme_library_uploads(acme, library_sandbox) == ["acme_core-1.0-py3-none-any.whl"]


def test_nodes_pasted_from_a_zip_bring_their_custom_library(
    client, acme, beta, beta_venv, target_flow, library_sandbox
):
    flow = Graph.objects.create(name="Beta flow", metadata={"nodes": [], "edges": []}, org=beta)
    node = PythonNode.objects.create(
        graph=flow,
        python_code=PythonCode.objects.create(code="# uses acme-core", venv=beta_venv),
        node_name="py",
    )
    result = GraphPartialExportService(entity_registry).export(
        [NodeRef(EntityType.PYTHON_NODE, node.id)], org_id=beta.id, policy=UNRESTRICTED_EXPORT_POLICY
    )

    response = client.post(
        f"/api/graphs/{target_flow.id}/partial-import/",
        {"file": _archive_upload(result, "nodes.zip")},
        format="multipart",
    )

    assert response.status_code == 200, response.content
    assert _acme_library_uploads(acme, library_sandbox) == ["acme_core-1.0-py3-none-any.whl"]


def test_a_tool_json_naming_a_custom_library_needs_the_archive(client, beta, beta_venv):
    tool = tool_on(beta, beta_venv)
    envelope = _export(EntityType.PYTHON_CODE_TOOL, [tool.id], beta).data

    response = client.post(
        "/api/python-code-tool/import/",
        {"file": _upload(json.dumps(envelope).encode(), "tool.json")},
        format="multipart",
    )

    assert response.status_code == 400
    # A refusal raised as {"code", "detail"} renders as two items, the code under "code".
    assert {"attr": "code", "detail": "archive_required"} in attr_details(response.json())
