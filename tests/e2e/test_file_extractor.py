"""File Extractor node: text, CSV, PDF and DOCX files from storage come out as text in the session.

Start -> File Extractor -> End. The node (src/crew/services/graph/nodes/file_extractor_node.py)
runs pdfplumber / python-docx inside the sandbox's `file_extractor` system venv and reads each
input path through `epicstaff_storage`, so a file is readable only when it is a row of the
flow's Flow files and the node picks that row. Both are saved with the flow's bulk save: the
row (`storage_file_permissions`) with View (`["list", "read"]`, all a File Extractor needs),
the pick in the node's `graph_storage_file_permissions`. Its output is
`{input name: extracted text}`.

The files are built here with the standard library (helpers/documents.py), so the suite
carries no binary fixtures. One run per module serves the content tests; a second flow, whose
file is uploaded but not in its Flow files, shows the node cannot read storage outside them.
"""

import pytest

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.documents import build_docx, build_pdf
from helpers.flows import (
    CreatedFlow,
    FlowRun,
    create_flow,
    run_flow_and_wait,
    runtime_name_of,
    wait_for_graph_end,
)
from helpers.node_flows import (
    file_node,
    flow_files,
    messages_of_type,
    node_flow_save_payload,
    storage_file_id,
    upload_storage_file,
)
from helpers.polling import fetch_session_messages, poll, session_diagnostics

NODE_NAME = "e2e_file_extractor"
# The `file_extractor` system venv is built at sandbox start, so a run takes seconds.
RUN_TIMEOUT_SECONDS = 180
MESSAGES_TIMEOUT_SECONDS = 30
TEXT_CONTENT = "Plain text file for the extractor.\nSecond line."
CSV_CONTENT = "name,score\nalice,7\nbob,9\n"
PDF_TEXT = "Quarterly report E2E-PDF-MARKER"
DOCX_PARAGRAPHS = ["First paragraph E2E-DOCX-MARKER", "Second paragraph"]
VIEW = ["list", "read"]
FILES = {
    "text_file": ("notes.txt", TEXT_CONTENT.encode()),
    "csv_file": ("scores.csv", CSV_CONTENT.encode()),
    "pdf_file": ("report.pdf", build_pdf(PDF_TEXT)),
    "docx_file": ("letter.docx", build_docx(DOCX_PARAGRAPHS)),
}


@pytest.fixture(scope="module")
def stored_paths(user_client: ApiClient) -> dict[str, str]:
    """Upload every file into a folder of its own; map each input name to its storage path."""
    folder = f"e2e-extract-{unique_suffix()}"
    return {
        input_name: upload_storage_file(user_client, folder, file_name, content)["path"]
        for input_name, (file_name, content) in FILES.items()
    }


@pytest.fixture(scope="module")
def stored_file_ids(user_client: ApiClient, stored_paths: dict[str, str]) -> dict[str, int]:
    """Each uploaded file's storage path mapped to its storage file id."""
    return {path: storage_file_id(user_client, path) for path in stored_paths.values()}


@pytest.fixture(scope="module")
def extractor_flow(user_client: ApiClient, stored_file_ids: dict[str, int]) -> CreatedFlow:
    """The flow's Flow files hold every uploaded file with View; the node picks them all."""
    file_ids = list(stored_file_ids.values())
    return create_flow(
        user_client,
        f"e2e-file-extractor-{unique_suffix()}",
        node_flow_save_payload(
            "file_extractor_node_list",
            file_node(NODE_NAME, {name: f"variables.{name}" for name in FILES}, file_picks=file_ids),
            storage_file_permissions=flow_files(file_ids, VIEW),
        ),
    )


@pytest.fixture(scope="module")
def extractor_run(
    user_client: ApiClient, extractor_flow: CreatedFlow, stored_paths: dict[str, str], timings
) -> FlowRun:
    run = run_flow_and_wait(user_client, extractor_flow.graph_id, stored_paths, RUN_TIMEOUT_SECONDS)
    timings.record("file_extractor_run_seconds", run.run_seconds)
    return run


@pytest.fixture(scope="module")
def extractor_session(user_client: ApiClient, extractor_run: FlowRun) -> dict:
    return user_client.get(f"/api/sessions/{extractor_run.session_id}/").json()


@pytest.fixture(scope="module")
def extracted(user_client: ApiClient, extractor_run: FlowRun, extractor_session: dict) -> dict:
    assert extractor_session["status"] == "end", session_diagnostics(
        user_client, extractor_run.session_id
    )
    return extractor_session["status_data"]["variables"]["result"]


def test_node_is_saved_as_a_file_extractor(extractor_flow: CreatedFlow) -> None:
    [node] = extractor_flow.saved["file_extractor_node_list"]
    assert node["node_name"] == NODE_NAME
    assert set(node["input_map"]) == set(FILES)
    assert node["output_variable_path"] == "variables.result"


def test_flow_files_are_listed_on_the_flow_and_picked_by_the_node(
    user_client: ApiClient, extractor_flow: CreatedFlow, stored_file_ids: dict[str, int]
) -> None:
    flow = user_client.get(f"/api/graphs/{extractor_flow.graph_id}/").json()
    assert {
        row["reference_names"]["storage_file"]: (row["storage_file"], row["actions"])
        for row in flow["storage_file_permissions"]
    } == {path: (file_id, VIEW) for path, file_id in stored_file_ids.items()}
    [node] = flow["file_extractor_node_list"]
    assert sorted(node["graph_storage_file_permissions"]) == sorted(stored_file_ids.values())


def test_text_file_is_extracted_verbatim(extracted: dict) -> None:
    assert extracted["text_file"] == TEXT_CONTENT


def test_csv_file_is_extracted_as_rows(extracted: dict) -> None:
    assert extracted["csv_file"] == CSV_CONTENT.strip()


def test_pdf_text_is_extracted(extracted: dict) -> None:
    assert PDF_TEXT in extracted["pdf_file"]


def test_docx_paragraphs_are_extracted_in_order(extracted: dict) -> None:
    assert extracted["docx_file"] == "\n".join(DOCX_PARAGRAPHS)


def test_session_messages_carry_the_texts(
    user_client: ApiClient, extractor_flow: CreatedFlow, extractor_run: FlowRun, extracted: dict
) -> None:
    messages = wait_for_graph_end(user_client, extractor_run.session_id, MESSAGES_TIMEOUT_SECONDS)
    [graph_end] = messages_of_type(messages, "graph_end")
    assert graph_end["message_data"]["end_node_result"] == {"result": extracted}

    node_name = runtime_name_of(extractor_flow, "file_extractor_node_list")
    [python_message] = messages_of_type(messages, "python", node_name)
    assert python_message["message_data"]["python_code_execution_data"]["returncode"] == 0
    [finish] = messages_of_type(messages, "finish", node_name)
    assert finish["message_data"]["output"] == extracted


def test_a_file_not_in_the_flow_files_cannot_be_read(
    user_client: ApiClient, extractor_flow: CreatedFlow, stored_paths: dict[str, str]
) -> None:
    """Storage access is limited to the flow's Flow files the node picks, not the whole organization."""
    unattached = upload_storage_file(
        user_client, f"e2e-extract-{unique_suffix()}", "unattached.txt", b"not for the flow"
    )["path"]
    run = run_flow_and_wait(
        user_client,
        extractor_flow.graph_id,
        {**stored_paths, "text_file": unattached},
        RUN_TIMEOUT_SECONDS,
    )
    assert run.status == "error", session_diagnostics(user_client, run.session_id)

    messages = wait_for_graph_end_or_error(user_client, run.session_id)
    node_name = runtime_name_of(extractor_flow, "file_extractor_node_list")
    [python_message] = messages_of_type(messages, "python", node_name)
    execution = python_message["message_data"]["python_code_execution_data"]
    assert execution["returncode"] != 0
    # Refused by storage permission, not missing: the file exists in the organization's storage.
    assert '"unattached.txt": this flow has no access to it' in execution["stderr"], execution
    assert messages_of_type(messages, "finish", node_name) == []


def wait_for_graph_end_or_error(client: ApiClient, session_id: int) -> list[dict]:
    """Messages of a failed run: no `graph_end` is written, so wait for the node's own rows."""
    return poll(
        lambda: fetch_session_messages(client, session_id),
        lambda messages: bool(messages_of_type(messages, "error"))
        and bool(messages_of_type(messages, "python")),
        timeout=MESSAGES_TIMEOUT_SECONDS,
        interval=0.5,
        describe=f"the node's python and error messages of session {session_id}",
        diagnostics=lambda: session_diagnostics(client, session_id),
    )
