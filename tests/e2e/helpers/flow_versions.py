"""Flow versions and their recycle bin, through the API (shared by the UI and RBAC tests).

A version is deleted from its flow's history (`DELETE /api/graph-versions/<id>/`) or binned
together with its flow (`DELETE /api/graphs/<id>/`); either way it lands in the flow-version
bin, `/api/flow-versions-bin/`.
"""

from helpers.api import ApiClient, page_results

FLOW_VERSIONS_BIN_URL = "/api/flow-versions-bin/"
# The bin pages are capped at 100 entries; every lookup here also searches by name.
BIN_PAGE_LIMIT = 100


def save_version(client: ApiClient, graph_id: int, name: str) -> dict:
    """Save the flow's current state as a version; return the version."""
    return client.post("/api/graph-versions/", json={"graph_id": graph_id, "name": name}, expect=201).json()


def bin_version(client: ApiClient, version_id: int) -> None:
    client.delete(f"/api/graph-versions/{version_id}/", expect=204)


def bin_flow(client: ApiClient, graph_id: int) -> None:
    """Delete the flow: it goes to the bin, and its versions with it."""
    client.delete(f"/api/graphs/{graph_id}/", expect=204)


def binned_version_ids(client: ApiClient, search: str) -> set[int]:
    """Ids of the binned versions whose name contains `search`."""
    body = client.get(f"{FLOW_VERSIONS_BIN_URL}recycle-bin/", params={"search": search, "limit": BIN_PAGE_LIMIT}).json()
    return {entry["id"] for entry in page_results(body)}


def binned_flow_ids(client: ApiClient, search: str) -> set[int]:
    """Ids of the binned flows whose name contains `search`."""
    body = client.get("/api/graphs/recycle-bin/", params={"search": search, "limit": BIN_PAGE_LIMIT}).json()
    return {entry["id"] for entry in page_results(body)}


def history_version_ids(client: ApiClient, graph_id: int) -> set[int]:
    """Ids of the versions in the flow's Version history."""
    return {
        version["id"]
        for version in page_results(client.get("/api/graph-versions/", params={"graph_id": graph_id}).json())
    }


def live_flows_named(client: ApiClient, prefix: str) -> list[dict]:
    """The live flows whose name starts with `prefix`."""
    flows = page_results(client.get("/api/graphs/", params={"limit": 1000}).json())
    return [flow for flow in flows if flow["name"].startswith(prefix)]
