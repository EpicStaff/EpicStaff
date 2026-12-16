import pytest

from tables.services.storage_service.naming import ensure_unique_file_name


@pytest.mark.parametrize(
    "path, existing, expected",
    [
        ("docs/report.pdf", ["docs/other.pdf"], "docs/report.pdf"),
        ("a/report.pdf", ["b/report.pdf"], "a/report.pdf"),
        ("docs/report.pdf", ["docs/report.pdf", "docs/report #2.pdf"], "docs/report #3.pdf"),
        ("report #2.pdf", ["report #2.pdf"], "report #3.pdf"),
        (".env", [".env"], ".env #2"),
        ("a.tar.gz", ["a.tar.gz"], "a #2.tar.gz"),
        ("v1.2/", ["v1.2/"], "v1.2 #2/"),
        ("docs/", ["docs"], "docs #2/"),
    ],
)
def test_ensure_unique_file_name(path, existing, expected):
    assert ensure_unique_file_name(path, existing) == expected
