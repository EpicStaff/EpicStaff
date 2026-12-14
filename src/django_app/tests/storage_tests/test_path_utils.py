import re
from pathlib import Path

import pytest

from src.shared.epicstaff_storage.path_safety import sanitize_storage_path
from tables.services.storage_service.path_utils import TRASH_DIRECTORY


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/", ""),
        ("a/b", "a/b"),
        ("a/../b", "b"),
        ("file..txt", "file..txt"),
        ("..hidden", "..hidden"),
    ],
)
def test_a_path_inside_the_root_is_normalized(path, expected):
    assert sanitize_storage_path(path, allow_empty=True) == expected


@pytest.mark.parametrize(
    "path",
    [
        pytest.param("..", id="bare-parent"),
        pytest.param("../etc/passwd", id="leading-parent"),
        pytest.param("a/../../etc", id="escapes-after-normalization"),
        pytest.param("path/with\x00null", id="null-byte"),
    ],
)
def test_a_path_escaping_the_root_or_holding_a_null_byte_is_refused(path):
    with pytest.raises(ValueError):
        sanitize_storage_path(path, allow_empty=True)


def test_an_empty_path_is_refused_unless_allowed():
    assert sanitize_storage_path("", allow_empty=True) == ""
    with pytest.raises(ValueError):
        sanitize_storage_path("", allow_empty=False)


def test_every_copy_of_the_trash_folder_name_matches():
    # The shared storage library can't import django_app, so it keeps its own
    # copy; a renamed folder must change both.
    repository_root = Path(__file__).resolve().parents[4]
    copies = {
        "src/shared/epicstaff_storage/storage.py": r'^RESERVED_DIRECTORY = "([^"]+)"',
    }
    for relative_path, pattern in copies.items():
        source = (repository_root / relative_path).read_text(encoding="utf-8")
        assert re.search(pattern, source, re.MULTILINE).group(1) == TRASH_DIRECTORY, relative_path


@pytest.mark.parametrize(
    ("path", "message"),
    [
        ("a/" * 500 + "x", "longer than 1000 characters"),
        ("é" * 600, "longer than 1024 bytes"),
    ],
    ids=["too-many-characters", "too-many-bytes"],
)
def test_a_name_over_the_storage_path_limits_is_refused(path, message):
    from tables.services.storage_service.path_utils import check_name_length

    with pytest.raises(ValueError, match=message):
        check_name_length(path)


def test_a_name_at_the_storage_path_limits_is_accepted():
    from tables.services.storage_service.path_utils import check_name_length

    check_name_length("a" * 1000)
    check_name_length("é" * 512)  # 1024 bytes, 512 characters
