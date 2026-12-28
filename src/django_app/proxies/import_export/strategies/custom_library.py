"""Import/export of the custom libraries a venv installs.

A custom library is a package the organization stored in the sandbox itself, so no
package index can stand in for it on the other side: the archive carries its wheels.
A venv names a custom library rather than pointing at it, and the name never changes
on import, so a venv entry needs no remapping to find its library.

An entry is addressed by the library binding's pk, like every other entity, and
lists only the versions that travel; each version's wheel is an archive member.
"""

import hashlib
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import PurePosixPath

from django.core.files.uploadedfile import TemporaryUploadedFile
from django.db.models import Q
from foundation.transport.http.errors import ClientConflictError
from import_export.archive import ExportArchiveWriter, ImportArchive, invalid_archive
from import_export.enums import EntityType
from import_export.id_mapper import IDMapper
from import_export.import_context import ImportContext
from import_export.permissions import ExportAccessPolicy
from import_export.strategies.base import EntityImportExportStrategy
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version
from rbac.authorship import resolve_author
from rbac.models.enums import Permission, ResourceType
from rest_framework.exceptions import PermissionDenied, ValidationError
from user_audit.targets import TargetDescription, target_type
from utils.exception_handler import client_error_as_api_exception

from proxies.import_export.serializers.custom_library import CustomLibraryImportSerializer
from proxies.sandbox.models import SandboxCustomLibraryBinding
from proxies.sandbox.services import CustomLibraryService

# Mirrors WheelStatus in the sandbox service: only such a version has a wheel file.
COMPLETED_STATUS = "completed"
# Mirrors WheelFileMissingError's code in the sandbox: the version is built, its file is gone.
WHEEL_FILE_MISSING_CODE = "wheel_file_missing"
ARCHIVE_DIRECTORY = "custom_libraries"
# A wheel can be large, and an archive member can declare far more than it compresses
# to, so wheels are copied and hashed in chunks, never held whole in memory.
_CHUNK_SIZE = 1024 * 1024


class CustomLibraryChangedError(ValidationError):
    """A version left the library while it was exported; exporting it again will work."""


class CustomLibraryStrategy(EntityImportExportStrategy):
    entity_type = EntityType.CUSTOM_LIBRARY
    resource_type = ResourceType.CUSTOM_LIBRARIES
    # Its wheel travels next to export.json.
    archive_member = True
    serializer_class = CustomLibraryImportSerializer
    # A name is unique in an organization, so an imported library is the
    # organization's own when it is the same one, main entity or not.
    reuse_when_main = True

    def get_instance(self, entity_id: int) -> SandboxCustomLibraryBinding | None:
        return SandboxCustomLibraryBinding.objects.filter(id=entity_id).first()

    def get_preview_data(self, instance: SandboxCustomLibraryBinding) -> dict:
        """Name the library rather than its binding id, which means nothing to a reader."""
        return {"id": instance.pk, "name": CustomLibraryService().name(instance)}

    def describe_target(self, instance: SandboxCustomLibraryBinding) -> TargetDescription:
        """Name the binding after the library the sandbox stores: the binding has no name."""
        return TargetDescription(
            type=target_type(SandboxCustomLibraryBinding),
            id=str(instance.pk),
            name=self.get_preview_data(instance)["name"],
        )

    def get_org_scope_q(self, org_id: int) -> Q:
        if org_id is None:
            return Q()
        return Q(org_id=org_id)

    def extract_dependencies_from_instance(self, instance: SandboxCustomLibraryBinding) -> dict:
        return {}

    def export_entity(self, instance: SandboxCustomLibraryBinding) -> dict:
        """The library with every built version, its wheels under a folder named after it.

        Which of them travel depends on the venvs of the export, which one entry
        cannot see; `trim_custom_library_versions` narrows them once all are collected.
        """
        service = CustomLibraryService()
        library = service.retrieve(instance)
        # The sandbox stores the name canonicalized (lowercase, digits, `-`, `_`, `.`) and
        # unique in the organization, so it is a safe folder name of its own.
        name = library.get("name")
        return {
            "id": instance.pk,
            "name": name,
            "versions": [
                {
                    "version": wheel["version"],
                    "file": f"{ARCHIVE_DIRECTORY}/{name}/{wheel['wheel_filename']}",
                }
                for wheel in _built_wheels(service.list_wheels(instance))
            ],
        }

    def write_archive_members(self, entry: dict, writer: ExportArchiveWriter) -> None:
        """Write the wheel of every version `entry` lists into the archive.

        Raises:
            CustomLibraryChangedError: The library or one of the versions is gone.
                Rendered as 400.
            ValidationError: `custom_library_file_missing` when the sandbox still lists
                a version as built but its object store no longer holds the file.
                Rendered as 400.
        """
        binding = self.get_instance(entry["id"])
        if binding is None:
            raise _library_changed(f"The custom library '{entry['name']}' was deleted.")
        service = CustomLibraryService()
        wheels_by_version = {
            wheel["version"]: wheel for wheel in _built_wheels(service.list_wheels(binding))
        }
        for version in entry["versions"]:
            wheel = wheels_by_version.get(version["version"])
            if wheel is None:
                raise _library_changed(
                    f"Version {version['version']} of the custom library '{entry['name']}' "
                    "was removed."
                )
            try:
                content, _disposition = service.download_wheel(binding, str(wheel["id"]))
            except ClientConflictError as error:
                if client_error_as_api_exception(error).default_code != WHEEL_FILE_MISSING_CODE:
                    raise
                raise ValidationError(
                    (
                        f"Version {version['version']} of the custom library "
                        f"'{entry['name']}' has no file in storage, so it cannot be exported."
                    ),
                    code="custom_library_file_missing",
                ) from error
            writer.add_bytes(version["file"], content)

    def find_existing(
        self, data: dict, id_mapper: IDMapper, org_id: int | None = None
    ) -> SandboxCustomLibraryBinding | None:
        """The organization's library of this name, whatever it holds.

        A name is unique in an organization, so this is the only library the import
        could ever use; `import_entity` then decides whether it may.
        """
        name = data.get("name")
        # Called on the raw file entry, before `import_entity` validates it.
        if org_id is None or not isinstance(name, str):
            return None
        return CustomLibraryService().bindings_by_name(org_id).get(canonicalize_name(name))

    def import_entity(
        self,
        data: dict,
        id_mapper: IDMapper,
        is_main: bool = False,
        settings=None,
        **kwargs,
    ) -> SandboxCustomLibraryBinding:
        """Reuse the organization's library when it is the same one, else create it.

        Raises:
            ValidationError: `archive_required` without an archive; `invalid_archive`
                for a version file outside `custom_libraries/` or not a wheel;
                `custom_library_conflict` when the organization's library of this name
                lacks a carried version or holds other bytes for one. Rendered as 400.
            PermissionDenied: The library must be created and the caller may not create
                custom libraries. Raised before anything reaches the sandbox.
        """
        if data.get("id") and id_mapper.has_mapping(self.entity_type, data["id"]):
            return self.get_instance(id_mapper.get(self.entity_type, data["id"]))
        archive = kwargs.get("archive")
        if archive is None:
            raise ValidationError(
                "A custom library can only be imported from an archive.", code="archive_required"
            )
        serializer = self.serializer_class(data=data)
        serializer.is_valid(raise_exception=True)
        declared = serializer.validated_data
        for version in declared["versions"]:
            _check_member(version["file"])

        existing = self.find_existing(declared, id_mapper, org_id=kwargs.get("org_id"))
        if existing is not None:
            self._assert_same_library(existing, declared, archive)
            return existing
        # The import services collect a missing CREATE and refuse only after every
        # entry ran; uploading the wheels first would write to the sandbox regardless.
        effective_permissions = kwargs.get("effective_permissions")
        if effective_permissions is not None and not effective_permissions.can(
            ResourceType.CUSTOM_LIBRARIES, Permission.CREATE
        ):
            raise PermissionDenied(
                f"Missing CREATE permission on: {ResourceType.CUSTOM_LIBRARIES.value}. "
                "No changes were made."
            )
        return self.create_entity(declared, id_mapper, **kwargs)

    def create_entity(
        self,
        data: dict,
        id_mapper: IDMapper,
        *,
        archive: ImportArchive,
        import_context: ImportContext | None = None,
        org_id: int | None = None,
        user=None,
        **kwargs,
    ) -> SandboxCustomLibraryBinding:
        """Create the library from its first carried version, then upload the rest.

        The sandbox writes are not covered by the import's transaction, so the new
        library's id goes to the import context (`discard_created`) for a rollback to
        remove.
        """
        first, *rest = data["versions"]
        service = CustomLibraryService()
        with _wheel_upload(archive, first["file"]) as upload:
            binding, _library = service.create(
                upload,
                org_id=org_id,
                created_by=resolve_author(user),
                created_library_ids=(
                    import_context.created_by(self) if import_context is not None else None
                ),
            )
        for version in rest:
            with _wheel_upload(archive, version["file"]) as upload:
                service.upload_wheel(binding, upload)
        return binding

    def discard_created(self, created: list[str]) -> None:
        """Remove the upstream libraries of a failed import; best effort.

        The import context discards in reverse order of creation, so the venvs that
        install them are removed first, as the sandbox requires.
        """
        CustomLibraryService().remove_upstream(created)

    @staticmethod
    def _assert_same_library(
        binding: SandboxCustomLibraryBinding, data: dict, archive: ImportArchive
    ) -> None:
        """Refuse a library of the same name that is not byte for byte the carried one.

        A name proves nothing about the package behind it, and adding versions to an
        existing library would change what the organization's own venvs install on
        their next build. So every carried version must already be there, identical.

        Raises:
            ValidationError: `custom_library_conflict`, naming what differs.
        """
        service = CustomLibraryService()
        wheels_by_version = {
            wheel["version"]: wheel for wheel in _built_wheels(service.list_wheels(binding))
        }
        missing, different = [], []
        for version in data["versions"]:
            wheel = wheels_by_version.get(version["version"])
            if wheel is None:
                missing.append(version["version"])
                continue
            carried = _member_sha256(archive, version["file"])
            # The stored wheel is the organization's own upload, bounded by the
            # sandbox's upload limit, not by anything this file declares.
            stored, _disposition = service.download_wheel(binding, str(wheel["id"]))
            if hashlib.sha256(stored).digest() != carried:
                different.append(version["version"])
        if not missing and not different:
            return

        reasons = []
        if different:
            reasons.append(f"version {', '.join(different)} differs")
        if missing:
            reasons.append(f"version {', '.join(missing)} is missing")
        raise ValidationError(
            (
                f"This organization already has a custom library named '{data['name']}' "
                f"that is not the one in the file: {' and '.join(reasons)}. A custom "
                "library cannot be renamed, so this file cannot be imported here. "
                "The import was stopped, and what it had already created is removed "
                "again."
            ),
            code="custom_library_conflict",
        )


def bundle_custom_libraries(export_data: dict, *, policy: ExportAccessPolicy) -> dict:
    """Refuse custom libraries the caller may not read, then trim their versions.

    Registered as an export post-processor (`register_export_post_processor`); see
    `assert_custom_libraries_readable` and `trim_custom_library_versions`. Returns
    `export_data`, trimmed in place.
    """
    assert_custom_libraries_readable(export_data, policy)
    trim_custom_library_versions(export_data)
    return export_data


def assert_custom_libraries_readable(data: dict, policy: ExportAccessPolicy) -> None:
    """Refuse an export that would hand custom library packages to someone who may not read them.

    The libraries have no export right of their own and a venv cannot work without
    them, so leaving them out is no option: the export is refused instead.

    Raises:
        PermissionDenied: `data` carries a custom library and the caller lacks read on
            custom libraries. Rendered as 403.
    """
    entries = data.get(EntityType.CUSTOM_LIBRARY, [])
    if not entries or policy.can_read(ResourceType.CUSTOM_LIBRARIES):
        return
    names = ", ".join(sorted(f"'{entry['name']}'" for entry in entries))
    raise PermissionDenied(
        f"This export carries the custom library {names}, which you may not read. Ask an "
        "administrator for read access to custom libraries, then export again."
    )


def trim_custom_library_versions(data: dict) -> None:
    """Keep, per library entry, only the versions some exported venv can install.

    A version travels when it satisfies the specification of at least one venv in
    `data` that installs the library; the rest would only make the archive larger.
    A library no exported venv installs is exported for its own sake and keeps
    every built version.

    Raises:
        ValidationError: `custom_library_missing` when a venv installs a custom library
            the export has no entry for, so the import could not check what it binds
            to; `custom_library_unbuilt` when a venv's specification matches no built
            version, so the imported venv could never build, or when a library
            exported for its own sake has no built version at all. Rendered as 400.
    """
    entries = data.get(EntityType.CUSTOM_LIBRARY, [])
    # The sandbox names a library after its first built version, so a library with
    # no name yet has none; only exporting it on its own can reach it, as no venv
    # can name it.
    if any(entry["name"] is None for entry in entries):
        raise ValidationError(
            (
                "This custom library has no built version yet. Wait for its build "
                "to finish or upload a version, then export again."
            ),
            code="custom_library_unbuilt",
        )
    entries_by_name = {canonicalize_name(entry["name"]): entry for entry in entries}
    specifications_by_name: dict[str, list[str]] = {}
    for venv in data.get(EntityType.VENV, []):
        for library in venv.get("libs") or []:
            if not library.get("is_custom"):
                continue
            name = canonicalize_name(library["name"])
            specification = library.get("specification") or ""
            entry = entries_by_name.get(name)
            if entry is None:
                raise ValidationError(
                    (
                        f"The venv '{venv.get('name')}' installs the custom library "
                        f"'{library['name']}', which this organization does not have. "
                        "Upload it or remove it from the venv, then export again."
                    ),
                    code="custom_library_missing",
                )
            if not any(
                _satisfies(version["version"], specification) for version in entry["versions"]
            ):
                raise ValidationError(
                    (
                        f"The custom library '{entry['name']}' has no built version that "
                        f"matches '{specification or 'any version'}'. Wait for its build to "
                        "finish or upload a matching version, then export again."
                    ),
                    code="custom_library_unbuilt",
                )
            specifications_by_name.setdefault(name, []).append(specification)

    for name, entry in entries_by_name.items():
        specifications = specifications_by_name.get(name)
        if specifications is None:
            if not entry["versions"]:
                raise ValidationError(
                    (
                        f"The custom library '{entry['name']}' has no built version. "
                        "Wait for its build to finish or upload a version, then "
                        "export again."
                    ),
                    code="custom_library_unbuilt",
                )
            continue
        entry["versions"] = [
            version
            for version in entry["versions"]
            if any(
                _satisfies(version["version"], specification) for specification in specifications
            )
        ]


def _built_wheels(wheels: list[dict]) -> list[dict]:
    """The versions that have a wheel file: a build still running or failed has none."""
    return [
        wheel
        for wheel in wheels
        if wheel.get("status") == COMPLETED_STATUS
        and wheel.get("version")
        and wheel.get("wheel_filename")
    ]


def _satisfies(version: str, specification: str) -> bool:
    """Whether `version` meets `specification`, pre-releases included, as the sandbox's
    build decides it. A version that is not PEP 440 cannot be resolved, so it never does."""
    try:
        parsed = Version(version)
    except InvalidVersion:
        return False
    return SpecifierSet(specification).contains(parsed, prereleases=True)


def _check_member(member: str) -> None:
    """Accept only a wheel under `custom_libraries/`, whatever else the archive holds.

    Raises:
        InvalidArchiveError: The path leaves the directory or is not a wheel.
    """
    path = PurePosixPath(member)
    if path.parts[:1] != (ARCHIVE_DIRECTORY,) or ".." in path.parts or path.suffix != ".whl":
        raise invalid_archive(f"{member} is not a wheel under {ARCHIVE_DIRECTORY}/")


@contextmanager
def _wheel_upload(archive: ImportArchive, member: str) -> Iterator[TemporaryUploadedFile]:
    """One carried wheel as an upload, under its own filename: the sandbox reads the
    library's name and the version off it.

    Copied to a temporary file in chunks, so a member that unpacks far larger than it
    compressed never sits in memory; the file is deleted when the block ends.
    """
    upload = TemporaryUploadedFile(
        PurePosixPath(member).name,
        "application/octet-stream",
        archive.member_size(member),
        None,
    )
    try:
        with archive.open_member(member) as source:
            shutil.copyfileobj(source, upload, _CHUNK_SIZE)
        upload.seek(0)
        yield upload
    finally:
        upload.close()


def _member_sha256(archive: ImportArchive, member: str) -> bytes:
    digest = hashlib.sha256()
    with archive.open_member(member) as source:
        while chunk := source.read(_CHUNK_SIZE):
            digest.update(chunk)
    return digest.digest()


def _library_changed(reason: str) -> CustomLibraryChangedError:
    return CustomLibraryChangedError(reason, code="custom_library_changed")
