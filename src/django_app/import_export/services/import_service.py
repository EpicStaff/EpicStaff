from loguru import logger
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.authorship import record_last_edits
from rbac.models import LastEditTrackedModel
from rbac.models.enums import Permission
from rest_framework.exceptions import PermissionDenied
from src.shared.models import UserAction
from tables.services.checked_save_locks import lock_org_checked_saves
from tables.services.storage_service.archive_unpacking.extraction_guard import ArchiveLimitExceeded
from user_audit.actor import Actor
from user_audit.context import mark_request_handled
from user_audit.recorder import record_user_action

from import_export.archive import ImportArchive, InvalidArchiveError
from import_export.constants import DEPENDENCY_ORDER
from import_export.hooks import (
    ImportGuardContext,
    ImportGuardStage,
    ImportSetupContext,
    composite_entity_types,
    run_import_guards,
    run_import_opening_steps,
    run_import_setups,
)
from import_export.id_mapper import IDMapper
from import_export.import_context import ImportContext
from import_export.preparation import leave_out_entries_not_imported, prepare_import_data
from import_export.registry import EntityRegistry
from import_export.schemas import ImportSettings


class ImportService:
    def __init__(self, registry: EntityRegistry):
        self.registry = registry

    def import_data(
        self,
        export_data: dict,
        main_entity: str,
        settings: ImportSettings = None,
        org_id: int | None = None,
        user=None,
        effective_permissions=None,
        archive: ImportArchive | None = None,
        actor: Actor | None = None,
        **strategy_kwargs,
    ):
        """Import `export_data` into `org_id`, `main_entity` being the file's main type.

        In a file of a composite main entity (`register_composite_main_entity`) every
        entity type it stands for is a main type.

        `effective_permissions=None` means a trusted internal caller: the permission
        checks (CREATE on each new resource, and the import guards' own, such as USE for
        trigger nodes or for a file naming secrets) are skipped, and no placeholder secret
        is created. Every import guard (`register_import_guard`) runs before anything is
        written, on the file as uploaded and on the prepared file.
        `strategy_kwargs` reach every strategy's `import_entity` as keyword arguments.

        Entries of an unsupported or switched-off entity type are not created, nor are
        models whose provider this server lacks and the configs on them; the returned
        IDMapper's `skipped` lists them.

        The secrets that code declares and that entities link are bound to the organization's
        secrets of those names by the returned IDMapper's `secret_binder` (see `register_import_setup`). It also
        decides the names in the file's secret markers, before the first strategy runs
        (see `register_import_opening_step`), and lists the placeholder secrets it created,
        the existing secrets it found and the names left without one.

        Each main entity the file creates is recorded as a `created` user action by name
        (`updated` for one written over an existing row); dependencies it pulls in and
        entities it reuses are not. An import that creates nothing records nothing.

        Args:
            actor: Who the records name. None names the caller of the request being
                served; an import run outside a request (an import job) records
                nothing unless it names one.
        """
        if settings is None:
            settings = ImportSettings()
        mark_request_handled()
        main_types = composite_entity_types(main_entity) or (main_entity,)

        # The file is mapped only onto items the importer may view; a trusted internal
        # import onto any item of the organization.
        id_mapper = IDMapper._for_importer(_entity_permissions_of(effective_permissions, org_id))
        denied_resources = set()
        self._run_import_guards(
            export_data, "before_prepare", org_id, user, effective_permissions, settings
        )
        export_data, id_mapper.skipped = leave_out_entries_not_imported(
            prepare_import_data(export_data, organization_id=org_id),
            self.registry,
            organization_id=org_id,
        )
        # Refused here, before the transaction opens, so nothing is written.
        self._run_import_guards(
            export_data, "after_prepare", org_id, user, effective_permissions, settings
        )
        run_import_setups(
            id_mapper,
            ImportSetupContext(
                effective_permissions=effective_permissions,
                user=user,
                organization_id=org_id,
                actor=actor,
            ),
        )
        created_resources: list[LastEditTrackedModel] = []
        # What strategies create outside the transaction (in other services, in object
        # storage); a rollback has to undo it by hand.
        import_context = ImportContext()

        try:
            with id_mapper._writing():
                lock_org_checked_saves(org_id)
                run_import_opening_steps(id_mapper, export_data)
                ordered_types = self._resolve_import_order(export_data)

                for entity_type in ordered_types:
                    if not self.registry.has_strategy(entity_type):
                        logger.warning(
                            "Skipping unsupported entity type {} during import (no longer supported)",
                            entity_type,
                        )
                        continue

                    entities = export_data.get(entity_type, [])
                    strategy = self.registry.get_strategy(entity_type)

                    entities = strategy.order_entries(entities)

                    for entity_data in entities:
                        denied_resources |= self._import_single_entity(
                            entity_data,
                            entity_type,
                            strategy,
                            id_mapper,
                            entity_type in main_types,
                            settings=settings,
                            org_id=org_id,
                            user=user,
                            effective_permissions=effective_permissions,
                            created_resources=created_resources,
                            import_context=import_context,
                            archive=archive,
                            actor=actor,
                            **strategy_kwargs,
                        )

                if denied_resources:
                    names = ", ".join(sorted(r.value for r in denied_resources))
                    raise PermissionDenied(
                        f"Missing CREATE permission on: {names}. No changes were made."
                    )
                record_last_edits(created_resources, user)
        except Exception as error:
            import_context.discard_created()
            if isinstance(error, ArchiveLimitExceeded):
                raise InvalidArchiveError(str(error), code="invalid_archive") from error
            raise

        return id_mapper, self.registry

    @staticmethod
    def _run_import_guards(
        export_data: dict,
        stage: ImportGuardStage,
        org_id: int | None,
        user,
        effective_permissions,
        settings: ImportSettings,
    ) -> None:
        run_import_guards(
            ImportGuardContext(
                export_data=export_data,
                effective_permissions=effective_permissions,
                user=user,
                organization_id=org_id,
                site="sync_import",
                stage=stage,
                replace_existing=settings.replace_existing,
            )
        )

    def _resolve_import_order(self, export_data: dict) -> list[str]:
        """
        Topological sort based on dependencies.
        """
        # Entities will be imported from top to bottom based on this list
        sorted_keys = [
            entity_type for entity_type in DEPENDENCY_ORDER if entity_type in export_data
        ]

        return sorted_keys

    def _import_single_entity(
        self,
        entity_data,
        entity_type,
        strategy,
        id_mapper,
        is_main,
        settings: ImportSettings = None,
        org_id=None,
        user=None,
        effective_permissions=None,
        *,
        created_resources: list[LastEditTrackedModel],
        actor: Actor | None,
        **kwargs,
    ):
        old_id = entity_data["id"]
        if strategy.skipped_by(settings):
            return set()

        existing = strategy.find_reused(entity_data, id_mapper, is_main=is_main, org_id=org_id)
        was_created = existing is None

        denied = set()
        if was_created and effective_permissions is not None:
            for created_type in (entity_type, *strategy.nested_entity_types(entity_data)):
                # A type with no strategy is created without a permission check.
                resource = (
                    self.registry.get_strategy(created_type).created_resource_type(entity_data)
                    if self.registry.has_strategy(created_type)
                    else None
                )
                if resource is not None and not effective_permissions.can(
                    resource, Permission.CREATE
                ):
                    denied.add(resource)

        kwargs["org_id"] = org_id
        kwargs["user"] = user

        instance = strategy.import_entity(
            entity_data,
            id_mapper,
            is_main,
            settings=settings,
            reusable=existing,
            effective_permissions=effective_permissions,
            **kwargs,
        )
        if instance is None:
            return denied
        if was_created and isinstance(instance, LastEditTrackedModel):
            created_resources.append(instance)
        # Some strategies (e.g. GraphStrategy) register their own mapping
        # at creation time so downstream logic within the same
        # create_entity call can resolve it. Don't overwrite that mapping.
        if not id_mapper.has_mapping(entity_type, old_id):
            id_mapper.map(entity_type, old_id, instance.pk, was_created)
        if is_main and id_mapper.was_created(entity_type, old_id):
            record_user_action(
                action=(
                    UserAction.UPDATED
                    if id_mapper.was_replaced(entity_type, old_id)
                    else UserAction.CREATED
                ),
                org_id=org_id,
                target=instance,
                target_description=strategy.describe_target(instance),
                actor=actor,
            )
        return denied


def _entity_permissions_of(effective_permissions, org_id: int | None):
    """The importer's actions on single items; None for a trusted internal import."""
    if effective_permissions is None:
        return None
    return EntityPermissionResolver(effective_permissions, org_id)
