"""The registries through which owner apps add their checks and steps to imports and exports.

The framework knows no entity of its own: each owner app registers what its entities need
from its `ready()`. Callables run in registration order, which follows INSTALLED_APPS.
Registering the same callable, or the same key, twice raises `ValueError`: a callable would
otherwise run twice on every import or export, and a key would silently replace the first
owner's entry. There is no unregister; a test that needs isolation patches the module-level
list or dict.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from django.contrib.auth.base_user import AbstractBaseUser
from rbac.access.effective import EffectivePermissions
from user_audit.actor import Actor

from import_export.id_mapper import IDMapper
from import_export.permissions import ExportAccessPolicy

ImportGuardSite = Literal["sync_import", "job_precheck", "partial"]
ImportGuardStage = Literal["before_prepare", "after_prepare"]


@dataclass(frozen=True)
class ImportGuardContext:
    """What an import guard is shown at one check point of one import.

    Attributes:
        export_data: The file as the import reads it at this point: as uploaded before
            preparation, prepared and without its skipped entries after it.
        effective_permissions: The importing caller's permissions, or None for a trusted
            internal caller and at `job_precheck`, which has not resolved them; a guard
            that needs them there resolves them from `user` and `organization_id`.
        user: The importing user, or None when no user is known.
        organization_id: The organization imported into.
        site: Which import runs the check: the synchronous import, the check an import job
            runs before its row is created, or the partial import (a paste).
        stage: Whether the file has been prepared yet (`prepare_import_data`). The
            check an import job runs before its row is created never prepares the file,
            so it runs once, `before_prepare`, on the archive's envelope.
        replace_existing: Whether the import writes over existing items it matches
            (`ImportSettings.replace_existing`); always False for a partial import.
    """

    export_data: dict
    effective_permissions: EffectivePermissions | None
    user: AbstractBaseUser | None
    organization_id: int | None
    site: ImportGuardSite
    stage: ImportGuardStage
    replace_existing: bool = False


@dataclass(frozen=True)
class ImportSetupContext:
    """Who runs an import and into which organization, as an import setup is shown it.

    Attributes:
        effective_permissions: The importing caller's permissions, or None for a trusted
            internal caller.
        user: The importing user, or None when no user is known.
        organization_id: The organization imported into.
        actor: Who the import's user-action records name; None names the caller of the
            request being served.
    """

    effective_permissions: EffectivePermissions | None
    user: AbstractBaseUser | None
    organization_id: int | None
    actor: Actor | None = None


@dataclass(frozen=True)
class CompositeMainEntity:
    """A main entity whose file holds main entities of several entity types.

    Attributes:
        entity_types: The entity types a file of it may hold as main entities.
        display_name: How the main entity reads inside a sentence shown to the user.
    """

    entity_types: tuple[str, ...]
    display_name: str


ImportGuard = Callable[[ImportGuardContext], None]
ImportPreTransform = Callable[..., dict]
ImportExclusion = Callable[[dict], tuple[dict, list[dict]]]
ImportSetup = Callable[[IDMapper, ImportSetupContext], None]
ImportOpeningStep = Callable[[IDMapper, dict], None]
ExportPostProcessor = Callable[..., dict]
ExportExclusion = Callable[..., str | None]

_IMPORT_GUARDS: list[ImportGuard] = []
_IMPORT_PRE_TRANSFORMS: list[ImportPreTransform] = []
_IMPORT_EXCLUSIONS: list[ImportExclusion] = []
_IMPORT_SETUPS: list[ImportSetup] = []
_IMPORT_OPENING_STEPS: list[ImportOpeningStep] = []
_EXPORT_POST_PROCESSORS: list[ExportPostProcessor] = []
_EXPORT_EXCLUSIONS: list[ExportExclusion] = []
_COMPOSITE_MAIN_ENTITIES: dict[str, CompositeMainEntity] = {}


def _append_once(registry: list, registered: Callable, registry_name: str) -> None:
    if registered in registry:
        raise ValueError(f"{registered!r} is already registered as {registry_name}.")
    registry.append(registered)


def register_import_guard(guard: ImportGuard) -> None:
    """Make every import site call `guard(context)` before it writes anything.

    A guard raises the error that refuses the import, and returns early for the sites and
    stages it does not cover.
    """
    _append_once(_IMPORT_GUARDS, guard, "an import guard")


def run_import_guards(context: ImportGuardContext) -> None:
    """Run every import guard on `context`, in registration order.

    Every guard runs, a trusted internal caller's import (`effective_permissions` is None)
    included: each guard decides for itself whether such a caller skips its check.
    """
    for guard in _IMPORT_GUARDS:
        guard(context)


def register_import_pre_transform(transform: ImportPreTransform) -> None:
    """Make both import services pass the prepared file through `transform`.

    `transform(export_data, *, organization_id) -> dict` returns the file to import into
    `organization_id` and leaves its input unmodified. It runs after `prepare_import_data`
    and before the entries no import creates are split off.
    """
    _append_once(_IMPORT_PRE_TRANSFORMS, transform, "an import pre-transform")


def run_import_pre_transforms(export_data: dict, *, organization_id: int | None) -> dict:
    """Return `export_data` passed through every import pre-transform, in registration order."""
    for transform in _IMPORT_PRE_TRANSFORMS:
        export_data = transform(export_data, organization_id=organization_id)
    return export_data


def register_import_exclusion(exclude: ImportExclusion) -> None:
    """Make both import services leave out the entries `exclude` splits off.

    `exclude(export_data) -> (kept, skipped)` returns the prepared file without those
    entries, and one skipped entry per entry left out (see `preparation.skipped_entries`),
    and leaves its input unmodified. It runs after `leave_out_skipped_entities` and before
    anything is written (see `preparation.leave_out_entries_not_imported`). The import
    review's item list does not run it: it lists the file's entries by position, which
    removing some would shift.
    """
    _append_once(_IMPORT_EXCLUSIONS, exclude, "an import exclusion")


def run_import_exclusions(export_data: dict) -> tuple[dict, list[dict]]:
    """Return `export_data` without what every import exclusion leaves out, and those entries."""
    skipped = []
    for exclude in _IMPORT_EXCLUSIONS:
        export_data, newly_skipped = exclude(export_data)
        skipped.extend(newly_skipped)
    return export_data, skipped


def register_import_setup(setup: ImportSetup) -> None:
    """Make both import services call `setup(id_mapper, context)` once before they write.

    For what an owner app's strategies share during one import and the import reports
    afterwards, such as `IDMapper.secret_binder`. It runs once every import guard has
    passed and before the transaction opens, and writes nothing itself.
    """
    _append_once(_IMPORT_SETUPS, setup, "an import setup")


def run_import_setups(id_mapper: IDMapper, context: ImportSetupContext) -> None:
    """Run every import setup on the import's `id_mapper`, in registration order."""
    for setup in _IMPORT_SETUPS:
        setup(id_mapper, context)


def register_import_opening_step(step: ImportOpeningStep) -> None:
    """Make both import services call `step(id_mapper, export_data)` first in their transaction.

    For what an owner app writes for the file as a whole, before any strategy runs. It is
    rolled back with the import, and it may use what an import setup left on `id_mapper`.
    `export_data` holds only the entries the import takes: no skipped ones, and for a paste
    its nodes and their dependencies.
    """
    _append_once(_IMPORT_OPENING_STEPS, step, "an import opening step")


def run_import_opening_steps(id_mapper: IDMapper, export_data: dict) -> None:
    """Run every import opening step on the import's file, in registration order."""
    for step in _IMPORT_OPENING_STEPS:
        step(id_mapper, export_data)


def register_export_post_processor(processor: ExportPostProcessor) -> None:
    """Make every export pass its collected entries through `processor`.

    `processor(export_data, *, policy) -> dict` returns the entries to write, or raises
    the error that refuses the export. It runs before the main entity and version are
    added to the file.
    """
    _append_once(_EXPORT_POST_PROCESSORS, processor, "an export post-processor")


def run_export_post_processors(export_data: dict, *, policy: ExportAccessPolicy) -> dict:
    """Return `export_data` passed through every export post-processor, in registration order."""
    for processor in _EXPORT_POST_PROCESSORS:
        export_data = processor(export_data, policy=policy)
    return export_data


def register_export_exclusion(check: ExportExclusion) -> None:
    """Make every export ask `check` before it bundles a dependency.

    `check(entity_type, entity_id, *, policy) -> str | None` returns why the dependency is
    left out, or None to let the export policy decide. It works by id, without loading the
    entity. A dependency left out this way gets no record of its own in the export's
    `excluded` list: the check covers dependencies that follow another excluded entity.
    """
    _append_once(_EXPORT_EXCLUSIONS, check, "an export exclusion")


def export_exclusion_reason(
    entity_type: str, entity_id: int, *, policy: ExportAccessPolicy
) -> str | None:
    """Return the reason of the first export exclusion that leaves the dependency out, or None."""
    for check in _EXPORT_EXCLUSIONS:
        reason = check(entity_type, entity_id, policy=policy)
        if reason is not None:
            return reason
    return None


def register_composite_main_entity(
    main_entity: str, entity_types: tuple[str, ...], *, display_name: str
) -> None:
    """Declare `main_entity` a file whose main entities are all of `entity_types`.

    An import of such a file treats an entry of every one of `entity_types` as a main
    entity, and a file of any one of them is accepted where `main_entity` is expected.

    Args:
        display_name: How the main entity reads inside a sentence, as in "This file
            contains no {display_name} export.", the error a file of another main entity
            gets.
    """
    if main_entity in _COMPOSITE_MAIN_ENTITIES:
        raise ValueError(f"{main_entity!r} is already registered as a composite main entity.")
    _COMPOSITE_MAIN_ENTITIES[main_entity] = CompositeMainEntity(
        entity_types=tuple(entity_types), display_name=display_name
    )


def composite_main_entity(main_entity: str) -> CompositeMainEntity | None:
    """Return the registration of a composite `main_entity`, or None for a plain one."""
    return _COMPOSITE_MAIN_ENTITIES.get(main_entity)


def composite_entity_types(main_entity: str) -> tuple[str, ...] | None:
    """Return the entity types a composite `main_entity` stands for, or None for a plain one."""
    composite = composite_main_entity(main_entity)
    return None if composite is None else composite.entity_types
