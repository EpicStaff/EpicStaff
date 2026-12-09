"""Storage security: downloading needs `files:export`, and no path can leave the organization's root.

Permissions. Listing and info need `files:read`; `download` and `download-zip` need
`files:export`. The read-only matrix role (`reader_client`) lists and reads info but is refused
a download with 403 `permission_denied`; the test user's role holds export and downloads.

Paths. Every storage path is sanitised the same way (`sanitize_storage_path`, shared by the
serializers and the upload stream): backslashes count as slashes, a leading slash is stripped
(a path is always relative to the organization's root), `.` and `//` are normalised away, and a
path that still climbs out (`..`), contains a null byte or names the reserved `.recycle-bin`
folder is refused with 400 `invalid` (a null byte in a request field with DRF's own
`null_characters_not_allowed`, before the path is sanitised). Percent-encoded forms are decoded once by the server, so
`%2e%2e%2f` is a `../` and is refused too; a double-encoded form stays literal text, a harmless
name. After the refused attempts the organization's root must hold nothing the attempts named
and the other organization nothing either.
"""

import pytest

from helpers.api import ApiClient, assert_error
from helpers.bootstrap import unique_suffix
from helpers.storage_files import delete, download, listing, upload

SECRET = b"never leave the organization\n"
CONTENT = b"inside the root\n"

INVALID = "invalid"
# DRF's CharField refuses a null character itself, before the storage path is sanitised.
NULL_CHARACTERS = "null_characters_not_allowed"

# Refused wherever a storage path is accepted: (path, the code a request field refuses it with).
UNSAFE_PATHS = {
    "parent": ("..", INVALID),
    "parent-then-name": ("../escaped", INVALID),
    "climbs-out-after-descending": ("a/../../escaped", INVALID),
    "ends-at-parent": ("a/b/../../..", INVALID),
    "backslash-parent": ("..\\escaped", INVALID),
    "leading-slash-parent": ("/../escaped", INVALID),
    "null-byte": ("a\x00b", NULL_CHARACTERS),
    "null-byte-after-parent": ("../a\x00", NULL_CHARACTERS),
    "reserved-bin-folder": (".recycle-bin", INVALID),
    "inside-reserved-bin-folder": (".recycle-bin/escaped", INVALID),
}
unsafe_paths = pytest.mark.parametrize(("unsafe", "code"), UNSAFE_PATHS.values(), ids=UNSAFE_PATHS.keys())

# The query string as an attacker sends it: the server decodes it once.
ENCODED_TRAVERSALS = {
    "dot-dot-slash": ("%2e%2e%2fescaped", INVALID),
    "dot-dot-encoded-slash": ("..%2fescaped", INVALID),
    "dot-dot-then-slash": ("%2e%2e/escaped", INVALID),
    "upper-case": ("%2E%2E%2Fescaped", INVALID),
    "backslash": ("%2e%2e%5cescaped", INVALID),
    "null-byte": ("a%00b", NULL_CHARACTERS),
}


@pytest.fixture(scope="module")
def secret_file(user_client: ApiClient) -> str:
    folder = f"e2e-security-{unique_suffix()}"
    upload(user_client, folder, "secret.txt", SECRET)
    return f"{folder}/secret.txt"


# --- 7.10 download needs files:export -------------------------------------------------


def test_read_only_role_lists_and_reads_info_but_cannot_download(
    reader_client: ApiClient, secret_file: str
) -> None:
    folder, name = secret_file.split("/")

    assert name in listing(reader_client, folder)
    assert reader_client.get("/api/storage/info/", params={"path": secret_file}).json()["size"] == len(SECRET)

    refused = reader_client.get("/api/storage/download/", params={"path": secret_file}, expect=None)
    assert_error(refused, 403, "permission_denied")
    assert SECRET not in refused.content


def test_read_only_role_can_preview_the_file_contents(reader_client: ApiClient, secret_file: str) -> None:
    """Pins current behaviour: `preview` needs only `files:read` and serves the same bytes as `download`.

    So a role without `files:export` reads a file's contents through `preview`. Whether that is
    intended (viewing in the browser) or a gap in the export permission is an open product question;
    if `preview` starts requiring export, this test fails and should be turned around.
    """
    response = reader_client.get("/api/storage/preview/", params={"path": secret_file})
    assert response.content == SECRET


def test_read_only_role_cannot_download_a_zip(reader_client: ApiClient, secret_file: str) -> None:
    response = reader_client.post("/api/storage/download-zip/", json={"paths": [secret_file]}, expect=None)
    assert_error(response, 403, "permission_denied")


def test_role_with_export_downloads(user_client: ApiClient, secret_file: str) -> None:
    assert download(user_client, secret_file) == SECRET


# --- 7.10 path safety ---------------------------------------------------------------


@unsafe_paths
def test_unsafe_path_is_refused_by_list_info_and_download(user_client: ApiClient, unsafe: str, code: str) -> None:
    for endpoint in ("list", "info", "download"):
        response = user_client.get(f"/api/storage/{endpoint}/", params={"path": unsafe}, expect=None)
        assert_error(response, 400, code)


@pytest.mark.parametrize(("encoded", "code"), ENCODED_TRAVERSALS.values(), ids=ENCODED_TRAVERSALS.keys())
def test_percent_encoded_traversal_is_refused(user_client: ApiClient, encoded: str, code: str) -> None:
    for endpoint in ("list", "info", "download"):
        response = user_client.get(f"/api/storage/{endpoint}/?path={encoded}", expect=None)
        assert_error(response, 400, code)


def test_double_encoded_traversal_stays_a_literal_name(user_client: ApiClient) -> None:
    """`%252e%252e` decodes once to the text `%2e%2e`: a name inside the root, nothing to climb."""
    response = user_client.get("/api/storage/info/?path=%252e%252e%252fescaped", expect=None)
    assert_error(response, 404, "not_found")


@unsafe_paths
def test_unsafe_path_is_refused_by_mkdir(user_client: ApiClient, unsafe: str, code: str) -> None:
    response = user_client.post("/api/storage/mkdir/", json={"path": unsafe}, expect=None)
    assert_error(response, 400, code)


@unsafe_paths
def test_unsafe_path_is_refused_by_move_and_rename(
    user_client: ApiClient, unsafe: str, code: str, secret_file: str
) -> None:
    for operation in ("move", "rename"):
        from_unsafe = user_client.post(
            f"/api/storage/{operation}/", json={"from_path": unsafe, "to_path": "e2e-security-target"}, expect=None
        )
        # Refused for the path itself, not for a malformed request.
        assert assert_error(from_unsafe, 400, code)["attr"] == "from_path"
        to_unsafe = user_client.post(
            f"/api/storage/{operation}/", json={"from_path": secret_file, "to_path": unsafe}, expect=None
        )
        assert assert_error(to_unsafe, 400, code)["attr"] == "to_path"
    assert download(user_client, secret_file) == SECRET


@unsafe_paths
def test_unsafe_path_is_refused_by_delete(user_client: ApiClient, unsafe: str, code: str, secret_file: str) -> None:
    response = user_client.delete("/api/storage/delete/", json={"paths": [secret_file, unsafe]}, expect=None)
    assert_error(response, 400, code)
    assert download(user_client, secret_file) == SECRET


# The upload stream sanitises the folder itself: no request field refuses a null byte first.
@pytest.mark.parametrize("unsafe", [path for path, _ in UNSAFE_PATHS.values()], ids=UNSAFE_PATHS.keys())
def test_unsafe_folder_is_refused_by_upload(user_client: ApiClient, unsafe: str) -> None:
    response = upload(user_client, unsafe, "escaped.txt", CONTENT, expect=None)
    assert_error(response, 400, "invalid")


@pytest.mark.parametrize(
    "file_name",
    ["../escaped.txt", "a/b.txt", "..\\escaped.txt", "null\x00byte.txt", ".."],
    ids=["parent", "separator", "backslash", "null-byte", "dot-dot"],
)
def test_unsafe_file_name_is_refused_by_upload(user_client: ApiClient, file_name: str) -> None:
    response = upload(user_client, f"e2e-security-{unique_suffix()}", file_name, CONTENT, expect=None)
    assert_error(response, 400, "invalid")


def test_other_organizations_file_is_out_of_reach(
    user_client: ApiClient, other_org_superadmin_client: ApiClient, other_org: dict
) -> None:
    folder = f"e2e-foreign-{unique_suffix()}"
    upload(other_org_superadmin_client, folder, "foreign.txt", SECRET)
    # Both a direct path from the key's own root and a climb to the sibling organization's root.
    for path in (
        f"../org_{other_org['id']}/{folder}/foreign.txt",
        f"%2e%2e%2forg_{other_org['id']}%2f{folder}%2fforeign.txt",
    ):
        response = user_client.get(f"/api/storage/download/?path={path}", expect=None)
        assert_error(response, 400, "invalid")
    own_view = user_client.get("/api/storage/download/", params={"path": f"{folder}/foreign.txt"}, expect=None)
    assert_error(own_view, 404, "not_found")
    assert folder not in listing(user_client)


def test_leading_slashes_and_dots_are_normalised_inside_the_root(user_client: ApiClient) -> None:
    """Not refused: an absolute-looking or redundant path is read as root-relative and cleaned."""
    suffix = unique_suffix()
    absolute, doubled, wandering = (
        f"/e2e-normalised-abs-{suffix}",
        f"e2e-normalised-double-{suffix}//inner",
        f"e2e-normalised-wander-{suffix}/../e2e-normalised-flat-{suffix}",
    )

    for path in (absolute, doubled, wandering):
        user_client.post("/api/storage/mkdir/", json={"path": path}, expect=201)

    root = listing(user_client)
    assert f"e2e-normalised-abs-{suffix}" in root
    assert "inner" in listing(user_client, f"e2e-normalised-double-{suffix}")
    assert f"e2e-normalised-flat-{suffix}" in root
    assert f"e2e-normalised-wander-{suffix}" not in root
    for path in (f"e2e-normalised-abs-{suffix}", f"e2e-normalised-double-{suffix}", f"e2e-normalised-flat-{suffix}"):
        delete(user_client, path)


def test_refused_attempts_wrote_nothing(
    user_client: ApiClient, other_org_superadmin_client: ApiClient
) -> None:
    """After every attempt above the roots hold no `escaped` entry, in this organization or the other."""
    for client in (user_client, other_org_superadmin_client):
        names = set(listing(client))
        assert not {name for name in names if "escaped" in name}, names
        assert ".recycle-bin" not in names
