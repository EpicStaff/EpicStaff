"""Per-item permissions on the storage endpoints: every operation is checked per path.

The custom role of each test holds Default Actions on files, and own rules on single
files and folders: a file takes its own rule, else the rule of the nearest folder above
it, else the Default Actions. Only the object store is replaced, by the in-memory backend.
"""

import io
import json
import re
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
from tests.error_envelope import error_context, error_text
from tests.helpers import streamed_body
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
            "entity_actions_allowed": [],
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
    assert error_context(into_outbox.json())["denied_entities"] == refused((outbox, "create"))
    assert into_root.status_code == 403, into_root.text
    assert error_context(into_root.json())["denied_entities"] == []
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
    assert error_context(response.json())["denied_entities"] == refused((view_only, "delete"))
    assert error_context(response.json())["has_hidden_denied_entities"] is True
    assert all(
        is_live(acme, path)
        for path in ("reports/", "reports/a.csv", "reports/b.csv", "reports/c.csv")
    )


@pytest.mark.django_db
def test_folder_delete_refusal_names_twenty_items_inside_and_counts_the_rest(
    member, backend, acme
):
    support, client = member(READ | DELETE)
    inside = put(backend, acme, *(f"reports/{number:02}.csv" for number in range(23)))
    hidden = put(backend, acme, "reports/payroll.csv")[0]
    for item in inside:
        give_rule(support, item, READ)
    give_rule(support, hidden, 0)

    response = client.delete(f"{STORAGE}/delete/", {"paths": ["reports"]}, format="json")

    assert response.status_code == 403, response.content
    body = response.json()
    assert error_context(body)["denied_entities"] == refused(*((item, "delete") for item in inside[:20]))
    assert (error_context(body)["more_denied_count"], error_context(body)["has_hidden_denied_entities"]) == (3, True)
    assert "… and 3 more." in error_text(body)
    assert "It also affects some items you don't have access to." in error_text(body)
    assert is_live(acme, "reports/00.csv")


@pytest.mark.django_db
def test_deleting_several_folders_costs_the_queries_of_deleting_one(member, backend, acme):
    support, client = member(READ | DELETE)
    folders = [f"team-{number}" for number in range(5)]
    for folder in folders:
        give_rule(support, put(backend, acme, f"{folder}/a.csv", f"{folder}/b.csv")[1], READ)

    def refusal_of(paths):
        with CaptureQueriesContext(connection) as captured:
            response = client.delete(f"{STORAGE}/delete/", {"paths": paths}, format="json")
        assert response.status_code == 403, response.content
        return len(captured), error_context(response.json())["denied_entities"]

    refusal_of(folders[:1])  # Warms what a first request caches.
    one, named_for_one = refusal_of(folders[:1])
    several, named_for_several = refusal_of(folders)

    assert several == one
    assert len(named_for_one) == 1 and len(named_for_several) == len(folders)


@pytest.mark.django_db
def test_folder_move_is_all_or_nothing(member, backend, acme):
    support, client = member(READ | CREATE | UPDATE)
    _, view_only = put(backend, acme, "drafts/a.csv", "drafts/b.csv", "archive/keep.csv")[:2]
    give_rule(support, view_only, READ)

    response = client.post(
        f"{STORAGE}/move/", {"from_path": "drafts", "to_path": "archive"}, format="json"
    )

    assert response.status_code == 403, response.content
    assert error_context(response.json())["denied_entities"] == refused((view_only, "update"))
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
    assert error_context(delete_report.json())["denied_entities"] == refused((final, "delete"))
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
    assert zipfile.ZipFile(io.BytesIO(streamed_body(response))).namelist() == ["a.csv"]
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
# Inside a drop box nothing shows, a folder someone else made there included.
IN_A_DROP_BOX = "inbox/sub"


@pytest.fixture
def hidden_items(member, backend, acme):
    """A client whose role holds every action by default, a hidden folder and a drop box."""
    support, client = member(EVERY_FILE_ACTION)
    put(backend, acme, HIDDEN_FILE, f"{IN_A_DROP_BOX}/x.csv", "open/o.csv")
    give_rule(support, row(acme, "payroll/"), 0)
    give_rule(support, row(acme, "inbox/"), CREATE)
    return client


def ask(client, method, endpoint, payload):
    payload_format = {} if method == "get" else {"format": "json"}
    return getattr(client, method)(f"{STORAGE}/{endpoint}/", payload, **payload_format)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("method", "endpoint", "payload", "hidden_path"),
    [
        ("get", "info", {"path": HIDDEN_FILE}, "payroll"),
        ("get", "preview", {"path": HIDDEN_FILE}, "payroll"),
        ("get", "download", {"path": HIDDEN_FILE}, "payroll"),
        ("get", "list", {"path": "payroll"}, "payroll"),
        ("get", "tree", {"path": "payroll"}, "payroll"),
        ("get", "list", {"path": IN_A_DROP_BOX}, IN_A_DROP_BOX),
        ("get", "tree", {"path": IN_A_DROP_BOX}, IN_A_DROP_BOX),
        ("post", "download-zip", {"paths": [HIDDEN_FILE]}, "payroll"),
        ("post", "rename", {"from_path": HIDDEN_FILE, "to_path": "payroll/x.csv"}, "payroll"),
        ("post", "move", {"from_path": HIDDEN_FILE, "to_path": "open"}, "payroll"),
        ("post", "copy", {"from_path": HIDDEN_FILE, "to_path": "open"}, "payroll"),
        ("post", "usage", {"paths": [HIDDEN_FILE]}, "payroll"),
        ("delete", "delete", {"paths": [HIDDEN_FILE]}, "payroll"),
    ],
)
def test_a_hidden_path_answers_like_a_missing_one_on_every_endpoint(
    hidden_items, acme, method, endpoint, payload, hidden_path
):
    hidden = ask(hidden_items, method, endpoint, payload)
    still_there = is_live(acme, HIDDEN_FILE) and is_live(acme, f"{IN_A_DROP_BOX}/x.csv")
    StorageFile.objects.filter(org=acme, path__startswith=hidden_path).delete()
    missing = ask(hidden_items, method, endpoint, payload)

    assert still_there
    assert hidden.status_code == missing.status_code, hidden.content
    assert hidden.content == missing.content


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("endpoint", "payload", "status", "landed_at"),
    [
        ("mkdir", {"path": "payroll/2025"}, 201, "payroll #2/2025/"),
        # A rename needs the exact name: a hidden folder of it takes it as a file would.
        ("rename", {"from_path": "open/o.csv", "to_path": "payroll"}, 200, "payroll #2"),
        ("move", {"from_path": "open/o.csv", "to_path": "payroll"}, 200, "payroll #2/o.csv"),
        ("copy", {"from_path": "open/o.csv", "to_path": "payroll"}, 200, "payroll #2/o.csv"),
        ("mkdir", {"path": f"{IN_A_DROP_BOX}/2025"}, 201, "inbox/sub #2/2025/"),
    ],
)
def test_a_write_into_a_hidden_name_lands_next_to_it_under_a_numbered_name(
    hidden_items, acme, endpoint, payload, status, landed_at
):
    """As into a missing name it succeeds; the "#N" name is all it tells."""
    response = hidden_items.post(f"{STORAGE}/{endpoint}/", payload, format="json")

    assert response.status_code == status, response.content
    assert is_live(acme, landed_at)
    assert set(
        StorageFile.objects.filter(org=acme, path__startswith="payroll/").values_list(
            "path", flat=True
        )
    ) == {"payroll/", HIDDEN_FILE}


@pytest.mark.django_db
@pytest.mark.parametrize("endpoint", ["move", "copy"])
def test_items_moved_or_copied_into_one_hidden_folder_land_in_one_numbered_folder(
    hidden_items, backend, acme, endpoint
):
    """The destination is a folder the write goes into: the second write reuses "#2"."""
    put(backend, acme, "open/p.csv")
    for name in ("o.csv", "p.csv"):
        response = hidden_items.post(
            f"{STORAGE}/{endpoint}/", {"from_path": f"open/{name}", "to_path": "payroll"}, format="json"
        )
        assert response.status_code == 200, response.content

    assert is_live(acme, "payroll #2/o.csv") and is_live(acme, "payroll #2/p.csv")
    assert not StorageFile.objects.filter(org=acme, path__startswith="payroll #3").exists()


@pytest.mark.django_db
def test_writes_into_one_hidden_folder_land_in_one_numbered_folder(hidden_items, acme):
    for folder in ("payroll/a", "payroll/b"):
        response = hidden_items.post(f"{STORAGE}/mkdir/", {"path": folder}, format="json")
        assert response.status_code == 201, response.content

    assert is_live(acme, "payroll #2/a/") and is_live(acme, "payroll #2/b/")
    assert not StorageFile.objects.filter(org=acme, path__startswith="payroll #3").exists()


@pytest.mark.django_db
def test_a_write_skips_numbered_folders_the_caller_cannot_view_or_create_in(
    member, backend, acme
):
    support, client = member(EVERY_FILE_ACTION)
    put(backend, acme, HIDDEN_FILE, "payroll #2/x.csv", "payroll #3/y.csv")
    give_rule(support, row(acme, "payroll/"), 0)
    # One the caller may put things into but not view, and one they may view but not fill.
    give_rule(support, row(acme, "payroll #2/"), CREATE)
    give_rule(support, row(acme, "payroll #3/"), READ)

    response = client.post(f"{STORAGE}/mkdir/", {"path": "payroll/a"}, format="json")

    assert response.status_code == 201, response.content
    assert response.json()["path"] == "payroll #4/a"
    for guarded, only_child in (("payroll #2/", "payroll #2/x.csv"), ("payroll #3/", "payroll #3/y.csv")):
        assert set(
            StorageFile.objects.filter(org=acme, parent_path=guarded).values_list("path", flat=True)
        ) == {only_child}


@pytest.mark.django_db
def test_a_folder_made_at_a_hidden_name_gets_a_fresh_number(member, backend, acme):
    """A numbered folder that exists would refuse the mkdir, where a missing name takes it."""
    support, client = member(EVERY_FILE_ACTION)
    put(backend, acme, HIDDEN_FILE, "payroll #2/z.csv")
    give_rule(support, row(acme, "payroll/"), 0)

    response = client.post(f"{STORAGE}/mkdir/", {"path": "payroll"}, format="json")

    assert response.status_code == 201, response.content
    assert response.json() == {"path": "payroll #3", "created": True}


@pytest.mark.django_db
def test_zip_manifest_header_stays_within_2_kb_and_counts_every_skipped_file(
    member, backend, acme
):
    support, client = member(READ | EXPORT)
    long_name = "n" * 180
    paths = [f"docs/{number:02d}-{long_name}.csv" for number in range(30)]
    StorageFileSync.on_bulk_upload(acme.id, files=[(path, 1) for path in paths], folders=[])
    give_rule(support, row(acme, "docs/"), READ)

    response = client.post(f"{STORAGE}/download-zip/", {"paths": ["docs"]}, format="json")

    header = response["X-Download-Manifest"]
    manifest = json.loads(header)["skipped"]
    assert response.status_code == 200, response.content
    assert len(header.encode()) <= 2048
    assert manifest["count"] == 30
    assert 0 < len(manifest["names"]) < 30
    assert manifest["names"] == paths[: len(manifest["names"])]


@pytest.mark.django_db
def test_zip_of_one_file_without_export_is_refused_like_its_download(member, backend, acme):
    support, client = member(READ)
    report, exportable = put(backend, acme, "report.csv", "other.csv")
    # Export on another file opens the resource-type gate; the item decides.
    give_rule(support, exportable, READ | EXPORT)

    response = client.post(f"{STORAGE}/download-zip/", {"paths": ["report.csv"]}, format="json")

    assert response.status_code == 403, response.content
    assert error_context(response.json())["denied_entities"] == refused((report, "export"))


@pytest.mark.django_db
def test_copy_of_a_folder_leaves_out_what_the_caller_cannot_view(member, backend, acme):
    # No Export anywhere: a copy stays in the organization.
    support, client = member(READ | CREATE)
    _, view_only, hidden = put(backend, acme, "docs/a.csv", "docs/b.csv", "docs/c.csv")
    give_rule(support, view_only, READ)
    give_rule(support, hidden, 0)

    response = client.post(
        f"{STORAGE}/copy/", {"from_path": "docs", "to_path": "backup"}, format="json"
    )

    assert response.status_code == 200, response.content
    assert set(
        StorageFile.objects.filter(org=acme, path__startswith="backup/").values_list(
            "path", flat=True
        )
    ) == {"backup/", "backup/docs/", "backup/docs/a.csv", "backup/docs/b.csv"}
    assert not backend.exists(f"org_{acme.id}/backup/docs/c.csv")


@pytest.mark.django_db
def test_rename_into_another_folder_is_all_or_nothing_and_needs_create_there(
    member, backend, acme
):
    support, client = member(READ | CREATE | UPDATE)
    _, view_only, moving, _ = put(
        backend, acme, "drafts/a.csv", "drafts/b.csv", "c.csv", "locked/l.csv"
    )
    give_rule(support, view_only, READ)
    locked = row(acme, "locked/")
    give_rule(support, locked, READ)

    folder = client.post(
        f"{STORAGE}/rename/", {"from_path": "drafts", "to_path": "open/drafts"}, format="json"
    )
    into_locked = client.post(
        f"{STORAGE}/rename/", {"from_path": "c.csv", "to_path": "locked/c.csv"}, format="json"
    )

    assert folder.status_code == 403, folder.content
    assert error_context(folder.json())["denied_entities"] == refused((view_only, "update"))
    assert is_live(acme, "drafts/a.csv") and not is_live(acme, "open/drafts/")
    assert into_locked.status_code == 403, into_locked.content
    assert error_context(into_locked.json())["denied_entities"] == refused((locked, "create"))
    assert is_live(acme, moving.path)


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("stream_backend")
async def test_replacing_a_visible_file_by_upload_needs_edit_on_it(
    django_user_model, acme, backend
):
    def member_who_cannot_edit():
        role = make_role(acme, "Support", **{FILES: int(READ | CREATE)})
        [report] = put(backend, acme, "report.csv")
        return member_of(django_user_model, acme, role), report

    user, report = await sync_to_async(member_who_cannot_edit)()

    response = await stream_upload(user, acme, "", "report.csv", b"replaced")

    assert response.status_code == 403, response.text
    assert error_context(response.json())["denied_entities"] == refused((report, "update"))
    assert backend.download(f"org_{acme.id}/report.csv") == b"content of report.csv"


@pytest.mark.django_db
def test_moved_folder_keeps_its_own_rule(member, backend, acme):
    support, client = member(READ | CREATE | UPDATE)
    put(backend, acme, "team/x.csv", "archive/keep.csv")
    team = row(acme, "team/")
    give_rule(support, team, EVERY_FILE_ACTION)

    moved = client.post(f"{STORAGE}/move/", {"from_path": "team", "to_path": "archive"}, format="json")
    # Delete comes only from the folder's own rule; the default and `archive/` give none.
    deleted = client.delete(f"{STORAGE}/delete/", {"paths": ["archive/team/x.csv"]}, format="json")

    assert moved.status_code == 200, moved.content
    assert row(acme, "archive/team/").id == team.id
    assert deleted.status_code == 204, deleted.content
    assert not is_live(acme, "archive/team/x.csv")


# ---- one set for the actions the cases above leave out ----


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("method", "endpoint", "payload_for", "action", "code"),
    [
        ("get", "download", lambda path: {"path": path}, EXPORT, "export"),
        ("post", "rename", lambda path: {"from_path": path, "to_path": f"{path}.old"}, UPDATE, "update"),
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
    assert error_context(without.json())["denied_entities"] == refused((view_only, code))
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


def _ids_of(org, paths):
    return ",".join(str(row(org, path).id) for path in paths)


# The query string each page is asked with, given the paths of the files it should show.
STORAGE_PAGES = {
    "tree": ("tree", lambda org, paths: {"path": ""}),
    "search": ("search", lambda org, paths: {"q": "report"}),
    "files": ("files", lambda org, paths: {"ids": _ids_of(org, paths)}),
}


@pytest.mark.django_db
@pytest.mark.parametrize("page", STORAGE_PAGES)
def test_a_storage_page_under_file_rules_costs_no_query_per_item(member, acme, page):
    support, client = member(READ)
    url_path, params = STORAGE_PAGES[page]
    shown = ["docs/report-0.csv", "docs/report-1.csv"]
    store(acme, *shown, "hidden/report-h.csv")
    give_rule(support, row(acme, "docs/"), READ | EXPORT)
    give_rule(support, row(acme, "hidden/"), 0)
    give_rule(support, row(acme, "docs/report-1.csv"), READ)

    def queries_and_body_of(paths):
        query = params(acme, paths)
        with CaptureQueriesContext(connection) as captured:
            response = client.get(f"{STORAGE}/{url_path}/", query)
        assert response.status_code == 200, response.content
        body = json.dumps(response.json())
        assert "report-h.csv" not in body
        return len(captured), body

    queries_and_body_of(shown)
    few, _ = queries_and_body_of(shown)
    more = [f"docs/more/report-{number}.csv" for number in range(20)]
    store(acme, *more)
    give_rule(support, row(acme, more[3]), READ | EXPORT)
    give_rule(support, row(acme, "docs/more/"), READ)

    queries, body = queries_and_body_of(shown + more)
    assert queries == few
    # A page that left the added files out would measure nothing. Some pages name an
    # item by its path, the tree by its name alone, so the name is looked for.
    listed = {int(number) for number in re.findall(r"report-(\d+)\.csv", body)}
    assert listed >= set(range(20))


# ---- the caller's actions on each item ----


def _actions_by_name(items):
    return {item["name"]: item["entity_actions_allowed"] for item in items}


@pytest.mark.django_db
def test_listed_items_carry_the_callers_actions(member, backend, acme):
    support, client = member(READ)
    notes, plan, _ = put(backend, acme, "notes.csv", "hr/plan.csv", "inbox/earlier.csv")
    hr = row(acme, "hr/")
    give_rule(support, hr, READ | UPDATE | CREATE)
    give_rule(support, row(acme, "inbox/"), CREATE)
    expected = {
        # Create is held by folders only: the file inside "hr" takes the rest of its rule.
        "hr": ["create", "read", "update"],
        "inbox": ["create"],
        "notes.csv": ["read"],
    }

    listed = client.get(f"{STORAGE}/list/", {"path": ""})
    tree = client.get(f"{STORAGE}/tree/", {"path": ""})
    found = client.get(f"{STORAGE}/search/", {"q": "plan"})
    by_ids = client.get(f"{STORAGE}/files/", {"ids": f"{hr.id},{notes.id}"})

    assert listed.status_code == tree.status_code == found.status_code == by_ids.status_code == 200
    assert _actions_by_name(listed.json()["items"]) == expected
    assert tree.json()["tree"]["entity_actions_allowed"] == ["read"]
    assert _actions_by_name(tree.json()["tree"]["children"]) == expected
    hr_in_tree = next(child for child in tree.json()["tree"]["children"] if child["name"] == "hr")
    assert _actions_by_name(hr_in_tree["children"]) == {"plan.csv": ["read", "update"]}
    assert [(item["id"], item["entity_actions_allowed"]) for item in found.json()["results"]] == [
        (plan.id, ["read", "update"])
    ]
    assert _actions_by_name(by_ids.json()) == {"hr": ["create", "read", "update"], "notes.csv": ["read"]}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("path", "expected"),
    [("notes.csv", ["read"]), ("hr/", ["create", "read", "update"]), ("hr", ["create", "read", "update"])],
)
def test_item_info_carries_the_callers_actions(member, backend, acme, path, expected):
    support, client = member(READ)
    put(backend, acme, "notes.csv", "hr/plan.csv")
    give_rule(support, row(acme, "hr/"), READ | UPDATE | CREATE)

    response = client.get(f"{STORAGE}/info/", {"path": path})

    assert response.status_code == 200, response.content
    assert response.json()["entity_actions_allowed"] == expected


@pytest.mark.django_db
def test_folder_shown_by_name_tells_create_at_most(member, backend, acme):
    support, client = member(READ)
    put(backend, acme, "inbox/earlier.csv")
    # A rule no editor would write: actions without View. The folder still tells only Create.
    give_rule(support, row(acme, "inbox/"), CREATE | UPDATE | DELETE)

    listed = client.get(f"{STORAGE}/list/", {"path": ""})

    assert listed.status_code == 200, listed.content
    assert [(item["name"], item["upload_only"], item["entity_actions_allowed"]) for item in listed.json()["items"]] == [
        ("inbox", True, ["create"])
    ]
