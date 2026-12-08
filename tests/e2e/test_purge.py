"""Purging deletes a binned item for good: superadmin with a login only, and only in its own organization.

Contract (src/django_app/tables/views/recycle_bin_mixins.py `RecycleBinActionsMixin.purge`,
`purge_permissions`; tables/views/storage_views.py `purge`):
- an item moves to the recycle bin on DELETE; `DELETE /api/<resource>/<id>/purge/` deletes it for
  good (204). Storage's bin purges in bulk: `POST /api/storage/recycle-bin/purge/` with `ids`
  (200 `{purged, failed}`);
- the gate runs before any lookup: an API key (the member's or any other) is refused with 403, and
  so is a JWT member who is not a superadmin, even with every right on the resource; a superadmin of
  another organization finds nothing (404), as for an id that does not exist;
- the refused calls change nothing: the item is still listed in the bin;
- a purged item is gone: it leaves the bin, its detail is 404, a restore finds nothing (404 for the
  resource, `not_in_recycle_bin` for storage) and a second purge is 404 too.
Flows are covered in test_sessions_recycle_bin.py (their sessions go with them), so they are left
out here.
"""

from collections.abc import Callable
from dataclasses import dataclass

import pytest

from helpers.api import ApiClient, assert_error, page_results
from helpers.bootstrap import unique_suffix
from helpers.python_tools import create_python_tool
from helpers.storage_files import BIN_PATH, bin_entry, delete, upload

PURGEABLE_ITEM_CONTENT = b"purge me\n"


@dataclass(frozen=True)
class BinnableResource:
    """An API resource with a recycle bin: how to create an item and where its routes are."""

    label: str
    path: str
    create: Callable[[ApiClient, dict], int]


def create_agent(client: ApiClient, llm_config: dict) -> int:
    return client.post(
        "/api/agent-definitions/",
        json={"name": f"e2e-purge-agent-{unique_suffix()}", "llm_config": llm_config["id"]},
        expect=201,
    ).json()["id"]


def create_tool(client: ApiClient, llm_config: dict) -> int:
    return create_python_tool(client)["id"]


def create_collection(client: ApiClient, llm_config: dict) -> int:
    return client.post(
        "/api/source-collections/", json={"collection_name": f"e2e-purge-{unique_suffix()}"}, expect=201
    ).json()["collection_id"]


RESOURCES = [
    BinnableResource("agents", "/api/agent-definitions/", create_agent),
    BinnableResource("tools", "/api/python-code-tool/", create_tool),
    BinnableResource("collections", "/api/source-collections/", create_collection),
]


def binned_ids(client: ApiClient, resource: BinnableResource) -> set[int]:
    page = client.get(f"{resource.path}recycle-bin/", params={"limit": 100}).json()
    return {entry["id"] for entry in page_results(page)}


@pytest.fixture(params=RESOURCES, ids=lambda resource: resource.label)
def binned_item(request: pytest.FixtureRequest, user_client: ApiClient, e2e_llm_config: dict) -> tuple:
    resource: BinnableResource = request.param
    # The bootstrap user's role has no tools permission; tools are made by a member who has it.
    owner = request.getfixturevalue("tools_client") if resource.label == "tools" else user_client
    item_id = resource.create(owner, e2e_llm_config)
    owner.delete(f"{resource.path}{item_id}/", expect=(200, 204))
    owner.get(f"{resource.path}{item_id}/", expect=404)
    assert item_id in binned_ids(owner, resource)
    return resource, item_id


def test_only_a_superadmin_with_a_login_purges_an_item_of_its_own_organization(
    binned_item: tuple,
    user_client: ApiClient,
    tools_client: ApiClient,
    superadmin_client: ApiClient,
    other_org_superadmin_client: ApiClient,
) -> None:
    resource, item_id = binned_item
    purge_path = f"{resource.path}{item_id}/purge/"

    user_client.delete(purge_path, expect=403)
    tools_client.delete(purge_path, expect=403)
    other_org_superadmin_client.delete(purge_path, expect=404)
    assert item_id in binned_ids(superadmin_client, resource)

    superadmin_client.delete(purge_path, expect=204)

    assert item_id not in binned_ids(superadmin_client, resource)
    superadmin_client.get(f"{resource.path}{item_id}/", expect=404)
    # Nothing is left to restore or to purge again (the superadmin may restore any resource type).
    superadmin_client.post(f"{resource.path}{item_id}/restore/", expect=404)
    superadmin_client.delete(purge_path, expect=404)


@pytest.fixture
def binned_file(user_client: ApiClient) -> dict:
    folder = f"e2e-purge-{unique_suffix()}"
    path = f"{folder}/gone.txt"
    upload(user_client, folder, "gone.txt", PURGEABLE_ITEM_CONTENT)
    delete(user_client, path)
    entry = bin_entry(user_client, path)
    assert entry is not None
    return {"folder": folder, "path": path, "id": entry["id"]}


def test_only_a_superadmin_with_a_login_purges_a_storage_file(
    binned_file: dict,
    user_client: ApiClient,
    tools_client: ApiClient,
    superadmin_client: ApiClient,
    other_org_superadmin_client: ApiClient,
) -> None:
    purge_path = f"{BIN_PATH}purge/"
    body = {"ids": [binned_file["id"]]}

    user_client.post(purge_path, json=body, expect=403)
    tools_client.post(purge_path, json=body, expect=403)
    assert_error(other_org_superadmin_client.post(purge_path, json=body, expect=None), 404, "not_in_recycle_bin")
    assert bin_entry(superadmin_client, binned_file["path"]) is not None

    purged = superadmin_client.post(purge_path, json=body).json()

    assert purged == {"purged": [binned_file["id"]], "failed": []}
    assert bin_entry(superadmin_client, binned_file["path"]) is None
    assert_error(
        user_client.post(f"{BIN_PATH}restore/", json=body, expect=None), 404, "not_in_recycle_bin"
    )
    assert_error(superadmin_client.post(purge_path, json=body, expect=None), 404, "not_in_recycle_bin")
