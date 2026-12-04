import functools

from django.conf import settings
from tables.services.storage_service.base import AbstractStorageBackend
from tables.services.storage_service.s3_backend import S3StorageBackend

_storage_manager = None


def get_storage_manager() -> "StorageManager":  # noqa: F821
    """
    Return the singleton StorageManager backed by a prefix-free backend.

    The manager handles all org-path composition itself, so the backend is
    initialized with an empty organization_prefix. Singleton is safe because
    the manager holds no per-request state — org_id is always passed as an
    argument.
    """
    global _storage_manager
    if _storage_manager is None:
        from tables.services.storage_service.manager import StorageManager

        _storage_manager = StorageManager(get_storage_backend(organization_prefix=""))
    return _storage_manager


def get_storage_backend(
    organization_prefix: str = "org_1/", *, fail_fast: bool = False
) -> AbstractStorageBackend:
    """Return the S3-compatible storage backend scoped to the given organization prefix.

    Args:
        fail_fast: Return a backend whose calls make one short attempt with no retries,
            for a caller that must not stall on a storage outage. Such a backend is built
            for each call and not cached: its only caller, the organization delete, uses a
            prefix that belongs to no organization afterwards, so a cached entry would
            hold two boto3 clients for the life of the process and never be used again.
    """
    if fail_fast:
        return _build_storage_backend(organization_prefix, fail_fast=True)
    return _cached_storage_backend(organization_prefix)


@functools.cache
def _cached_storage_backend(organization_prefix: str) -> AbstractStorageBackend:
    return _build_storage_backend(organization_prefix, fail_fast=False)


def _build_storage_backend(organization_prefix: str, *, fail_fast: bool) -> AbstractStorageBackend:
    return S3StorageBackend(
        endpoint_url=settings.STORAGE_ENDPOINT or None,
        access_key=settings.STORAGE_ACCESS_KEY,
        secret_key=settings.STORAGE_SECRET_KEY,
        bucket_name=settings.STORAGE_BUCKET_NAME,
        organization_prefix=organization_prefix,
        part_size=settings.UPLOAD_PART_SIZE,
        fail_fast=fail_fast,
    )
