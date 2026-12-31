"""Python nodes that need more than the default sandbox venv: a custom library and org storage.

Custom venv. A wheel built in the test (helpers/documents.py) is uploaded as a custom library
(`POST /api/custom-libraries/`), a venv names it (`POST /api/venvs/`, `is_custom: true`), the
sandbox builds the venv in the background (`declared` -> `completed`), and a Python node whose
`python_code.venv_id` points at it imports the library. The same code in the default venv
cannot, which is what proves the venv is the one in use. Venvs and custom libraries are not in
the test user's role, so this part runs as the superadmin. The build resolves the library with
`uv pip compile --find-links`, without `--no-index`, so the sandbox manager asks the package
index about the library's name too: a stack with no outbound internet cannot build the venv. The
sandbox reports that as its generic "Could not build the environment" error, which cannot be told
apart from a real build failure, so the test fails with it rather than skipping.

Storage. A Python node's code reaches storage through `epicstaff_storage` with temporary,
per-session credentials that Django mints for the nodes of the flow (the code never receives
the organization's keys). What the code may touch is the rows of the flow's Flow files the
node picks, and what it may do there is the actions ticked on each row. The test saves a
folder holding an uploaded file as a Flow files row (`storage_file_permissions`, with the
flow) that the node picks (`graph_storage_file_permissions`), runs a node that reads that file
and writes another into the folder, then finds the written file through the storage API; a
node whose row has View only (no Edit) is refused the write.
"""

import pytest

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.documents import build_wheel
from helpers.flows import (
    CreatedFlow,
    FlowRun,
    assert_session_ended,
    create_flow,
    run_flow_and_wait,
    runtime_name_of,
)
from helpers.node_flows import (
    flow_files,
    messages_of_type,
    node_flow_save_payload,
    python_node,
    storage_file_id,
    upload_storage_file,
)
from helpers.polling import (
    fetch_session_messages,
    poll,
    session_diagnostics,
)

RUN_TIMEOUT_SECONDS = 180
MESSAGES_TIMEOUT_SECONDS = 30
VENV_BUILD_TIMEOUT_SECONDS = 300
STORAGE_SYNC_TIMEOUT_SECONDS = 60
LIBRARY_VERSION = "0.0.1"
LIBRARY_MODULE = "epicstaff_e2e_greeter"
LIBRARY_NAME = "epicstaff-e2e-greeter"
LIBRARY_SOURCE = 'def greet(name):\n    return f"Hello, {name}!"\n'
GREETER_CODE = (
    f"def main(name):\n    import {LIBRARY_MODULE}\n"
    f'    return {{"greeting": {LIBRARY_MODULE}.greet(name)}}\n'
)


def messages_of_node(client: ApiClient, flow: CreatedFlow, session_id: int, message_type: str) -> list[dict]:
    """Messages of one type of the flow's only Python node, once they are stored."""
    node_name = runtime_name_of(flow, "python_node_list")
    messages = poll(
        lambda: fetch_session_messages(client, session_id),
        lambda found: bool(messages_of_type(found, message_type, node_name)),
        timeout=MESSAGES_TIMEOUT_SECONDS,
        interval=0.5,
        describe=f"a {message_type!r} message of session {session_id}",
        diagnostics=lambda: session_diagnostics(client, session_id),
    )
    return messages_of_type(messages, message_type, node_name)


# --- 5.11 custom venv with a custom library ---------------------------------------------


@pytest.fixture(scope="module")
def custom_library(superadmin_client: ApiClient) -> dict:
    file_name, wheel = build_wheel(LIBRARY_MODULE, LIBRARY_VERSION, LIBRARY_SOURCE)
    return superadmin_client.post(
        "/api/custom-libraries/",
        files={"file": (file_name, wheel, "application/octet-stream")},
        expect=201,
    ).json()


@pytest.fixture(scope="module")
def custom_venv(superadmin_client: ApiClient, custom_library: dict) -> dict:
    created = superadmin_client.post(
        "/api/venvs/",
        json={
            "name": f"e2e venv {unique_suffix()}",
            "libs": [{"name": custom_library["name"], "specification": "", "is_custom": True}],
        },
        expect=201,
    ).json()
    venv = poll(
        lambda: superadmin_client.get(f"/api/venvs/{created['id']}/").json(),
        lambda current: current["status"] in {"completed", "failed"},
        timeout=VENV_BUILD_TIMEOUT_SECONDS,
        interval=2.0,
        describe=f"venv {created['id']} to be built",
    )
    assert venv["status"] == "completed", (
        f"the venv build failed: {venv.get('error')!r}. The build needs the package index "
        "(see the module docstring): check the sandbox manager's outbound network."
    )
    return venv


def test_custom_library_is_stored_under_its_wheel_name(custom_library: dict) -> None:
    assert custom_library["name"] == LIBRARY_NAME
    assert isinstance(custom_library["id"], int)


def test_venv_is_built_and_pins_the_library(custom_venv: dict) -> None:
    assert custom_venv["status"] == "completed"
    [library] = custom_venv["libs"]
    assert library["name"] == LIBRARY_NAME
    assert library["is_custom"] is True
    assert library["version"] == LIBRARY_VERSION


def test_python_node_imports_the_library_from_its_venv(
    superadmin_client: ApiClient, custom_venv: dict
) -> None:
    flow = create_flow(
        superadmin_client,
        f"e2e-custom-venv-{unique_suffix()}",
        node_flow_save_payload(
            "python_node_list",
            python_node(
                "e2e_greeter", GREETER_CODE, {"name": "variables.name"}, venv_id=custom_venv["id"]
            ),
        ),
    )
    [node] = flow.saved["python_node_list"]
    assert node["python_code"]["venv_id"] == custom_venv["id"]

    run = run_flow_and_wait(superadmin_client, flow.graph_id, {"name": "e2e"}, RUN_TIMEOUT_SECONDS)
    assert_session_ended(superadmin_client, run.session_id, run.status)
    session = superadmin_client.get(f"/api/sessions/{run.session_id}/").json()
    assert session["status_data"]["variables"]["result"] == {"greeting": "Hello, e2e!"}


def test_the_default_venv_does_not_have_the_library(
    superadmin_client: ApiClient, custom_venv: dict
) -> None:
    flow = create_flow(
        superadmin_client,
        f"e2e-default-venv-{unique_suffix()}",
        node_flow_save_payload(
            "python_node_list",
            python_node("e2e_greeter", GREETER_CODE, {"name": "variables.name"}),
        ),
    )
    run = run_flow_and_wait(superadmin_client, flow.graph_id, {"name": "e2e"}, RUN_TIMEOUT_SECONDS)
    assert run.status == "error", session_diagnostics(superadmin_client, run.session_id)
    [python_message] = messages_of_node(superadmin_client, flow, run.session_id, "python")
    execution = python_message["message_data"]["python_code_execution_data"]
    assert execution["returncode"] != 0
    assert LIBRARY_MODULE in execution["stderr"]


# --- 5.12 storage with temporary credentials --------------------------------------------

STORAGE_CODE = (
    "from epicstaff_storage import storage\n\n\n"
    "def main(source_path, target_path):\n"
    "    content = storage.read(source_path)\n"
    "    storage.write(target_path, content.upper())\n"
    '    return {"read": content, "written_exists": storage.exists(target_path)}\n'
)
SOURCE_CONTENT = "storage content written by the e2e suite\n"
VIEW = ["list", "read"]
VIEW_AND_EDIT = ["list", "read", "update"]


@pytest.fixture(scope="module")
def storage_folder(user_client: ApiClient) -> str:
    """A folder with one uploaded file in it; the flows below hold the whole folder as one row."""
    folder = f"e2e-sandbox-{unique_suffix()}"
    user_client.post("/api/storage/mkdir/", json={"path": folder}, expect=201)
    upload_storage_file(user_client, folder, "input.txt", SOURCE_CONTENT.encode())
    return folder


def run_storage_flow(
    client: ApiClient, folder: str, target_name: str, folder_actions: list[str]
) -> tuple[CreatedFlow, FlowRun, str]:
    """Run a flow whose Flow files hold `folder` with `folder_actions`, picked by its Python node."""
    folder_id = storage_file_id(client, folder)
    flow = create_flow(
        client,
        f"e2e-storage-{unique_suffix()}",
        node_flow_save_payload(
            "python_node_list",
            python_node(
                "e2e_storage",
                STORAGE_CODE,
                {"source_path": "variables.source_path", "target_path": "variables.target_path"},
                file_picks=[folder_id],
            ),
            storage_file_permissions=flow_files([folder_id], folder_actions),
        ),
    )
    target_path = f"{folder}/{target_name}"
    run = run_flow_and_wait(
        client,
        flow.graph_id,
        {"source_path": f"{folder}/input.txt", "target_path": target_path},
        RUN_TIMEOUT_SECONDS,
    )
    return flow, run, target_path


@pytest.fixture(scope="module")
def read_write_run(user_client: ApiClient, storage_folder: str) -> tuple[CreatedFlow, FlowRun, str]:
    return run_storage_flow(user_client, storage_folder, "output.txt", VIEW_AND_EDIT)


def test_node_reads_an_uploaded_file_and_writes_a_new_one(
    user_client: ApiClient, read_write_run: tuple[CreatedFlow, FlowRun, str]
) -> None:
    _, run, _ = read_write_run
    assert_session_ended(user_client, run.session_id, run.status)
    session = user_client.get(f"/api/sessions/{run.session_id}/").json()
    assert session["status_data"]["variables"]["result"] == {
        "read": SOURCE_CONTENT,
        "written_exists": True,
    }


def test_written_file_exists_in_storage_with_the_content(
    user_client: ApiClient, read_write_run: tuple[CreatedFlow, FlowRun, str], storage_folder: str
) -> None:
    _, run, target_path = read_write_run
    assert run.status == "end"
    # The index (info, listings) learns of a file the sandbox wrote shortly after the run.
    info = poll(
        lambda: user_client.get("/api/storage/info/", params={"path": target_path}, expect=None),
        lambda response: response.status_code == 200,
        timeout=STORAGE_SYNC_TIMEOUT_SECONDS,
        interval=1.0,
        describe=f"{target_path} to show up in storage",
        diagnostics=lambda: session_diagnostics(user_client, run.session_id),
    ).json()
    assert info["size"] == len(SOURCE_CONTENT)
    download = user_client.get("/api/storage/download/", params={"path": target_path})
    assert download.content == SOURCE_CONTENT.upper().encode()


def test_a_read_only_grant_cannot_write(user_client: ApiClient, storage_folder: str) -> None:
    flow, run, target_path = run_storage_flow(user_client, storage_folder, "refused.txt", VIEW)
    assert run.status == "error", session_diagnostics(user_client, run.session_id)
    [python_message] = messages_of_node(user_client, flow, run.session_id, "python")
    execution = python_message["message_data"]["python_code_execution_data"]
    assert execution["returncode"] != 0
    assert "Access denied" in execution["stderr"]
    missing = user_client.get("/api/storage/info/", params={"path": target_path}, expect=None)
    assert missing.status_code == 404
