import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, BinaryIO

from django.conf import settings as django_settings
from rbac.access.effective import EffectivePermissions
from rbac.access.resolver import PermissionResolver
from rest_framework.exceptions import ValidationError
from tables.exceptions import UseImportJobError
from tables.import_export.archive import (
    ImportArchive,
    archive_too_big,
    detect_file_kind,
    temporary_archive,
)
from tables.import_export.constants import (
    ARCHIVE_IMPORT_VERSION,
    MAIN_ENTITY_KEY,
    TOOL_ENTITY_TYPES,
    TOOLS_MAIN_ENTITY,
)
from tables.import_export.enums import EntityType
from tables.import_export.preparation import convert_to_current_version
from tables.import_export.registry import entity_registry
from tables.import_export.secret_names import any_declares_secrets, export_entries
from tables.import_export.services.import_service import ImportService, ImportSettings
from tables.import_export.services.inspect_service import InspectService
from tables.import_export.services.secret_review import review_declared_secrets
from tables.import_export.version_conversions.base import file_version
from tables.import_export.version_conversions.exceptions import UnsupportedImportVersionError
from tables.services.approvals.approver_change_access import approver_change_access
from tables.services.secrets.secret_code_inspector import secret_code_access
from tables.services.trigger_nodes import TriggerNodeInspector, trigger_node_access
from tables.validators.run_refusal_validator import assert_no_run_refusals_in_export
from tables.validators.top_level_node_list_validator import assert_no_top_level_node_lists
from user_audit.actor import Actor

_ZIP_HEAD_SIZE = 4
_COPY_CHUNK_SIZE = 1024 * 1024


def ensure_job_import_version(envelope: dict) -> None:
    """Refuse a file older than archives in an import job.

    A plain JSON export of any version is imported synchronously; a version-6
    JSON that carries a knowledge collection is refused there with
    `archive_required`, because only an archive holds the collection's files.

    Raises:
        ValidationError: `use_sync_import` for a version before archives;
            the synchronous import's message for a version that is not a whole number.
    """
    try:
        version = file_version(envelope)
    except UnsupportedImportVersionError as error:
        raise ValidationError(str(error)) from error
    if version < ARCHIVE_IMPORT_VERSION:
        raise ValidationError(
            "This export is older than archives; import it directly.", code="use_sync_import"
        )


class ViewSetImportExportService:
    """Synchronous import and inspection of one main entity's export files.

    `TOOLS_MAIN_ENTITY` takes every tools export: one tool type's or a mixed one.
    """

    def __init__(self, entity_type: str):
        self.entity_type = entity_type
        self.import_service = ImportService(entity_registry)

    @staticmethod
    def _validate_envelope(data, main_entity) -> dict:
        """Check the file's main entity and bring it to the current version."""
        _check_main_entity(data, main_entity)
        return convert_to_current_version(data)

    def import_entity(
        self,
        file,
        user,
        settings: ImportSettings = None,
        org_id: int | None = None,
        **strategy_kwargs,
    ):
        """Import a `.json` export, or a `.zip` one that carries no knowledge collection.

        A `.zip` stays open while the import runs, so strategies read the files it
        carries (custom library wheels). `strategy_kwargs` reach every strategy's
        `import_entity` as keyword arguments. Besides the summary's per-type keys, a
        `Secret` entry (when the import created or bound a secret) and `missing_secrets`
        report how the code's secret names were bound (see
        `SecretDeclarationBinder.outcome`).

        Returns:
            The import summary (see `IDMapper.get_import_summary`) plus `skipped`: one
            `{"entity_type", "entity_id", "name", "reason"}` per entry of the file left
            out as unsupported or switched off (see `leave_out_skipped_entities`), empty
            when none. `skipped` is not an entity type.

        Raises:
            UseImportJobError: The `.zip` is an export of this entity carrying
                knowledge collections.
            InvalidArchiveError, ValidationError: See `read_import_envelope`; also a
                file exporting another entity.
        """
        with opened_sync_import(file, main_entity=self.entity_type) as (envelope, archive):
            data = self._validate_envelope(envelope, self.entity_type)
            effective_permissions = PermissionResolver().resolve(user=user, org_id=org_id)
            id_mapper, registry = self.import_service.import_data(
                data,
                data[MAIN_ENTITY_KEY],
                settings=settings,
                org_id=org_id,
                user=user,
                effective_permissions=effective_permissions,
                archive=archive,
                **strategy_kwargs,
            )
        return {
            **id_mapper.get_import_summary(registry),
            "skipped": id_mapper.skipped,
            "missing_secrets": id_mapper.secret_binder.missing_secrets(),
        }

    def import_archive(
        self,
        path: str,
        *,
        org_id: int | None,
        user,
        settings: ImportSettings,
        main_entity,
        actor: Actor | None = None,
    ) -> dict:
        """Import the export archive at `path`; returns the import summary.

        Used by the import job, which owns the file and deletes it afterwards. Besides
        the summary's per-type keys, `skipped` lists the file's entries left out as
        unsupported or because their feature is switched off (see
        `leave_out_skipped_entities`), empty when none, and a `Secret` entry (when the
        import created or bound a secret) and `missing_secrets` report how the code's
        secret names were bound (see `SecretDeclarationBinder.outcome`).
        `actor` is who the import's user-action records name (see `ImportService.import_data`).

        Raises:
            ValidationError: The archive is unsafe or unreadable, its main entity is
                not `main_entity`, or it is older than archives.
        """
        with ImportArchive.open(path) as archive:
            data = _read_job_envelope(archive, main_entity)
            effective_permissions = PermissionResolver().resolve(user=user, org_id=org_id)
            id_mapper, registry = self.import_service.import_data(
                data,
                main_entity,
                settings=settings,
                org_id=org_id,
                user=user,
                effective_permissions=effective_permissions,
                archive=archive,
                actor=actor,
            )
        return {
            **id_mapper.get_import_summary(registry),
            "skipped": id_mapper.skipped,
            "missing_secrets": id_mapper.secret_binder.missing_secrets(),
        }

    def inspect_entity(
        self,
        file,
        *,
        org_id: int | None = None,
        user,
        effective_permissions: EffectivePermissions,
    ) -> dict:
        """Review a `.json` export or the `export.json` of a `.zip` one.

        Only the envelope is read; the files an archive carries are not. Besides the
        file's `review_items`, the review tells what an import by `user` into `org_id`
        would do with the secret names the file's code declares (`creates_missing_secrets`
        and `secret_outcomes`, see `review_declared_secrets`).

        Args:
            effective_permissions: `user`'s permissions in `org_id`, already resolved by
                the caller (the request's, see `resolve_request_permissions`).

        Raises:
            InvalidArchiveError: See `read_import_envelope`.
        """
        data = self._validate_envelope(read_import_envelope(file), self.entity_type)
        return {
            **InspectService().inspect(data, org_id=org_id),
            **review_declared_secrets(
                data, org_id=org_id, user=user, effective_permissions=effective_permissions
            ),
        }


def read_import_envelope(file):
    """Return the envelope of an uploaded `.json` export, or the `export.json` of a `.zip` one.

    Told apart by the file's first bytes, not its name. Only the envelope of an
    archive is read; the files it carries are not. The envelope is returned as
    parsed: the caller checks its shape.

    Raises:
        InvalidArchiveError: The archive is larger than `MAX_KNOWLEDGE_ARCHIVE_SIZE`
            (checked before it is copied to disk), or `ImportArchive` refuses it.
        ValidationError: A `.json` upload is not valid JSON.
    """
    if _is_archive(file):
        return _read_archive_envelope(file)
    return _load_json(file)


@contextmanager
def opened_sync_import(
    file, *, main_entity: str | None = None
) -> Iterator[tuple[Any, ImportArchive | None]]:
    """Give the envelope of an upload for an import that runs within the request.

    Yields `(envelope, archive)`: for a `.zip` the archive stays open until the block
    ends, so the import can read the files it carries; for a `.json` it is None. The
    envelope is yielded as parsed: the caller checks its shape.

    Such an import cannot restore a knowledge collection, so a `.zip` carrying
    collections is refused: it is imported as a job. A plain JSON carrying one is
    refused later by the import itself (`archive_required`).

    Args:
        main_entity: The entity the import takes, when it takes only one. A `.zip`
            carrying collections that exports another entity is refused as the
            wrong entity, since no import job would make it importable here.

    Raises:
        UseImportJobError: The `.zip` carries knowledge collections.
        ValidationError: Such a `.zip` exports an entity other than `main_entity`.
        InvalidArchiveError: See `read_import_envelope`.
    """
    if not _is_archive(file):
        yield _load_json(file), None
        return
    with _opened_upload_archive(file) as archive:
        envelope = archive.envelope()
        if isinstance(envelope, dict) and envelope.get(EntityType.SOURCE_COLLECTION):
            if main_entity is not None:
                _check_main_entity(envelope, main_entity)
            raise UseImportJobError(envelope.get(MAIN_ENTITY_KEY))
        yield envelope, archive


def _check_main_entity(data, main_entity) -> None:
    if not isinstance(data, dict):
        raise ValidationError("Invalid import file: expected a JSON object")

    if main_entity == TOOLS_MAIN_ENTITY:
        if data.get(MAIN_ENTITY_KEY) not in (TOOLS_MAIN_ENTITY, *TOOL_ENTITY_TYPES.values()):
            raise ValidationError("This file contains no tools export.")
        return

    if data.get(MAIN_ENTITY_KEY) is None:
        raise ValidationError(f"Missing '{MAIN_ENTITY_KEY}' in import file")

    file_main_entity = data[MAIN_ENTITY_KEY]
    if file_main_entity != main_entity:
        raise ValidationError(
            f"Provided wrong entity. Got: {file_main_entity}. Expected: {main_entity.value}"
        )


def _is_archive(file) -> bool:
    head = file.read(_ZIP_HEAD_SIZE)
    file.seek(0)
    return detect_file_kind(head) == "zip"


def _load_json(file):
    try:
        return json.load(file)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise ValidationError("Invalid JSON file") from error


def _read_archive_envelope(file):
    with _opened_upload_archive(file) as archive:
        return archive.envelope()


@contextmanager
def _opened_upload_archive(file) -> Iterator[ImportArchive]:
    """Open an uploaded `.zip` after copying it to disk; delete the copy afterwards.

    Raises:
        InvalidArchiveError: The upload is larger than `MAX_KNOWLEDGE_ARCHIVE_SIZE`
            (checked before it is copied), or `ImportArchive` refuses it.
    """
    max_size = django_settings.MAX_KNOWLEDGE_ARCHIVE_SIZE
    size = getattr(file, "size", None)
    if size is not None and size > max_size:
        raise archive_too_big(max_size)
    # ImportArchive checks a file on disk; an upload may only be in memory.
    with (
        temporary_archive(lambda copy: _copy_at_most(file, copy, max_size)) as path,
        ImportArchive.open(path) as archive,
    ):
        yield archive


def check_job_archive(path: str, *, main_entity, user, org_id: int) -> None:
    """Refuse an archive an import job would refuse up front, before the job is created.

    Applies every archive cap, the version, shape and main-entity checks, the refusal
    of node lists outside a flow, the flows:USE check for trigger nodes, the secrets:USE
    check for code naming secrets and the check for flows crew would refuse to run, so a
    caller learns of these at once instead of from a failed job. The import job runs
    them all again on the stored archive.

    Raises:
        InvalidArchiveError: The archive is unsafe or unreadable.
        ValidationError: Its main entity is not `main_entity`, its version is not a
            whole number, it is older than archives (`use_sync_import`), it is
            malformed (see `convert_to_current_version`), it holds a node list outside
            a flow, or it holds a flow crew would refuse to run.
        FlowWithTriggerNodesRequiresUsePermissionError: It holds a trigger node and
            `user` lacks USE on flows in `org_id`.
        CodeWithSecretsRequiresSecretsUsePermissionError: Its code names a secret and
            `user` lacks USE on secrets in `org_id`.
    """
    with ImportArchive.open(path) as archive:
        # Shape-checked too (convert_to_current_version), so the gates below read only
        # entries of the shape an export writes.
        data = _read_job_envelope(archive, main_entity)
    # The same checks ImportService.import_data runs before it writes anything.
    assert_no_top_level_node_lists(data)
    if TriggerNodeInspector.has_any_in_export(data):
        trigger_node_access.assert_user_may_recreate(user, org_id)
    if any_declares_secrets(export_entries(data)):
        secret_code_access.assert_user_may_recreate(user, org_id)
    approver_change_access.assert_user_may_import(user, data, org_id)
    assert_no_run_refusals_in_export(data)


def _read_job_envelope(archive: ImportArchive, main_entity) -> dict:
    """Return the archive's envelope at the current version, checked for `main_entity`."""
    envelope = archive.envelope()
    if isinstance(envelope, dict):
        ensure_job_import_version(envelope)
    return ViewSetImportExportService._validate_envelope(envelope, main_entity)


def _copy_at_most(source: BinaryIO, target: BinaryIO, max_size: int) -> None:
    # Covers a source that reports no size, or a wrong one: copying stops at the cap.
    copied = 0
    while chunk := source.read(_COPY_CHUNK_SIZE):
        copied += len(chunk)
        if copied > max_size:
            raise archive_too_big(max_size)
        target.write(chunk)
