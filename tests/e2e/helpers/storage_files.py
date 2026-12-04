"""Org storage through the API: upload, list, folder and bin steps shared by the storage tests."""

import httpx

from helpers.api import ApiClient, page_results

UPLOAD_PATH = "/api/storage/upload/stream"
BIN_PATH = "/api/storage/recycle-bin/"
OCTET_STREAM = {"Content-Type": "application/octet-stream"}


def upload(
    client: ApiClient, folder: str, file_name: str, content: bytes, *, expect: int | None = 200
) -> httpx.Response:
    """Stream a raw-body upload (the way the frontend does) and return the response."""
    return client.post(
        UPLOAD_PATH,
        params={"path": folder, "filename": file_name},
        content=content,
        headers=OCTET_STREAM,
        expect=expect,
    )


def make_folder(client: ApiClient, path: str) -> None:
    client.post("/api/storage/mkdir/", json={"path": path}, expect=201)


def listing(client: ApiClient, folder: str = "") -> dict[str, dict]:
    """The folder's entries by name (an empty path is the organization's root)."""
    body = client.get("/api/storage/list/", params={"path": folder}).json()
    return {item["name"]: item for item in body["items"]}


def download(client: ApiClient, path: str) -> bytes:
    return client.get("/api/storage/download/", params={"path": path}).content


def delete(client: ApiClient, *paths: str) -> None:
    client.delete("/api/storage/delete/", json={"paths": list(paths)}, expect=204)


def bin_entry(client: ApiClient, name: str) -> dict | None:
    """The top-level storage bin entry whose full path is `name` (a folder's ends in "/")."""
    page = client.get(BIN_PATH, params={"search": name.rstrip("/").rsplit("/", 1)[-1], "limit": 100}).json()
    matching = [entry for entry in page_results(page) if entry["name"] == name]
    return matching[0] if matching else None


def restore(client: ApiClient, entry_id: int) -> dict:
    return client.post(f"{BIN_PATH}restore/", json={"ids": [entry_id]}).json()


def free_bytes(client: ApiClient) -> int:
    return client.get("/api/storage/upload-limits/").json()["free_bytes"]
