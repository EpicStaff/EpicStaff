from rbac.access.entity_permissions.errors import EntityPermissionDeniedError
from rbac.models.enums import Permission
from rest_framework.exceptions import ValidationError
from src.shared.epicstaff_storage.path_safety import sanitize_storage_path
from tables.exceptions import StoragePathIsFile
from tables.models import StorageFile
from tables.services.storage_service.access import StorageAccess
from tables.services.storage_service.path_utils import (
    check_new_name,
    check_path_length,
)
from tables.validators.file_upload_validator import FileValidator


def join_storage_path(folder: str, name: str) -> str:
    return f"{folder}/{name}" if folder else name


def clean_folder(path: str) -> str:
    """Normalized target folder ("" = storage root); 400 if it escapes the org root."""
    try:
        folder = sanitize_storage_path(path, allow_empty=True, allow_leading_slash=True)
        if folder:
            check_new_name(folder)
    except ValueError as exc:
        raise ValidationError({"path": str(exc)}) from exc
    return folder


def target_path(org_id: int, path: str, filename: str, validator: FileValidator) -> str:
    """Validate the file name and build the one path used for both the object and its row."""
    validator.validate_name(filename)
    if "/" in filename or "\\" in filename:
        raise ValidationError({"filename": "filename must not contain a path separator."})
    try:
        safe_name = sanitize_storage_path(filename, allow_empty=False)
        check_new_name(safe_name)
    except ValueError as exc:
        raise ValidationError({"filename": str(exc)}) from exc
    target = join_storage_path(clean_folder(path), safe_name)
    try:
        check_path_length(org_id, target)
    except ValueError as exc:
        raise ValidationError({"path": str(exc)}) from exc
    return target


def check_target(org_id: int, target: str, access: StorageAccess) -> str:
    """Early reject from StorageFile rows; return where the upload of a file goes.

    The upload goes around the items the caller does not know of
    (`StorageAccess.clear_path`) and needs Create in its folder; replacing a file they
    can view needs Edit on it (`authorize_overwrite`).

    Raises:
        StoragePathIsFile: A folder on the way is a file (409).
    """
    target = access.clear_path(target, is_folder=False)
    access.require_create_in(target.rpartition("/")[0])
    if target in check_no_file_above(org_id, target):
        authorize_overwrite(access, target)
    return target


def check_no_file_above(org_id: int, target: str) -> set[str]:
    """Refuse a target whose folder on the way is a file; return the files at the target.

    Raises:
        StoragePathIsFile: A folder on the way is a file (409).
    """
    segments = target.split("/")
    parents = ["/".join(segments[:depth]) for depth in range(1, len(segments))]
    existing_files = set(
        StorageFile.objects.filter(
            org_id=org_id, item_type="file", path__in=[*parents, target]
        ).values_list("path", flat=True)
    )
    if existing_files.intersection(parents):
        raise StoragePathIsFile(target.rpartition("/")[0])
    return existing_files & {target}


def authorize_overwrite(access: StorageAccess, target: str) -> None:
    """Require Edit on the file an upload replaces at `target`.

    Raises:
        EntityPermissionDeniedError: The caller lacks Edit on the file, or cannot view
            it: a file the caller cannot view is never replaced, and nothing is said
            about it.
    """
    if target not in access.items([target], Permission.UPDATE):
        raise EntityPermissionDeniedError(denied=[])
