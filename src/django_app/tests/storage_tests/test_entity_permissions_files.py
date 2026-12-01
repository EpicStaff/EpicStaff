"""Per-item permissions on the storage endpoints: every operation is checked per path.

The custom role of each test holds Default Actions on files, and own rules on single
files and folders: a file takes its own rule, else the rule of the nearest folder above
it, else the Default Actions. Only the object store is replaced, by the in-memory backend.
"""

import io
import json
import zipfile
from unittest.mock import patch

import pytest
from asgiref.sync import sync_to_async
from django.db import connection
from django.test.utils import CaptureQueriesContext

from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.models import StorageFile
from tables.services.storage_service.db_sync import StorageFileSync
from tables.services.storage_service.manager import StorageManager
from tests.entity_permission_fixtures import client_of, give_rule, make_role, store
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.storage_tests.in_memory_backend import InMemoryStorageBackend
from tests.storage_tests.storage_writes import store_object, stream_upload

READ, CREATE, UPDATE, DELETE, EXPORT = (
    Permission.READ,
    Permission.CREATE,
    Permission.UPDATE,
    Permission.DELETE,
    Permission.EXPORT,
)
EVERY_FILE_ACTION = READ | CREATE | UPDATE | DELETE | EXPORT
FILES = ResourceType.FILES.value
STORAGE = "/api/storage"


@pytest.fixture
def backend():
    return InMemoryStorageBackend(organization_prefix="")


@pytest.fixture(autouse=True)
def view_manager(backend):
    with patch("tables.views.storage_views.get_storage_manager", return_value=StorageManager(backend)):
        yield


def member_of(django_user_model, org, role):
    user = django_user_model.objects.create_user(
        email=f"{role.name.lower()}@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=org, role=role)
    return user


def put(backend, org, *paths):
    """Store files with content (and their folders) as an upload does; return their rows."""
    for path in paths:
        store_object(backend, org.id, path, f"content of {path}".encode())
    return [StorageFile.objects.get(org=org, path=path) for path in paths]


def row(org, path):
    return StorageFile.objects.get(org=org, path=path)


def is_live(org, path):
    return StorageFile.objects.filter(org=org, path=path).exists()


def refused(*entries):
    return [
        {"entity_type": "file", "id": item.id, "name": item.name, "action": action}
        for item, action in entries
    ]


@pytest.fixture
def member(django_user_model, acme):
    """A client of a member whose role "Support" holds the given Default Actions on files."""

    def _make(default_actions):
        role = make_role(acme, "Support", **{FILES: int(default_actions)})
        return role, client_of(member_of(django_user_model, acme, role), acme)

    return _make


# ---- listing ----


@pytest.mark.django_db
def test_list_shows_pass_through_folder_as_limited(member, backend, acme):
    support, client = member(READ)
    put(backend, acme, "vault/deep/shown.csv", "vault/salaries.csv")
    give_rule(support, row(acme, "vault/"), 0)
    give_rule(support, row(acme, "vault/deep/shown.csv"), READ)

    root = client.get(f"{STORAGE}/list/", {"path": ""})
    vault = client.get(f"{STORAGE}/list/", {"path": "vault"})
    deep = client.get(f"{STORAGE}/list/", {"path": "vault/deep"})

    assert root.status_code == 200, root.content
    assert root.json()["items"] == [
        {
            "id": None,
            "name": "vault",
            "type": "folder",
            "size": 0,
            "modified": None,
            "is_empty": False,
            "created_by": None,
            "created_at": None,
            "last_edited_by": None,
            "last_edited_at": None,
            "limited": True,
            "upload_only": False,
        }
    ]
    assert [(item["name"], item["limited"]) for item in vault.json()["items"]] == [("deep", True)]
    assert [(item["id"], item["name"]) for item in deep.json()["items"]] == [
        (row(acme, "vault/deep/shown.csv").id, "shown.csv")
    ]


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("stream_backend")
async def test_drop_box_accepts_upload_and_lists_nothing_even_own_uploads(
    django_user_model, acme, backend
):
    def drop_box_member():
        role = make_role(acme, "Dropper", **{FILES: int(READ)})
        put(backend, acme, "inbox/earlier.csv")
        give_rule(role, row(acme, "inbox/"), CREATE)
        user = member_of(django_user_model, acme, role)
        return user, client_of(user, acme)

    user, client = await sync_to_async(drop_box_member)()

    upload = await stream_upload(user, acme, "inbox", "mine.csv")
    root = await sync_to_async(client.get)(f"{STORAGE}/list/", {"path": ""})
    inbox = await sync_to_async(client.get)(f"{STORAGE}/list/", {"path": "inbox"})
    tree = await sync_to_async(client.get)(f"{STORAGE}/tree/", {"path": ""})

    assert upload.status_code == 200, upload.text
    assert await StorageFile.objects.filter(org=acme, path="inbox/mine.csv").aexists()
    assert [
        (item["id"], item["name"], item["upload_only"], item["is_empty"])
        for item in root.json()["items"]
    ] == [(None, "inbox", True, True)]
    assert inbox.status_code == 200, inbox.content
    assert inbox.json()["items"] == []
    [inbox_node] = tree.json()["tree"]["children"]
    assert (inbox_node["name"], inbox_node["upload_only"], inbox_node["children"]) == (
        "inbox",
        True,
        [],
    )


# ---- uploads ----


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("stream_backend")
async def test_upload_clashing_with_a_hidden_file_gets_a_numbered_name(
    django_user_model, acme, backend
):
    def member_with_a_hidden_file():
        role = make_role(acme, "Support", **{FILES: int(EVERY_FILE_ACTION)})
        put(backend, acme, "reports/q1.csv")
        give_rule(role, row(acme, "reports/q1.csv"), 0)
        return member_of(django_user_model, acme, role)

    user = await sync_to_async(member_with_a_hidden_file)()

    response = await stream_upload(user, acme, "reports", "q1.csv", b"mine")

    assert response.status_code == 200, response.text
    assert response.json()["path"] == "reports/q1 #2.csv"
    assert backend.download(f"org_{acme.id}/reports/q1.csv") == b"content of reports/q1.csv"
    assert backend.download(f"org_{acme.id}/reports/q1 #2.csv") == b"mine"


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("stream_backend")
async def test_upload_stream_needs_create_on_the_target_folder(django_user_model, acme, backend):
    def member_with_one_folder_to_upload_into():
        # No Create by default: the folder rule alone opens the resource-type gate.
        role = make_role(acme, "Support", **{FILES: int(READ)})
        put(backend, acme, "inbox/a.csv", "outbox/b.csv")
        give_rule(role, row(acme, "inbox/"), READ | CREATE)
        return member_of(django_user_model, acme, role), row(acme, "outbox/")

    user, outbox = await sync_to_async(member_with_one_folder_to_upload_into)()

    into_inbox = await stream_upload(user, acme, "inbox", "new.csv")
    into_outbox = await stream_upload(user, acme, "outbox", "new.csv")
    into_root = await stream_upload(user, acme, "", "new.csv")

    assert into_inbox.status_code == 200, into_inbox.text
    assert into_outbox.status_code == 403, into_outbox.text
    # A rule on a folder may hold Create, so a refusal names it there.
    assert into_outbox.json()["denied_entities"] == refused((outbox, "create"))
    assert into_root.status_code == 403, into_root.text
    assert into_root.json()["denied_entities"] == []
    assert await StorageFile.objects.filter(org=acme, path="inbox/new.csv").aexists()
    assert not await StorageFile.objects.filter(org=acme, path="outbox/new.csv").aexists()
    assert not await StorageFile.objects.filter(org=acme, path="new.csv").aexists()


# ---- all or nothing on folders ----


@pytest.mark.django_db
def test_folder_delete_is_refused_when_one_item_inside_cannot_be_deleted(member, backend, acme):
    support, client = member(READ | DELETE)
    _, view_only, hidden = put(backend, acme, "reports/a.csv", "reports/b.csv", "reports/c.csv")
    give_rule(support, view_only, READ)
    give_rule(support, hidden, 0)

    response = client.delete(f"{STORAGE}/delete/", {"paths": ["reports"]}, format="json")

    assert response.status_code == 403, response.content
    assert response.json()["denied_entities"] == refused((view_only, "delete"))
    assert response.json()["hidden_denied_count"] == 1
    assert all(
        is_live(acme, path)
        for path in ("reports/", "reports/a.csv", "reports/b.csv", "reports/c.csv")
    )


@pytest.mark.django_db
def test_folder_move_is_all_or_nothing(member, backend, acme):
    support, client = member(READ | CREATE | UPDATE)
    _, view_only = put(backend, acme, "drafts/a.csv", "drafts/b.csv", "archive/keep.csv")[:2]
    give_rule(support, view_only, READ)

    response = client.post(
        f"{STORAGE}/move/", {"from_path": "drafts", "to_path": "archive"}, format="json"
    )

    assert response.status_code == 403, response.content
    assert response.json()["denied_entities"] == refused((view_only, "update"))
    assert is_live(acme, "drafts/a.csv") and is_live(acme, "drafts/b.csv")
    assert not StorageFile.objects.filter(org=acme, path__startswith="archive/drafts").exists()


@pytest.mark.django_db
def test_moved_file_keeps_its_own_rule_and_inherits_the_rest_from_the_new_place(
    member, backend, acme
):
    support, client = member(READ | CREATE | UPDATE)
    report, notes, _ = put(backend, acme, "inbox/report.csv", "inbox/notes.csv", "shared/x.csv")
    give_rule(support, report, READ | UPDATE)
    give_rule(support, row(acme, "shared/"), EVERY_FILE_ACTION)

    for name in ("report.csv", "notes.csv"):
        moved = client.post(
            f"{STORAGE}/move/", {"from_path": f"inbox/{name}", "to_path": "shared"}, format="json"
        )
        assert moved.status_code == 200, moved.content
    renamed = client.post(
        f"{STORAGE}/rename/",
        {"from_path": "shared/report.csv", "to_path": "shared/final.csv"},
        format="json",
    )
    delete_report = client.delete(f"{STORAGE}/delete/", {"paths": ["shared/final.csv"]}, format="json")
    delete_notes = client.delete(f"{STORAGE}/delete/", {"paths": ["shared/notes.csv"]}, format="json")

    assert renamed.status_code == 200, renamed.content
    # The row is the same one, so its own rule went with it and keeps Delete away.
    final = row(acme, "shared/final.csv")
    assert final.id == report.id
    assert delete_report.status_code == 403, delete_report.content
    assert delete_report.json()["denied_entities"] == refused((final, "delete"))
    # Without a rule of its own, the file now takes the rule of the folder it is in.
    assert delete_notes.status_code == 204, delete_notes.content
    assert not is_live(acme, "shared/notes.csv")


# ---- partial reads ----


@pytest.mark.django_db
def test_zip_of_a_folder_skips_what_cannot_be_exported(member, backend, acme):
    support, client = member(READ | EXPORT)
    _, view_only, hidden = put(backend, acme, "docs/a.csv", "docs/b.csv", "docs/c.csv")
    give_rule(support, view_only, READ)
    give_rule(support, hidden, 0)

    response = client.post(f"{STORAGE}/download-zip/", {"paths": ["docs"]}, format="json")

    assert response.status_code == 200, response.content
    assert zipfile.ZipFile(io.BytesIO(response.content)).namelist() == ["a.csv"]
    assert json.loads(response["X-Download-Manifest"]) == {
        "skipped": {"count": 1, "names": ["docs/b.csv"]}
    }


@pytest.mark.django_db
def test_search_never_returns_hidden_files(member, backend, acme):
    support, client = member(READ)
    store(acme, "alpha-report.csv", "secret/alpha-plan.csv")
    give_rule(support, row(acme, "secret/"), 0)

    response = client.get(f"{STORAGE}/search/", {"q": "alpha"})

    assert response.status_code == 200, response.content
    assert response.json()["total"] == 1
    assert [result["path"] for result in response.json()["results"]] == ["alpha-report.csv"]


@pytest.mark.django_db
def test_files_by_ids_omits_hidden_ids(member, acme):
    support, client = member(READ)
    shown, hidden = store(acme, "shown.csv", "hidden.csv")
    give_rule(support, hidden, 0)

    response = client.get(f"{STORAGE}/files/", {"ids": f"{shown.id},{hidden.id},999999"})

    assert response.status_code == 200, response.content
    assert [file["id"] for file in response.json()] == [shown.id]


# ---- hidden equals missing ----

HIDDEN_FILE = "payroll/salaries.csv"


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("method", "endpoint", "payload"),
    [
        ("get", "info", {"path": HIDDEN_FILE}),
        ("get", "preview", {"path": HIDDEN_FILE}),
        ("get", "download", {"path": HIDDEN_FILE}),
        ("get", "list", {"path": "payroll"}),
        ("get", "tree", {"path": "payroll"}),
        ("post", "download-zip", {"paths": [HIDDEN_FILE]}),
        ("post", "rename", {"from_path": HIDDEN_FILE, "to_path": "payroll/x.csv"}),
        ("post", "move", {"from_path": HIDDEN_FILE, "to_path": "open"}),
        ("post", "copy", {"from_path": HIDDEN_FILE, "to_path": "open"}),
        ("post", "usage", {"paths": [HIDDEN_FILE]}),
        ("delete", "delete", {"paths": [HIDDEN_FILE]}),
    ],
)
def test_info_of_a_hidden_path_equals_info_of_a_missing_path(
    member, backend, acme, method, endpoint, payload
):
    """Named for `info`; every endpoint that takes a path answers a hidden one the same way."""
    support, client = member(EVERY_FILE_ACTION)
    put(backend, acme, HIDDEN_FILE, "open/o.csv")
    give_rule(support, row(acme, "payroll/"), 0)

    def ask():
        payload_format = {} if method == "get" else {"format": "json"}
        return getattr(client, method)(f"{STORAGE}/{endpoint}/", payload, **payload_format)

    hidden = ask()
    still_there = is_live(acme, HIDDEN_FILE)
    StorageFile.objects.filter(org=acme, path__startswith="payroll").delete()
    missing = ask()

    assert still_there
    assert hidden.status_code == missing.status_code, hidden.content
    assert hidden.content == missing.content


@pytest.mark.django_db
def test_mkdir_in_a_hidden_folder_answers_as_in_a_missing_one(member, backend, acme):
    support, client = member(EVERY_FILE_ACTION)
    put(backend, acme, "payroll/salaries.csv")
    give_rule(support, row(acme, "payroll/"), 0)

    response = client.post(f"{STORAGE}/mkdir/", {"path": "payroll/2025"}, format="json")

    assert response.status_code == 201, response.content
    assert response.json() == {"path": "payroll #2/2025", "created": True}
    assert not is_live(acme, "payroll/2025/")


# ---- one set for the actions the cases above leave out ----


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("method", "endpoint", "payload_for", "action", "code"),
    [
        ("get", "download", lambda path: {"path": path}, EXPORT, "export"),
        ("post", "rename", lambda path: {"from_path": path, "to_path": f"{path}.old"}, UPDATE, "update"),
        ("post", "copy", lambda path: {"from_path": path, "to_path": "open"}, EXPORT, "export"),
    ],
)
def test_view_only_is_refused_by_name_and_the_action_passes(
    member, backend, acme, method, endpoint, payload_for, action, code
):
    support, client = member(READ | CREATE)
    view_only, with_the_action, _ = put(backend, acme, "a.csv", "b.csv", "open/o.csv")
    give_rule(support, with_the_action, READ | action)

    def ask(path):
        payload_format = {} if method == "get" else {"format": "json"}
        return getattr(client, method)(f"{STORAGE}/{endpoint}/", payload_for(path), **payload_format)

    without = ask("a.csv")
    with_it = ask("b.csv")

    assert without.status_code == 403, without.content
    assert without.json()["denied_entities"] == refused((view_only, code))
    assert with_it.status_code == 200, with_it.content


# ---- query count ----


@pytest.mark.django_db
def test_list_of_a_folder_with_500_files_uses_a_constant_number_of_queries(
    member, acme, django_assert_num_queries
):
    support, client = member(READ)
    StorageFileSync.on_bulk_upload(acme.id, files=[("small/only.csv", 1)], folders=[])
    StorageFileSync.on_bulk_upload(
        acme.id, files=[(f"big/{number:03d}.csv", 1) for number in range(500)], folders=[]
    )
    give_rule(support, row(acme, "big/007.csv"), 0)
    give_rule(support, row(acme, "big/"), READ | EXPORT)

    with CaptureQueriesContext(connection) as small_folder:
        client.get(f"{STORAGE}/list/", {"path": "small"})
    with django_assert_num_queries(len(small_folder)):
        response = client.get(f"{STORAGE}/list/", {"path": "big"})

    assert len(response.json()["items"]) == 499
