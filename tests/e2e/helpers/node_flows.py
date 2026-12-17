"""One-node flows (Start -> node -> End) for the sandbox-backed nodes, and the storage calls they need.

The node under test writes `variables.result`; the End node publishes it as `result`. Run
inputs are passed as session variables and reach the node through its `input_map`
(`{"argument": "variables.name"}`). File nodes and Python code reach storage only through
the flow's Flow files (`storage_file_permissions` of the bulk save, built by `flow_files`)
and only the rows the node picks (its `graph_storage_file_permissions`, a list of storage
file ids from `storage_file_id`).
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
    file_picks: list[int] | None = None,
) -> dict:
    """A Python node body for `node_flow_save_payload`.

    Args:
        file_picks: Storage file ids of the Flow files rows the code may use; it gets every
            action ticked on each picked row.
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
        **_picks(file_picks),
    }


def file_node(name: str, input_map: dict[str, str], file_picks: list[int] | None = None) -> dict:
    """A File Extractor / Audio to Text node body: each input is a storage path to read.

    `file_picks` are the storage file ids of the Flow files rows it may read (View only).
    """
    return {
        "node_name": name,
        "input_map": input_map,
        "output_variable_path": RESULT_VARIABLE,
        **_picks(file_picks),
    }


def _picks(file_picks: list[int] | None) -> dict:
    return {} if file_picks is None else {"graph_storage_file_permissions": file_picks}


def flow_files(file_ids: list[int], actions: list[str]) -> list[dict]:
    """The flow's Flow files (`storage_file_permissions`): `actions` on each file or folder.

    `actions` are any of "list", "read", "update", "delete" (List, View, Edit, Delete).
    """
    return [{"storage_file": file_id, "actions": actions} for file_id in file_ids]


def node_flow_save_payload(
    node_list: str, node: dict, storage_file_permissions: list[dict] | None = None
) -> Callable[[int, int], dict]:
    """Bulk-save builder for Start -> `node` -> End, `node` going into the list `node_list`.

    `node_list` is the bulk-save key of the node type (`python_node_list`,
    `file_extractor_node_list`, `audio_transcription_node_list`). Temp ids are UUIDs.
    `storage_file_permissions` (from `flow_files`) is saved in the same request, so the
    node can pick its rows.
    """

    def build(graph_id: int, save_version: int) -> dict:
        start_temp_id = str(uuid.uuid4())
        node_temp_id = str(uuid.uuid4())
        end_temp_id = str(uuid.uuid4())
        flow_file_rows = (
            {} if storage_file_permissions is None
            else {"storage_file_permissions": storage_file_permissions}
        )
        return {
            "save_version": save_version,
            **flow_file_rows,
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


def storage_file_id(client: ApiClient, path: str) -> int:
    """The id of the stored file or folder at `path`: what a Flow files row and a pick name."""
    return client.get("/api/storage/info/", params={"path": path}).json()["id"]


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
