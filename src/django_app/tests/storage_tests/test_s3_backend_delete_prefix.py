import pytest

from tests.storage_tests.in_memory_backend import FakeS3Client, make_s3_backend


@pytest.fixture
def client():
    return FakeS3Client()


def test_delete_prefix_refuses_an_empty_resolved_prefix(client):
    """A prefix-free backend must never resolve delete_prefix("") to the whole bucket."""
    client.objects["org_7/a.txt"] = b"x"
    backend = make_s3_backend(client)

    with pytest.raises(ValueError):
        backend.delete_prefix("")

    assert client.objects == {"org_7/a.txt": b"x"}


def test_delete_prefix_deletes_only_the_org_prefix(client):
    """A real org prefix is unaffected by the empty-prefix guard and stays inside its org."""
    client.objects.update({"org_7/a.txt": b"x", "org_7/sub/b.txt": b"y", "org_70/c.txt": b"z"})
    backend = make_s3_backend(client)
    backend.organization_prefix = "org_7/"

    backend.delete_prefix("")

    assert client.objects == {"org_70/c.txt": b"z"}
