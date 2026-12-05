"""One-node flows (Start -> node -> End) for the sandbox-backed nodes, and the storage calls they need.

The node under test writes `variables.result`; the End node publishes it as `result`. Run
inputs are passed as session variables and reach the node through its `input_map`
(`{"argument": "variables.name"}`). File nodes and Python code read storage through
the files attached to the flow, so `attach_to_flow` is part of setting such a flow up.
"""

import uuid
from collections.abc import Callable
from datetime import datetime

from helpers.api import ApiClient

STORAGE_UPLOAD_PATH = "/api/storage/upload/stream"
RESULT_VARIABLE = "variables.result"


def python_node(
    name: str,
    code: str,
    input_map: dict[str, str] | None = None,
    *,
    venv_id: int | None = None,
    storage_grants: tuple[str, ...] = (),
) -> dict:
    """A Python node body for `node_flow_save_payload`.

    Args:
        storage_grants: Any of "read", "write", "delete": what the code may do to the files
            attached to the flow (the node's `storage_grant_*` flags).
        venv_id: A sandbox venv id from `/api/venvs/`; None runs in the default venv.
    """
    python_code: dict = {"code": code, "entrypoint": "main"}
    if venv_id is not None:
        python_code["venv_id"] = venv_id
    return {
        "node_name": name,
        "input_map": input_map or {},
        "output_variable_path": RESULT_VARIABLE,
        "python_code": python_code,
        **{f"storage_grant_{grant}": True for grant in storage_grants},
    }


def file_node(name: str, input_map: dict[str, str]) -> dict:
    """A File Extractor / Audio to Text node body: each input is a storage path to read."""
    return {"node_name": name, "input_map": input_map, "output_variable_path": RESULT_VARIABLE}


def node_flow_save_payload(node_list: str, node: dict) -> Callable[[int, int], dict]:
    """Bulk-save builder for Start -> `node` -> End, `node` going into the list `node_list`.

    `node_list` is the bulk-save key of the node type (`python_node_list`,
    `file_extractor_node_list`, `audio_transcription_node_list`). Temp ids are UUIDs.
    """

    def build(graph_id: int, save_version: int) -> dict:
        start_temp_id = str(uuid.uuid4())
        node_temp_id = str(uuid.uuid4())
        end_temp_id = str(uuid.uuid4())
        return {
            "save_version": save_version,
            "start_node_list": [{"temp_id": start_temp_id, "graph": graph_id, "variables": {}}],
            node_list: [{"temp_id": node_temp_id, "graph": graph_id, **node}],
            "end_node_list": [
                {
                    "temp_id": end_temp_id,
                    "graph": graph_id,
                    "output_map": {"result": RESULT_VARIABLE},
                }
            ],
            "edge_list": [
                {"graph": graph_id, "start_temp_id": start_temp_id, "end_temp_id": node_temp_id},
                {"graph": graph_id, "start_temp_id": node_temp_id, "end_temp_id": end_temp_id},
            ],
        }

    return build


def upload_storage_file(client: ApiClient, folder: str, file_name: str, content: bytes) -> dict:
    """Upload through nginx's streamed upload location (raw body); return the stored file."""
    return client.post(
        STORAGE_UPLOAD_PATH,
        params={"path": folder, "filename": file_name},
        content=content,
        headers={"Content-Type": "application/octet-stream"},
    ).json()


def attach_to_flow(client: ApiClient, graph_id: int, paths: list[str]) -> None:
    """Attach storage files or folders to a flow: the only paths its nodes' code may reach."""
    client.post(
        "/api/storage/add-to-graph/",
        json={"paths": paths, "graph_ids": [graph_id]},
        expect=201,
    )


def messages_of_type(messages: list[dict], message_type: str, name: str | None = None) -> list[dict]:
    """The session messages of one `message_type`, optionally only those of the node `name`."""
    return [
        message
        for message in messages
        if message["message_data"].get("message_type") == message_type
        and (name is None or message["name"] == name)
    ]


def parse_timestamp(value: str) -> datetime:
    """An API timestamp (ISO 8601, `Z` or an offset) as an aware datetime."""
    return datetime.fromisoformat(value)
