"""The storage endpoints over the real StorageManager; only the object store is
replaced, by the in-memory backend (contract-tested in test_storage_backend_contract.py)."""

import io
import os
import zipfile
from unittest.mock import patch

import pytest
from rest_framework import status
from rest_framework.test import APIClient

from agents.models import (
    AgentDefinition,
    AgentInlineSurface,
    AgentInlineSurfaceStorageItem,
    InlineSurface,
    InlineSurfaceStorageItem,
    Surface,
    SurfaceStorageItem,
)
from rbac.models import Organization, OrganizationUser, Role, RolePermission
from rbac.models.enums import Permission, ResourceType
from django.utils import timezone
from tables.models import (
    AgentNode,
    AudioTranscriptionNode,
    ClassificationDecisionTableNode,
    FileExtractorNode,
    Graph,
    NodeStorageAccessItem,
    NodeStorageAccessList,
    PythonCode,
    PythonNode,
    StorageFile,
    TaskNode,
    WebhookTriggerNode,
)
from tables.services.storage_service.db_sync import StorageFileSync
from tables.services.storage_service.manager import StorageManager
from tests.helpers import streamed_body, streamed_chunks
from tests.error_envelope import details_by_attr, error_codes
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.storage_tests.in_memory_backend import InMemoryStorageBackend
from tests.storage_tests.storage_writes import store_object

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def store():
    backend = InMemoryStorageBackend(organization_prefix="")
    with patch("tables.views.storage_views.get_storage_manager", return_value=StorageManager(backend)):
        yield backend


@pytest.fixture
def put(store, default_org):
    def _put(path, data=b"x", org=None):
        store_object(store, (org or default_org).id, path, data)

    return _put


def _exists(store, org, path):
    return store.exists(f"org_{org.id}/{path}")


def _body(resp) -> bytes:
    return streamed_body(resp) if resp.streaming else resp.content


# Every node machine owning a file access list: its model and its list field.
NODE_MACHINES = [
    (PythonNode, "storage_access_list"),
    (WebhookTriggerNode, "storage_access_list"),
    (ClassificationDecisionTableNode, "pre_storage_access_list"),
    (ClassificationDecisionTableNode, "post_storage_access_list"),
    (FileExtractorNode, "storage_access_list"),
    (AudioTranscriptionNode, "storage_access_list"),
]
NODE_MACHINE_IDS = [f"{model.__name__}-{list_field}" for model, list_field in NODE_MACHINES]


def _listing_node(graph, storage_file, model=PythonNode, list_field="storage_access_list", **flags):
    """A node of `graph` whose file access list `list_field` names `storage_file` (view allowed)."""
    access_list = NodeStorageAccessList.objects.create()
    NodeStorageAccessItem.objects.create(
        access_list=access_list, storage_file=storage_file, **({"can_view": "allow"} | flags)
    )
    code_fields = {
        PythonNode: {"python_code": PythonCode.objects.create(code="def main(): pass")},
        WebhookTriggerNode: {
            "python_code": PythonCode.objects.create(code="def main(): pass"),
            "node_name": f"hook-{access_list.pk}",
        },
    }.get(model, {})
    return model.objects.create(graph=graph, **code_fields, **{list_field: access_list})


def test_list_returns_the_folders_files(auth_client, put):
    put("a.txt", b"0123456789")
    put("docs/inner.txt")

    resp = auth_client.get("/api/storage/list/", {"path": ""})

    assert resp.status_code == status.HTTP_200_OK
    assert {(item["name"], item["type"]) for item in resp.data["items"]} == {("a.txt", "file"), ("docs", "folder")}
    assert next(item["size"] for item in resp.data["items"] if item["name"] == "a.txt") == 10


@pytest.mark.parametrize(("path", "expected_status"), [("f.txt", 200), ("ghost.txt", 404)])
def test_info(auth_client, put, path, expected_status):
    put("f.txt", b"hello")

    resp = auth_client.get("/api/storage/info/", {"path": path})

    assert resp.status_code == expected_status
    if expected_status == 200:
        assert (resp.data["name"], resp.data["size"], resp.data["graphs"]) == ("f.txt", 5, [])


@pytest.fixture
def make_files_reader_client(default_org, django_user_model):
    """Factory for an API client of a default-org member whose custom role reads files.

    The role also grants whatever `other_permissions` maps resource types to.
    """

    def _make(other_permissions: dict[ResourceType, Permission]):
        role = Role.objects.create(name="Files reader", org=default_org, is_built_in=False)
        for resource_type, permissions in {ResourceType.FILES: Permission.READ, **other_permissions}.items():
            RolePermission.objects.create(role=role, resource_type=resource_type.value, permissions=int(permissions))
        user = django_user_model.objects.create_user(email="files-reader@example.com", password="StrongPass123!")
        OrganizationUser.objects.create(user=user, org=default_org, role=role)
        client = APIClient()
        client.force_authenticate(user=user)
        client.credentials(HTTP_X_ORGANIZATION_ID=str(default_org.id))
        return client

    return _make


@pytest.mark.parametrize(
    ("other_permissions", "shows_the_id"),
    [({ResourceType.FLOWS: Permission.READ}, True), ({}, False)],
    ids=["with-flows-read", "without-flows-read"],
)
def test_info_names_the_flows_using_the_file_with_the_id_only_of_a_viewable_one(
    auth_client, make_files_reader_client, put, default_org, other_permissions, shows_the_id
):
    put("f.txt", b"hello")
    graph = Graph.objects.create(name="secret-flow", org=default_org)
    _listing_node(graph, StorageFile.objects.get(org=default_org, path="f.txt"))

    resp = make_files_reader_client(other_permissions).get("/api/storage/info/", {"path": "f.txt"})

    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["graphs"] == [
        {"id": graph.id if shows_the_id else None, "name": "secret-flow"}
    ]


@pytest.mark.parametrize(
    ("path", "range_header", "expected_status", "expected_body", "content_range"),
    [
        ("f.txt", None, 200, b"file content", None),
        ("f.txt", "bytes=0-3", 206, b"file", "bytes 0-3/12"),
        ("f.txt", "bytes=99-", 416, None, "bytes */12"),
        ("ghost.txt", None, 404, None, None),
    ],
    ids=["whole", "range", "range-past-end", "missing"],
)
def test_download(auth_client, put, path, range_header, expected_status, expected_body, content_range):
    put("f.txt", b"file content")
    headers = {"HTTP_RANGE": range_header} if range_header else {}

    resp = auth_client.get("/api/storage/download/", {"path": path}, **headers)

    assert resp.status_code == expected_status
    if expected_body is not None:
        assert _body(resp) == expected_body
        assert resp["Accept-Ranges"] == "bytes"
    if content_range is not None:
        assert resp["Content-Range"] == content_range


STREAMED_SIZE = 3 * 1024 * 1024


def _fail_if_read_whole(*_args, **_kwargs):
    raise AssertionError("the endpoint must stream, not read the whole object into memory")


@pytest.mark.parametrize("endpoint", ["download", "preview"])
def test_a_large_file_is_streamed_in_chunks_without_reading_it_whole(auth_client, put, store, endpoint):
    payload = os.urandom(STREAMED_SIZE)
    put("big.bin", payload)

    with patch.object(InMemoryStorageBackend, "download", _fail_if_read_whole):
        resp = auth_client.get(f"/api/storage/{endpoint}/", {"path": "big.bin"})
        chunks = streamed_chunks(resp)

    assert resp.status_code == status.HTTP_200_OK
    assert resp.streaming is True
    assert len(chunks) > 1
    assert b"".join(chunks) == payload
    assert resp["Content-Length"] == str(STREAMED_SIZE)


@pytest.mark.parametrize("endpoint", ["download", "preview"])
def test_a_range_of_a_large_file_is_streamed_as_partial_content(auth_client, put, store, endpoint):
    payload = os.urandom(STREAMED_SIZE)
    put("big.bin", payload)

    with patch.object(InMemoryStorageBackend, "download", _fail_if_read_whole):
        resp = auth_client.get(f"/api/storage/{endpoint}/", {"path": "big.bin"}, HTTP_RANGE="bytes=0-99")
        body = streamed_body(resp)

    assert resp.status_code == status.HTTP_206_PARTIAL_CONTENT
    assert resp.streaming is True
    assert body == payload[:100]
    assert resp["Content-Range"] == f"bytes 0-99/{STREAMED_SIZE}"
    assert resp["Content-Length"] == "100"


@pytest.mark.parametrize("endpoint", ["download", "preview"])
def test_a_range_past_the_end_is_refused_before_any_streaming(auth_client, put, endpoint):
    put("f.txt", b"file content")

    resp = auth_client.get(f"/api/storage/{endpoint}/", {"path": "f.txt"}, HTTP_RANGE="bytes=99-")

    assert resp.status_code == status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE
    assert resp["Content-Range"] == "bytes */12"
    assert resp.streaming is False


@pytest.mark.parametrize("endpoint", ["download", "preview"])
def test_a_file_row_whose_object_is_gone_is_a_404_not_a_cut_off_200(auth_client, put, store, default_org, endpoint):
    put("f.txt", b"file content")
    store.delete(f"org_{default_org.id}/f.txt")

    resp = auth_client.get(f"/api/storage/{endpoint}/", {"path": "f.txt"})

    assert resp.status_code == status.HTTP_404_NOT_FOUND
    assert resp.streaming is False


@pytest.mark.parametrize("endpoint", ["download", "preview"])
def test_a_path_without_a_file_row_is_a_404(auth_client, endpoint):
    resp = auth_client.get(f"/api/storage/{endpoint}/", {"path": "ghost.txt"})

    assert resp.status_code == status.HTTP_404_NOT_FOUND
    assert resp.streaming is False


@pytest.mark.parametrize(
    ("range_header", "expected_status", "expected_body", "content_range"),
    [(None, 200, b"file content", None), ("bytes=0-3", 206, b"file", "bytes 0-3/12")],
    ids=["whole", "range"],
)
def test_a_reader_without_export_previews_but_cannot_download(
    client_with_files_bits, put, acme, range_header, expected_status, expected_body, content_range
):
    put("f.txt", b"file content", org=acme)
    reader = client_with_files_bits(Permission.READ)
    headers = {"HTTP_RANGE": range_header} if range_header else {}

    download = reader.get("/api/storage/download/", {"path": "f.txt"}, **headers)
    preview = reader.get("/api/storage/preview/", {"path": "f.txt"}, **headers)

    assert download.status_code == status.HTTP_403_FORBIDDEN
    assert preview.status_code == expected_status
    assert _body(preview) == expected_body
    assert preview["Content-Disposition"] == 'inline; filename="f.txt"'
    assert preview["Accept-Ranges"] == "bytes"
    if content_range is not None:
        assert preview["Content-Range"] == content_range


def test_a_reader_with_export_downloads_as_an_attachment(client_with_files_bits, put, acme):
    put("f.txt", b"file content", org=acme)
    exporter = client_with_files_bits(Permission.READ | Permission.EXPORT)

    resp = exporter.get("/api/storage/download/", {"path": "f.txt"})

    assert resp.status_code == status.HTTP_200_OK
    assert _body(resp) == b"file content"
    assert resp["Content-Disposition"] == 'attachment; filename="f.txt"'


def test_download_zip_packs_the_folder(auth_client, put):
    put("folder/a.txt", b"A")
    put("folder/sub/b.txt", b"B")

    resp = auth_client.post("/api/storage/download-zip/", {"paths": ["folder"]}, format="json")

    assert resp.status_code == status.HTTP_200_OK
    assert resp["Content-Disposition"] == 'attachment; filename="folder.zip"'
    archive = zipfile.ZipFile(io.BytesIO(_body(resp)))
    files = {name: archive.read(name) for name in archive.namelist() if not name.endswith("/")}
    assert sorted(files.values()) == [b"A", b"B"]


def test_download_zip_is_a_streaming_zip_response(auth_client, put):
    put("folder/a.txt", b"A")

    resp = auth_client.post("/api/storage/download-zip/", {"paths": ["folder"]}, format="json")

    assert resp.status_code == status.HTTP_200_OK
    assert resp.streaming is True
    assert resp["Content-Type"] == "application/zip"
    assert resp["Content-Disposition"] == 'attachment; filename="folder.zip"'
    archive = zipfile.ZipFile(io.BytesIO(streamed_body(resp)))
    assert archive.read("a.txt") == b"A"


def test_download_zip_with_repeated_and_nested_paths_has_each_file_once(auth_client, put):
    put("folder/a.txt", b"A")
    put("folder/sub/b.txt", b"B")

    resp = auth_client.post(
        "/api/storage/download-zip/",
        {"paths": ["folder", "folder", "folder/sub", "folder/a.txt"]},
        format="json",
    )

    assert resp.status_code == status.HTTP_200_OK
    names = zipfile.ZipFile(io.BytesIO(_body(resp))).namelist()
    assert sorted(name for name in names if not name.endswith("/")) == [
        "folder/a.txt",
        "folder/sub/b.txt",
    ]


def test_download_zip_of_a_missing_path_is_a_400_on_paths_before_streaming(auth_client):
    resp = auth_client.post("/api/storage/download-zip/", {"paths": ["ghost"]}, format="json")

    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert resp.streaming is False
    assert "paths" in details_by_attr(resp.json())


def test_download_zip_with_more_than_1000_paths_is_a_400_on_the_cap(auth_client, put):
    put("a.txt", b"A")

    resp = auth_client.post(
        "/api/storage/download-zip/", {"paths": ["a.txt"] * 1001}, format="json"
    )

    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    details = details_by_attr(resp.json())["paths"]
    assert any("1000" in detail for detail in details)


def test_download_zip_accepts_exactly_1000_paths(auth_client, put):
    put("a.txt", b"A")

    resp = auth_client.post(
        "/api/storage/download-zip/", {"paths": ["a.txt"] * 1000}, format="json"
    )

    assert resp.status_code == status.HTTP_200_OK
    assert zipfile.ZipFile(io.BytesIO(_body(resp))).namelist() == ["a.txt"]


def test_download_zip_over_the_entry_limit_is_a_400_and_reads_no_object(
    auth_client, put, store, settings
):
    settings.MAX_ARCHIVE_ENTRIES = 2
    for name in ("a.txt", "b.txt", "c.txt"):
        put(f"folder/{name}")

    with (
        patch.object(store, "download") as download,
        patch.object(store, "iter_object") as iter_object,
    ):
        resp = auth_client.post("/api/storage/download-zip/", {"paths": ["folder"]}, format="json")

    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    download.assert_not_called()
    iter_object.assert_not_called()


@pytest.mark.parametrize(
    ("url", "body"),
    [
        ("/api/storage/download-zip/", {"paths": ["ghost"]}),
        ("/api/storage/rename/", {"from_path": "ghost.txt", "to_path": "new.txt"}),
    ],
    ids=["download-zip", "rename"],
)
def test_a_missing_source_is_a_400(auth_client, url, body):
    assert auth_client.post(url, body, format="json").status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.parametrize(
    ("method", "url", "body"),
    [
        ("get", "/api/storage/list/", {"path": "../../etc/passwd"}),
        ("post", "/api/storage/move/", {"from_path": "../../etc/passwd", "to_path": "docs"}),
        ("post", "/api/storage/move/", {"from_path": "a.txt", "to_path": "../../etc"}),
        ("post", "/api/storage/rename/", {"from_path": "a.txt", "to_path": "evil.exe"}),
    ],
    ids=["list-traversal", "move-from-traversal", "move-to-traversal", "rename-to-executable"],
)
def test_a_path_escaping_the_org_folder_or_naming_an_executable_is_a_400(
    auth_client, put, store, default_org, method, url, body
):
    put("a.txt")
    extra = {} if method == "get" else {"format": "json"}

    resp = getattr(auth_client, method)(url, body, **extra)

    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert _exists(store, default_org, "a.txt")
    assert not _exists(store, default_org, "evil.exe")


def test_rename_moves_the_file(auth_client, put, store, default_org):
    put("old.txt")

    resp = auth_client.post("/api/storage/rename/", {"from_path": "old.txt", "to_path": "new.txt"}, format="json")

    assert resp.status_code == status.HTTP_200_OK
    assert (_exists(store, default_org, "old.txt"), _exists(store, default_org, "new.txt")) == (False, True)


@pytest.mark.parametrize(("action", "source_kept"), [("move", False), ("copy", True)])
def test_move_and_copy_within_the_org(auth_client, put, store, default_org, action, source_kept):
    put("a.txt")
    auth_client.post("/api/storage/mkdir/", {"path": "dest"}, format="json")

    resp = auth_client.post(f"/api/storage/{action}/", {"from_path": "a.txt", "to_path": "dest"}, format="json")

    assert resp.status_code == status.HTTP_200_OK
    assert _exists(store, default_org, "dest/a.txt")
    assert _exists(store, default_org, "a.txt") is source_kept


def test_a_folder_cannot_be_renamed_into_its_own_subfolder(auth_client, put, store, default_org):
    put("docs/sub/a.txt")

    resp = auth_client.post("/api/storage/rename/", {"from_path": "docs", "to_path": "docs/sub/docs"}, format="json")

    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert _exists(store, default_org, "docs/sub/a.txt")


@pytest.mark.parametrize("destination", ["docs", "docs/sub/deeper"])
def test_a_folder_cannot_be_moved_into_itself_or_a_subfolder(auth_client, put, store, default_org, destination):
    put("docs/a.txt")
    put("docs/sub/deeper/b.txt")

    resp = auth_client.post("/api/storage/move/", {"from_path": "docs", "to_path": destination}, format="json")

    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert _exists(store, default_org, "docs/a.txt")
    assert _exists(store, default_org, "docs/sub/deeper/b.txt")


def test_a_folder_can_be_moved_into_a_sibling_sharing_its_name_prefix(auth_client, put, store, default_org):
    put("docs/a.txt")
    put("docs-archive/keep.txt")

    resp = auth_client.post("/api/storage/move/", {"from_path": "docs", "to_path": "docs-archive"}, format="json")

    assert resp.status_code == status.HTTP_200_OK, resp.data
    assert _exists(store, default_org, "docs-archive/docs/a.txt")


@pytest.mark.parametrize(("action", "source_kept"), [("move", False), ("copy", True)])
def test_move_and_copy_across_orgs_for_a_superadmin(
    superadmin_client_with_org, put, store, default_org, action, source_kept
):
    other_org = Organization.objects.create(name="other-org")
    put("a.txt", b"payload")

    resp = superadmin_client_with_org.post(
        f"/api/storage/{action}/",
        {"from_path": "a.txt", "to_path": "inbox", "source_org_id": default_org.id, "destination_org_id": other_org.id},
        format="json",
    )

    assert resp.status_code == status.HTTP_200_OK
    assert [store.download(key) for key in store.list_all_keys(f"org_{other_org.id}")] == [b"payload"]
    assert _exists(store, default_org, "a.txt") is source_kept


def _key_client(issue_api_key, user, org):
    raw_key, _ = issue_api_key(user=user, org=org)
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=raw_key)
    return client


@pytest.mark.parametrize("action", ["move", "copy"])
def test_a_superadmin_api_key_may_not_transfer_across_orgs(
    issue_api_key, superadmin_user, put, store, default_org, action
):
    other_org = Organization.objects.create(name="other-org")
    put("a.txt", b"payload")

    resp = _key_client(issue_api_key, superadmin_user, default_org).post(
        f"/api/storage/{action}/",
        {"from_path": "a.txt", "to_path": "inbox", "source_org_id": default_org.id, "destination_org_id": other_org.id},
        format="json",
    )

    assert resp.status_code == status.HTTP_403_FORBIDDEN, resp.data
    assert resp.data["errors"][0]["code"] == "permission_denied"
    assert store.list_all_keys(f"org_{other_org.id}") == []
    assert _exists(store, default_org, "a.txt")


@pytest.mark.parametrize(("action", "source_kept"), [("move", False), ("copy", True)])
def test_an_api_key_may_transfer_within_its_org(
    issue_api_key, regular_user, put, store, default_org, action, source_kept
):
    put("a.txt")
    client = _key_client(issue_api_key, regular_user, default_org)
    client.post("/api/storage/mkdir/", {"path": "dest"}, format="json")

    resp = client.post(f"/api/storage/{action}/", {"from_path": "a.txt", "to_path": "dest"}, format="json")

    assert resp.status_code == status.HTTP_200_OK, resp.data
    assert _exists(store, default_org, "dest/a.txt")
    assert _exists(store, default_org, "a.txt") is source_kept


@pytest.mark.parametrize("action", ["move", "copy"])
@pytest.mark.parametrize(
    ("org_ids", "rejected_field"),
    [
        ({"source_org_id": "active"}, "destination_org_id"),
        ({"destination_org_id": "other"}, "source_org_id"),
        ({"source_org_id": "other", "destination_org_id": None}, "destination_org_id"),
        ({"source_org_id": "active", "destination_org_id": "active"}, "destination_org_id"),
        ({"source_org_id": "other", "destination_org_id": "other"}, "destination_org_id"),
        ({"source_org_id": 0, "destination_org_id": "other"}, "source_org_id"),
    ],
    ids=["only-source", "only-destination", "destination-null", "same-active-org", "same-other-org", "org-id-zero"],
)
def test_a_transfer_naming_not_two_different_orgs_is_a_400_and_touches_nothing(
    superadmin_client_with_org, put, store, default_org, action, org_ids, rejected_field
):
    other_org = Organization.objects.create(name="other-org")
    orgs = {"active": default_org.id, "other": other_org.id}
    put("a.txt")
    put("a.txt", org=other_org)

    resp = superadmin_client_with_org.post(
        f"/api/storage/{action}/",
        {"from_path": "a.txt", "to_path": "moved.txt", **{key: orgs.get(value, value) for key, value in org_ids.items()}},
        format="json",
    )

    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert resp.data["errors"][0]["attr"] == rejected_field
    for org in (default_org, other_org):
        assert (_exists(store, org, "a.txt"), _exists(store, org, "moved.txt")) == (True, False)


def test_mkdir_creates_the_folder(auth_client, store, default_org):
    resp = auth_client.post("/api/storage/mkdir/", {"path": "new_folder"}, format="json")

    assert resp.status_code == status.HTTP_201_CREATED
    assert _exists(store, default_org, "new_folder/")


def test_mkdir_on_an_existing_path_is_409(auth_client, store, default_org):
    assert auth_client.post("/api/storage/mkdir/", {"path": "taken"}, format="json").status_code == 201

    resp = auth_client.post("/api/storage/mkdir/", {"path": "taken"}, format="json")

    assert resp.status_code == status.HTTP_409_CONFLICT
    assert error_codes(resp.json()) == ["storage_path_exists"]
    assert details_by_attr(resp.json()) == {None: ["Path already exists: taken"]}


def test_files_page_usage_lists_flows_through_node_lists_and_surfaces(auth_client, put, default_org):
    put("f.txt")
    storage_file = StorageFile.objects.get(org=default_org, path="f.txt")
    through_a_list = Graph.objects.create(name="through-a-list", org=default_org)
    _listing_node(through_a_list, storage_file)
    through_a_surface = Graph.objects.create(name="through-a-surface", org=default_org)
    task_node = TaskNode.objects.create(graph=through_a_surface, node_name="task")
    InlineSurfaceStorageItem.objects.create(
        inline_surface=InlineSurface.objects.create(task_node=task_node), storage_file=storage_file
    )
    through_a_shared_surface = Graph.objects.create(name="through-a-shared-surface", org=default_org)
    shared = Surface.objects.create(org=default_org, name="Shared files")
    SurfaceStorageItem.objects.create(surface=shared, storage_file=storage_file, can_view="allow")
    AgentNode.objects.create(graph=through_a_shared_surface, node_name="agent").surface_list.set([shared])
    # Only live nodes and live surfaces count: a binned node's list or surface is not a use.
    binned_surface_flow = Graph.objects.create(name="binned-surface", org=default_org)
    binned_surface = Surface.objects.create(org=default_org, name="Binned files")
    SurfaceStorageItem.objects.create(surface=binned_surface, storage_file=storage_file, can_view="allow")
    AgentNode.objects.create(graph=binned_surface_flow, node_name="agent").surface_list.set([binned_surface])
    Surface.objects.filter(pk=binned_surface.pk).update(active=False, soft_deleted_at=timezone.now())
    binned_node_flow = Graph.objects.create(name="binned-node", org=default_org)
    binned = _listing_node(binned_node_flow, storage_file)
    PythonNode.objects.filter(pk=binned.pk).update(active=False, soft_deleted_at=timezone.now())

    resp = auth_client.get("/api/storage/info/", {"path": "f.txt"})

    assert resp.status_code == status.HTTP_200_OK
    assert sorted(resp.data["graphs"], key=lambda graph: graph["name"]) == [
        {"id": through_a_list.id, "name": "through-a-list"},
        {"id": through_a_shared_surface.id, "name": "through-a-shared-surface"},
        {"id": through_a_surface.id, "name": "through-a-surface"},
    ]


def test_removed_endpoints_are_404(auth_client, put, default_org):
    put("f.txt")
    graph = Graph.objects.create(name="flow", org=default_org)
    body = {"paths": ["f.txt"], "graph_ids": [graph.id]}

    answers = [
        auth_client.post("/api/storage/add-to-graph/", body, format="json").status_code,
        auth_client.delete("/api/storage/remove-from-graph/", body, format="json").status_code,
        auth_client.get("/api/storage/graph-files/", {"graph_id": graph.id}).status_code,
    ]

    assert answers == [status.HTTP_404_NOT_FOUND] * 3


class TestTree:
    def test_tree_returns_the_nested_folder(self, auth_client, put):
        put("reports/q1.pdf", b"x" * 10)
        put("reports/2025/summary.txt")

        resp = auth_client.get("/api/storage/tree/", {"path": "reports"})

        assert resp.status_code == status.HTTP_200_OK
        assert resp.data["truncated"] is False
        tree = resp.data["tree"]
        assert tree["name"] == "reports"
        assert [(child["name"], child["children"] is None) for child in tree["children"]] == [
            ("2025", False),
            ("q1.pdf", True),
        ]

    def test_tree_stops_at_max_depth(self, auth_client, put):
        put("a/b/c/d.txt")

        resp = auth_client.get("/api/storage/tree/", {"path": "a", "max_depth": 1})

        (b,) = resp.data["tree"]["children"]
        assert (b["name"], b["children"]) == ("b", [])

    @pytest.mark.parametrize(("path", "expected_status"), [("nope", 404), ("f.txt", 400)], ids=["missing", "a-file"])
    def test_tree_needs_an_existing_folder(self, auth_client, put, path, expected_status):
        put("f.txt")

        assert auth_client.get("/api/storage/tree/", {"path": path}).status_code == expected_status


class TestFilesByIds:
    def test_returns_this_orgs_files_and_omits_missing_or_foreign_ids(self, auth_client, default_org):
        own = StorageFile.objects.create(org=default_org, path="reports/q1.pdf", name="q1.pdf", size=100)
        other_org = Organization.objects.create(name="other-org")
        foreign = StorageFile.objects.create(org=other_org, path="foreign.txt", name="foreign.txt")

        resp = auth_client.get("/api/storage/files/", {"ids": f"{own.id},{foreign.id},999999"})

        assert resp.status_code == status.HTTP_200_OK
        assert [(item["id"], item["path"], item["name"], item["size"]) for item in resp.data] == [
            (own.id, "reports/q1.pdf", "q1.pdf", 100)
        ]

    def test_rejects_a_non_numeric_id(self, auth_client):
        assert auth_client.get("/api/storage/files/", {"ids": "1,abc"}).status_code == status.HTTP_400_BAD_REQUEST


class TestSearch:
    def test_search_pages_case_insensitive_matches_under_the_path(self, auth_client, put):
        for name in ("reports/q1_report.pdf", "reports/q2_report.pdf", "archive/old_report.txt", "notes.txt"):
            put(name)

        resp = auth_client.get("/api/storage/search/", {"q": "REPORT", "path": "reports/", "limit": 1, "offset": 1})

        assert resp.status_code == status.HTTP_200_OK
        assert (resp.data["total"], resp.data["offset"], resp.data["limit"]) == (2, 1, 1)
        assert len(resp.data["results"]) == 1
        assert resp.data["results"][0]["path"].startswith("reports/")

    @pytest.mark.parametrize(
        "params", [{"q": "r"}, {"q": "rep", "limit": 999}], ids=["short-query", "limit-over-max"]
    )
    def test_search_rejects_bad_parameters(self, auth_client, params):
        assert auth_client.get("/api/storage/search/", params).status_code == status.HTTP_400_BAD_REQUEST


def test_a_file_recorded_by_a_sandbox_mutation_is_listed(auth_client, default_org):
    """The sandbox's storage-mutation handler records files through StorageFileSync.on_upload."""
    StorageFileSync.on_upload(default_org.id, "gen/out.txt")

    resp = auth_client.get("/api/storage/list/", {"path": "gen"})

    assert resp.status_code == status.HTTP_200_OK
    assert [item["name"] for item in resp.data["items"]] == ["out.txt"]


class TestUsage:
    """POST /api/storage/usage/: what deleting the paths would unlink."""

    URL = "/api/storage/usage/"
    NOTHING = {"used": False, "items": []}

    @staticmethod
    def _file(org, path):
        return StorageFile.objects.get(org=org, path=path)

    @staticmethod
    def _link_graph(graph, storage_file):
        _listing_node(graph, storage_file)

    def _usage(self, client, *paths):
        resp = client.post(self.URL, {"paths": list(paths)}, format="json")
        assert resp.status_code == status.HTTP_200_OK
        return resp.data

    def test_a_file_linked_to_a_flow(self, auth_client, put, default_org):
        put("f.txt")
        graph = Graph.objects.create(name="my-flow", org=default_org)
        self._link_graph(graph, self._file(default_org, "f.txt"))

        assert self._usage(auth_client, "f.txt") == {
            "flows": {"used": True, "items": [{"id": graph.id, "name": "my-flow"}]},
            "surfaces": self.NOTHING,
            "agents": self.NOTHING,
        }

    @pytest.mark.parametrize(("model", "list_field"), NODE_MACHINES, ids=NODE_MACHINE_IDS)
    def test_delete_warning_counts_node_list_usage(self, auth_client, put, default_org, model, list_field):
        put("f.txt")
        graph = Graph.objects.create(name="my-flow", org=default_org)
        node = _listing_node(graph, self._file(default_org, "f.txt"), model, list_field)
        assert self._usage(auth_client, "f.txt")["flows"]["items"] == [{"id": graph.id, "name": "my-flow"}]

        model.objects.filter(pk=node.pk).update(active=False, soft_deleted_at=timezone.now())

        assert self._usage(auth_client, "f.txt")["flows"] == self.NOTHING

    def test_a_folder_reports_the_links_of_nested_files(self, auth_client, put, default_org):
        put("docs/deep/a.txt")
        graph = Graph.objects.create(name="my-flow", org=default_org)
        self._link_graph(graph, self._file(default_org, "docs/deep/a.txt"))

        data = self._usage(auth_client, "docs")

        assert data["flows"] == {"used": True, "items": [{"id": graph.id, "name": "my-flow"}]}

    def test_a_folder_reports_a_link_on_its_own_row(self, auth_client, default_org):
        assert auth_client.post("/api/storage/mkdir/", {"path": "docs"}, format="json").status_code == 201
        graph = Graph.objects.create(name="my-flow", org=default_org)
        self._link_graph(graph, self._file(default_org, "docs/"))

        assert self._usage(auth_client, "docs/")["flows"]["used"] is True

    def test_a_sibling_sharing_the_name_prefix_is_not_in_the_folder(self, auth_client, put, default_org):
        put("docs2/a.txt")
        graph = Graph.objects.create(name="my-flow", org=default_org)
        self._link_graph(graph, self._file(default_org, "docs2/a.txt"))

        assert self._usage(auth_client, "docs")["flows"] == self.NOTHING

    def test_several_paths_list_a_flow_once_and_sort_by_name(self, auth_client, put, default_org):
        put("a.txt")
        put("b.txt")
        zulu = Graph.objects.create(name="zulu", org=default_org)
        alpha = Graph.objects.create(name="alpha", org=default_org)
        for graph in (zulu, alpha):
            self._link_graph(graph, self._file(default_org, "a.txt"))
            self._link_graph(graph, self._file(default_org, "b.txt"))

        items = self._usage(auth_client, "a.txt", "b.txt")["flows"]["items"]

        assert items == [
            {"id": alpha.id, "name": "alpha"},
            {"id": zulu.id, "name": "zulu"},
        ]

    def test_a_missing_path_reports_nothing_as_a_delete_of_it_is_a_no_op(self, auth_client):
        assert self._usage(auth_client, "ghost.txt") == {
            "flows": self.NOTHING,
            "surfaces": self.NOTHING,
            "agents": self.NOTHING,
        }

    def test_a_binned_flow_is_not_counted(self, auth_client, put, default_org):
        put("f.txt")
        graph = Graph.objects.create(name="my-flow", org=default_org)
        self._link_graph(graph, self._file(default_org, "f.txt"))
        graph.delete()

        assert self._usage(auth_client, "f.txt")["flows"] == self.NOTHING

    def test_a_binned_file_is_not_counted(self, auth_client, put, default_org):
        put("f.txt")
        graph = Graph.objects.create(name="my-flow", org=default_org)
        self._link_graph(graph, self._file(default_org, "f.txt"))
        StorageFile.objects.filter(org=default_org, path="f.txt").update(
            active=False, soft_deleted_at=timezone.now()
        )

        assert self._usage(auth_client, "f.txt")["flows"] == self.NOTHING

    def test_a_flow_of_another_org_is_not_reported(self, auth_client, put, default_org, second_org):
        put("f.txt")
        foreign_graph = Graph.objects.create(name="foreign-flow", org=second_org)
        self._link_graph(foreign_graph, self._file(default_org, "f.txt"))

        assert self._usage(auth_client, "f.txt")["flows"] == {"used": False, "items": []}

    def test_the_caller_cannot_probe_another_orgs_files(self, auth_client, put, second_org):
        put("secret.txt", org=second_org)
        foreign_graph = Graph.objects.create(name="foreign-flow", org=second_org)
        self._link_graph(foreign_graph, self._file(second_org, "secret.txt"))

        assert self._usage(auth_client, "secret.txt")["flows"] == self.NOTHING

    @pytest.mark.parametrize(
        ("other_permissions", "visible"),
        [({ResourceType.FLOWS: Permission.READ}, True), ({}, False)],
        ids=["with-flows-read", "without-flows-read"],
    )
    def test_flow_ids_need_flows_read_but_names_and_used_do_not(
        self, make_files_reader_client, put, default_org, other_permissions, visible
    ):
        put("f.txt")
        graph = Graph.objects.create(name="secret-flow", org=default_org)
        self._link_graph(graph, self._file(default_org, "f.txt"))

        data = self._usage(make_files_reader_client(other_permissions), "f.txt")

        assert data["flows"] == {
            "used": True,
            # A flow is always named; its id only to a caller who can view it.
            "items": [{"id": graph.id if visible else None, "name": "secret-flow"}],
        }

    @pytest.mark.parametrize(
        ("other_permissions", "visible"),
        [({ResourceType.SURFACES: Permission.READ}, True), ({}, False)],
        ids=["with-surfaces-read", "without-surfaces-read"],
    )
    def test_surface_names_need_surfaces_read_but_used_does_not(
        self, make_files_reader_client, put, default_org, other_permissions, visible
    ):
        put("f.txt")
        surface = Surface.objects.create(name="my-surface", org=default_org)
        SurfaceStorageItem.objects.create(surface=surface, storage_file=self._file(default_org, "f.txt"))

        data = self._usage(make_files_reader_client(other_permissions), "f.txt")

        assert data["surfaces"] == {
            "used": True,
            "items": [{"id": surface.id, "name": "my-surface"}] if visible else [],
        }
        assert data["flows"] == self.NOTHING
        assert data["agents"] == self.NOTHING

    def test_a_binned_surface_is_not_counted(self, auth_client, put, default_org):
        put("f.txt")
        surface = Surface.objects.create(name="my-surface", org=default_org)
        SurfaceStorageItem.objects.create(surface=surface, storage_file=self._file(default_org, "f.txt"))
        surface.delete()

        assert self._usage(auth_client, "f.txt")["surfaces"] == self.NOTHING

    @pytest.fixture
    def agent_nodes(self, default_org):
        """A task node and an agent node of one flow, each running its own agent."""
        graph = Graph.objects.create(name="inline-flow", org=default_org)
        task_agent = AgentDefinition.objects.create(org=default_org, name="task-agent")
        node_agent = AgentDefinition.objects.create(org=default_org, name="node-agent")
        task_node = TaskNode.objects.create(graph=graph, node_name="task", agent_definition=task_agent)
        agent_node = AgentNode.objects.create(graph=graph, node_name="agent", agent_definition=node_agent)
        return task_node, agent_node

    @pytest.mark.parametrize("node_kind", ["task", "agent"])
    @pytest.mark.parametrize(
        ("other_permissions", "visible"),
        [({ResourceType.AGENTS: Permission.READ}, True), ({}, False)],
        ids=["with-agents-read", "without-agents-read"],
    )
    def test_agent_ids_need_agents_read_but_names_and_used_do_not(
        self, make_files_reader_client, put, default_org, agent_nodes, node_kind, other_permissions, visible
    ):
        put("f.txt")
        storage_file = self._file(default_org, "f.txt")
        task_node, agent_node = agent_nodes
        if node_kind == "task":
            surface = InlineSurface.objects.create(task_node=task_node)
            InlineSurfaceStorageItem.objects.create(inline_surface=surface, storage_file=storage_file)
            agent = task_node.agent_definition
        else:
            surface = AgentInlineSurface.objects.create(agent_node=agent_node)
            AgentInlineSurfaceStorageItem.objects.create(agent_inline_surface=surface, storage_file=storage_file)
            agent = agent_node.agent_definition

        data = self._usage(make_files_reader_client(other_permissions), "f.txt")

        assert data["agents"] == {
            "used": True,
            "items": [{"id": agent.id if visible else None, "name": agent.name}],
        }
        assert data["surfaces"] == self.NOTHING

    def test_an_agent_running_two_linked_nodes_is_listed_once(self, auth_client, put, default_org, agent_nodes):
        put("f.txt")
        storage_file = self._file(default_org, "f.txt")
        task_node, agent_node = agent_nodes
        shared_agent = task_node.agent_definition
        AgentNode.objects.filter(pk=agent_node.pk).update(agent_definition=shared_agent)
        InlineSurfaceStorageItem.objects.create(
            inline_surface=InlineSurface.objects.create(task_node=task_node), storage_file=storage_file
        )
        AgentInlineSurfaceStorageItem.objects.create(
            agent_inline_surface=AgentInlineSurface.objects.create(agent_node=agent_node), storage_file=storage_file
        )

        assert self._usage(auth_client, "f.txt")["agents"] == {
            "used": True,
            "items": [{"id": shared_agent.id, "name": "task-agent"}],
        }

    @pytest.mark.parametrize("node_kind", ["task", "agent"])
    @pytest.mark.parametrize(
        ("other_permissions", "visible"),
        [({ResourceType.FLOWS: Permission.READ}, True), ({}, False)],
        ids=["with-flows-read", "without-flows-read"],
    )
    def test_a_link_on_a_node_without_an_agent_still_warns_through_its_flow(
        self, make_files_reader_client, put, default_org, agent_nodes, node_kind, other_permissions, visible
    ):
        put("f.txt")
        storage_file = self._file(default_org, "f.txt")
        task_node, agent_node = agent_nodes
        if node_kind == "task":
            TaskNode.objects.filter(pk=task_node.pk).update(agent_definition=None)
            InlineSurfaceStorageItem.objects.create(
                inline_surface=InlineSurface.objects.create(task_node=task_node), storage_file=storage_file
            )
        else:
            AgentNode.objects.filter(pk=agent_node.pk).update(agent_definition=None)
            AgentInlineSurfaceStorageItem.objects.create(
                agent_inline_surface=AgentInlineSurface.objects.create(agent_node=agent_node),
                storage_file=storage_file,
            )
        graph = task_node.graph

        data = self._usage(make_files_reader_client(other_permissions), "f.txt")

        assert data["flows"] == {
            "used": True,
            "items": [{"id": graph.id if visible else None, "name": "inline-flow"}],
        }
        assert data["agents"] == self.NOTHING

    def test_a_flow_linked_directly_and_through_nodes_is_listed_once(self, auth_client, put, default_org, agent_nodes):
        put("f.txt")
        storage_file = self._file(default_org, "f.txt")
        task_node, agent_node = agent_nodes
        graph = task_node.graph
        self._link_graph(graph, storage_file)
        InlineSurfaceStorageItem.objects.create(
            inline_surface=InlineSurface.objects.create(task_node=task_node), storage_file=storage_file
        )
        AgentInlineSurfaceStorageItem.objects.create(
            agent_inline_surface=AgentInlineSurface.objects.create(agent_node=agent_node), storage_file=storage_file
        )

        assert self._usage(auth_client, "f.txt")["flows"] == {
            "used": True,
            "items": [{"id": graph.id, "name": "inline-flow"}],
        }

    @pytest.mark.parametrize("node_kind", ["task", "agent"])
    def test_a_binned_node_is_not_counted_through_its_inline_link(
        self, auth_client, put, default_org, agent_nodes, node_kind
    ):
        put("f.txt")
        storage_file = self._file(default_org, "f.txt")
        task_node, agent_node = agent_nodes
        if node_kind == "task":
            InlineSurfaceStorageItem.objects.create(
                inline_surface=InlineSurface.objects.create(task_node=task_node), storage_file=storage_file
            )
            node = task_node
        else:
            AgentInlineSurfaceStorageItem.objects.create(
                agent_inline_surface=AgentInlineSurface.objects.create(agent_node=agent_node),
                storage_file=storage_file,
            )
            node = agent_node
        type(node).objects.filter(pk=node.pk).update(active=False, soft_deleted_at=timezone.now())

        data = self._usage(auth_client, "f.txt")

        assert data["flows"] == self.NOTHING
        assert data["agents"] == self.NOTHING

    def test_a_binned_flow_is_not_counted_through_inline_links(self, auth_client, put, default_org, agent_nodes):
        put("f.txt")
        task_node, _ = agent_nodes
        InlineSurfaceStorageItem.objects.create(
            inline_surface=InlineSurface.objects.create(task_node=task_node),
            storage_file=self._file(default_org, "f.txt"),
        )
        task_node.graph.delete()

        assert self._usage(auth_client, "f.txt")["flows"] == self.NOTHING

    def test_a_node_without_an_agent_or_with_a_binned_agent_reports_no_agent_but_its_flow(
        self, auth_client, put, default_org, agent_nodes
    ):
        put("f.txt")
        storage_file = self._file(default_org, "f.txt")
        task_node, agent_node = agent_nodes
        InlineSurfaceStorageItem.objects.create(
            inline_surface=InlineSurface.objects.create(task_node=task_node), storage_file=storage_file
        )
        AgentInlineSurfaceStorageItem.objects.create(
            agent_inline_surface=AgentInlineSurface.objects.create(agent_node=agent_node), storage_file=storage_file
        )
        TaskNode.objects.filter(pk=task_node.pk).update(agent_definition=None)
        agent_node.agent_definition.delete()

        data = self._usage(auth_client, "f.txt")

        assert data["agents"] == self.NOTHING
        assert data["flows"]["used"] is True

    def test_a_file_path_reports_only_that_file_not_a_folder_of_the_same_name(self, auth_client, default_org):
        file_row = StorageFile.objects.create(org=default_org, path="a", name="a", item_type="file", parent_path="")
        nested_row = StorageFile.objects.create(
            org=default_org, path="a/x", name="x", item_type="file", parent_path="a/"
        )
        file_flow = Graph.objects.create(name="file-flow", org=default_org)
        nested_flow = Graph.objects.create(name="nested-flow", org=default_org)
        self._link_graph(file_flow, file_row)
        self._link_graph(nested_flow, nested_row)

        assert self._usage(auth_client, "a")["flows"]["items"] == [{"id": file_flow.id, "name": "file-flow"}]

    def test_the_endpoint_treats_a_trailing_slash_as_the_file_as_delete_does(self, auth_client, put, default_org):
        put("f.txt")
        graph = Graph.objects.create(name="my-flow", org=default_org)
        self._link_graph(graph, self._file(default_org, "f.txt"))

        assert self._usage(auth_client, "f.txt/")["flows"]["used"] is True

    @pytest.mark.parametrize("node_kind", ["task", "agent"])
    def test_a_binned_inline_surface_on_a_live_node_is_not_counted(
        self, auth_client, put, default_org, agent_nodes, node_kind
    ):
        put("f.txt")
        storage_file = self._file(default_org, "f.txt")
        task_node, agent_node = agent_nodes
        if node_kind == "task":
            surface = InlineSurface.objects.create(task_node=task_node)
            InlineSurfaceStorageItem.objects.create(inline_surface=surface, storage_file=storage_file)
        else:
            surface = AgentInlineSurface.objects.create(agent_node=agent_node)
            AgentInlineSurfaceStorageItem.objects.create(agent_inline_surface=surface, storage_file=storage_file)
        type(surface).objects.filter(pk=surface.pk).update(active=False, soft_deleted_at=timezone.now())

        data = self._usage(auth_client, "f.txt")

        assert data["flows"] == self.NOTHING
        assert data["agents"] == self.NOTHING

    def test_a_caller_without_files_read_is_forbidden(self, default_org, django_user_model):
        role = Role.objects.create(name="Flows only", org=default_org, is_built_in=False)
        RolePermission.objects.create(role=role, resource_type=ResourceType.FLOWS.value, permissions=int(Permission.READ))
        user = django_user_model.objects.create_user(email="flows-only@example.com", password="StrongPass123!")
        OrganizationUser.objects.create(user=user, org=default_org, role=role)
        client = APIClient()
        client.force_authenticate(user=user)
        client.credentials(HTTP_X_ORGANIZATION_ID=str(default_org.id))

        assert client.post(self.URL, {"paths": ["f.txt"]}, format="json").status_code == status.HTTP_403_FORBIDDEN

    @pytest.mark.parametrize(("count", "expected_status"), [(500, 200), (501, 400)])
    def test_the_number_of_paths_is_capped(self, auth_client, count, expected_status):
        paths = [f"f{index}.txt" for index in range(count)]

        resp = auth_client.post(self.URL, {"paths": paths}, format="json")

        assert resp.status_code == expected_status

    def test_rejects_the_root_as_delete_does(self, auth_client):
        assert auth_client.post(self.URL, {"paths": ["/"]}, format="json").status_code == status.HTTP_400_BAD_REQUEST
