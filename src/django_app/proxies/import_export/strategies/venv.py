"""Import/export of the virtual environments Python code runs in.

The environment lives in the sandbox service; this side owns only the binding that
says which organization may reach it. So a strategy entry is a pair: the upstream
venv and the local binding, created together and addressed from the file by the
binding's pk like every other entity.

Reuse matters here beyond saving a build: `PythonCodeTool` is matched for reuse on
the venv its code points at, so an import that re-created an identical environment
would also re-create every tool running in it.
"""

from django.db.models import Q
from import_export.enums import EntityType
from import_export.id_mapper import IDMapper
from import_export.import_context import ImportContext
from import_export.strategies.base import EntityImportExportStrategy
from packaging.utils import canonicalize_name
from rbac.authorship import resolve_author
from rbac.models.enums import Permission, ResourceType
from rest_framework.exceptions import PermissionDenied
from user_audit.targets import TargetDescription, target_type
from utils.naming import ensure_unique_slug

from proxies.import_export.serializers.venv import VenvImportSerializer
from proxies.sandbox.models import SandboxVenvBinding
from proxies.sandbox.services import CustomLibraryService, VenvService

# Mirrors VenvStatus in the sandbox service; the gateway passes the value through.
FAILED_STATUS = "failed"
# Mirrors the length of the sandbox's venv name column.
VENV_NAME_MAX_LENGTH = 255


class VenvStrategy(EntityImportExportStrategy):
    entity_type = EntityType.VENV
    resource_type = ResourceType.VENVS
    serializer_class = VenvImportSerializer

    def get_instance(self, entity_id: int) -> SandboxVenvBinding | None:
        return SandboxVenvBinding.objects.filter(id=entity_id).first()

    def get_preview_data(self, instance: SandboxVenvBinding) -> dict:
        """Name the environment rather than its binding id, which means nothing to a reader."""
        venv = VenvService().retrieve(instance)
        return {"id": instance.pk, "name": venv.get("name")}

    def describe_target(self, instance: SandboxVenvBinding) -> TargetDescription:
        """Name the binding after the environment the sandbox stores: the binding has no name."""
        return TargetDescription(
            type=target_type(SandboxVenvBinding),
            id=str(instance.pk),
            name=self.get_preview_data(instance)["name"],
        )

    def extract_dependencies_from_instance(self, instance: SandboxVenvBinding) -> dict:
        """The custom libraries the environment installs, so the archive carries them.

        Looked up by name in the environment's own organization: a library name is
        unique only there.
        """
        names = {
            canonicalize_name(library["name"])
            for library in VenvService().retrieve(instance).get("libs") or []
            if library.get("is_custom") and library.get("name")
        }
        if not names or instance.org_id is None:
            return {}
        bindings = CustomLibraryService().bindings_by_name(instance.org_id)
        return {
            EntityType.CUSTOM_LIBRARY: [bindings[name].pk for name in names if name in bindings]
        }

    def export_entity(self, instance: SandboxVenvBinding) -> dict:
        """The environment as the file carries it."""
        venv = VenvService().retrieve(instance)
        return {
            "id": instance.pk,
            "name": venv.get("name"),
            "libs": [self._export_lib(lib) for lib in venv.get("libs") or []],
        }

    def get_org_scope_q(self, org_id: int) -> Q:
        if org_id is None:
            return Q()
        return Q(org_id=org_id)

    def find_existing(
        self, data: dict, id_mapper: IDMapper, org_id: int | None = None
    ) -> SandboxVenvBinding | None:
        """Reuse an environment of this org with the same name and the same libraries.

        Without an org there is nothing to scope reuse to, so a fresh environment is
        created rather than some other tenant's being adopted. A build that failed is
        passed over: handing the flow a known-broken environment is worse than
        building another one.
        """
        if org_id is None:
            return None

        name = data.get("name")
        libraries = self._library_key(data.get("libs") or [])
        _page, pairs = VenvService().list_page(
            SandboxVenvBinding.objects.filter(self.get_org_scope_q(org_id))
        )

        for venv, binding in pairs:
            if venv.get("status") == FAILED_STATUS or venv.get("name") != name:
                continue
            if self._library_key(venv.get("libs") or []) != libraries:
                continue
            return binding
        return None

    def create_entity(self, data: dict, id_mapper: IDMapper, **kwargs) -> SandboxVenvBinding:
        """Create the environment upstream, then the binding that owns it locally.

        The upstream write is not covered by the import's transaction, so the new id
        goes to the import context (`discard_created`) for a rollback to remove.

        Raises:
            PermissionDenied: The caller may not create virtual environments. Raised
                before anything reaches the sandbox.
        """
        # The import services collect a missing CREATE and refuse only after every
        # entry ran; by then the sandbox could already be installing the libraries.
        effective_permissions = kwargs.get("effective_permissions")
        if effective_permissions is not None and not effective_permissions.can(
            ResourceType.VENVS, Permission.CREATE
        ):
            raise PermissionDenied(
                f"Missing CREATE permission on: {ResourceType.VENVS.value}. No changes were made."
            )
        serializer = self.serializer_class(data=data)
        serializer.is_valid(raise_exception=True)
        declared = serializer.validated_data
        org_id = kwargs.get("org_id")

        service = VenvService()
        name = declared["name"]
        if org_id is not None:
            # Same name, other libraries: `find_existing` passed it over, and the name
            # must stay unique in the org, so the imported one is renamed.
            name = ensure_unique_slug(
                name, list(service.names_in_org(org_id)), VENV_NAME_MAX_LENGTH
            )
        binding, _venv = service.create(
            {"name": name, "libs": [dict(lib) for lib in declared["libs"]]},
            org_id=org_id,
            created_by=resolve_author(kwargs.get("user")),
            created_venv_ids=self._created_venv_ids(kwargs.get("import_context")),
        )
        return binding

    def _created_venv_ids(self, import_context: ImportContext | None) -> list[int] | None:
        return import_context.created_by(self) if import_context is not None else None

    def discard_created(self, created: list[int]) -> None:
        """Remove the upstream environments of a failed import; best effort."""
        VenvService().remove_upstream(created)

    @staticmethod
    def _export_lib(lib: dict) -> dict:
        """One library as the file carries it: a name and what to resolve it against.

        `version` is not carried: it holds the author's pin and the build's own
        result in one field, so a pin with no specification of its own is written
        out as a specifier instead, and a resolved version is dropped.

        A custom library is marked `is_custom`, so the importing side installs the
        stored package rather than whatever a package index answers to that name.
        An ordinary library keeps the shape files of earlier releases have.
        """
        specification = lib.get("specification") or ""
        version = lib.get("version")
        if not specification and version:
            specification = f"=={version}"
        exported = {"name": lib.get("name"), "specification": specification}
        if lib.get("is_custom"):
            exported["is_custom"] = True
        return exported

    @staticmethod
    def _library_key(libs: list[dict]) -> frozenset[tuple[str, str, bool]]:
        """What makes two environments the same set of libraries, order aside.

        Names are canonicalized the way the sandbox canonicalizes them, so `Pydantic`
        and `pydantic` do not read as two different libraries and build a duplicate.

        Where the package comes from is part of what makes them the same: a stored
        library and a package index entry of that name are two different packages,
        and reusing one for the other would install something the file never asked
        for.
        """
        return frozenset(
            (
                canonicalize_name(lib.get("name") or ""),
                (lib.get("specification") or "").strip(),
                bool(lib.get("is_custom")),
            )
            for lib in libs
        )
