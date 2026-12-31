"""The sandbox's resources as this side of the boundary owns them: the venv or
the custom library in the sandbox service and the binding that says which
organization may reach it, created, changed and removed as one pair.

Every caller that needs the pair goes through here -- the gateway viewset, the
importer, and the data migration that moved `PythonCode.libraries` into the
sandbox -- instead of assembling it once in each of them.

Payloads going upstream are passed through untouched, the way the rest of the
gateway treats them: a field the sandbox learns about reaches it without a change
here. The one exception is `scope`, which this side sets from the organization and
never takes from a caller. What this module adds is the local half -- the binding,
the rules only this database can answer, and the cleanup of an environment whose
binding is gone.
"""

from collections.abc import Iterable

from django.db import transaction
from django.db.models import Q, QuerySet
from foundation.transport.http.errors import ClientNotFoundError
from loguru import logger
from packaging.utils import canonicalize_name
from rbac.models import Organization
from src.shared.models import sandbox_scope
from tables.models.graph_models import (
    ClassificationDecisionTableNode,
    PythonNode,
    WebhookTriggerNode,
)
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tools.models import PythonCodeTool

from proxies.models import AbstractBinding
from proxies.sandbox.clients import SandboxCustomLibraryClient, SandboxVenvClient
from proxies.sandbox.errors import (
    CustomLibraryInUseError,
    FailedVenvCannotBeDefaultError,
    UnknownCustomLibraryError,
    VenvInUseError,
    VenvNameTakenError,
)
from proxies.sandbox.models import SandboxCustomLibraryBinding, SandboxVenvBinding

__all__ = ["CustomLibraryService", "VenvService"]

#: How many owners a refusal names before the rest become a count.
MAX_NAMED_OWNERS = 5
#: The longest venv name the sandbox stores.
VENV_NAME_MAX_LENGTH = 255
#: The status of a venv the sandbox has finished building.
VENV_BUILT_STATUS = "completed"
#: The status of a venv whose build failed: it gives code nothing to run in.
VENV_FAILED_STATUS = "failed"
#: The fields of a library the sandbox accepts back in a venv update.
_LIBRARY_WRITE_FIELDS = ("name", "description", "specification", "version", "is_custom")


def recycle_bin_scope(binding: AbstractBinding) -> str:
    """The scope a venv waits in upstream while its binding is in the recycle bin.

    No organization's scope, and one per binding: the sandbox finds a scope's custom
    libraries and counts the venvs naming a library per scope, so a binned venv must
    be in none an organization uses.
    """
    return f"recycle-bin:{binding.pk}"


def _free_name(name: str, taken: set[str]) -> str:
    """`name`, or the first of `name-2`, `name-3`, ... that is not in `taken`.

    The base is shortened so the result stays within the sandbox's name length.
    """
    if name not in taken:
        return name
    number = 2
    while True:
        suffix = f"-{number}"
        candidate = f"{name[: VENV_NAME_MAX_LENGTH - len(suffix)]}{suffix}"
        if candidate not in taken:
            return candidate
        number += 1


def _without_scope(data: dict) -> dict:
    """The payload minus a caller's `scope`: only this side decides where a row lives."""
    return {key: value for key, value in data.items() if key != "scope"}


def pair_with_bindings(
    page: dict, bindings_by_resource_id: dict[str, AbstractBinding]
) -> list[tuple[dict, AbstractBinding]]:
    """Take `result` off the page and pair each row with the binding that owns it.

    A row the sandbox returned without a binding among these is dropped: it belongs
    to another organization, or to no one. This is what keeps the answer inside the
    organization, so both gateways go through it rather than each filtering its own.
    """
    pairs = []
    for item in page.pop("result", None) or []:
        binding = bindings_by_resource_id.get(str(item.get("id")))
        if binding is not None:
            pairs.append((item, binding))
    return pairs


def _name_or_none(
    client: SandboxVenvClient | SandboxCustomLibraryClient, resource_id: str
) -> str | None:
    """The name the sandbox stores for an environment or library, or None when it could
    not be asked.

    Best effort: the name only labels a user-action record, which must not fail the
    change it describes for want of it.
    """
    try:
        return client.retrieve(resource_id).get("name")
    except Exception:
        logger.exception("Could not read the name of sandbox resource {}", resource_id)
        return None


class VenvService:
    """The sandbox's environments and their bindings, handled as one resource."""

    client_class = SandboxVenvClient

    # Not `list`: a method of that name shadows the builtin for every annotation in
    # this class body, and `list[int]` below would index the method.
    def list_page(
        self,
        bindings: QuerySet[SandboxVenvBinding],
        *,
        search: str | None = None,
        order: str | None = None,
        limit: str | None = None,
        offset: str | None = None,
    ) -> tuple[dict, list[tuple[dict, SandboxVenvBinding]]]:
        """One page of the environments `bindings` reaches, each paired with its binding.

        An environment the sandbox lists without a binding among these is left out: it
        belongs to another organization, or to no one.

        `search` and `order` go upstream untouched: the sandbox owns what they mean, and
        it narrows and sorts before it pages, which this side cannot do afterwards.

        Returns:
            The page without its `result`, and the pairs that would have filled it. What
            an environment looks like in an answer differs per caller, so the page comes
            back carrying only the counts and the links.
        """
        bindings_by_resource_id = {binding.resource_id: binding for binding in bindings}
        with self.client_class() as client:
            page = client.list(
                ids=list(bindings_by_resource_id),
                search=search,
                order=order,
                limit=limit,
                offset=offset,
            )

        pairs = pair_with_bindings(page, bindings_by_resource_id)
        return page, pairs

    def retrieve(self, binding: SandboxVenvBinding) -> dict:
        """The environment this binding points at, as the sandbox reports it."""
        with self.client_class() as client:
            return client.retrieve(binding.resource_id)

    def create(
        self,
        data: dict,
        *,
        org_id: int | None,
        created_by=None,
        created_venv_ids: list[int] | None = None,
    ) -> tuple[SandboxVenvBinding, dict]:
        """Create the environment upstream, then the binding that owns it locally.

        `created_venv_ids` collects the upstream ids of everything created through it,
        for a caller whose own work can still roll back: the binding goes with the
        rollback, the environment does not, and `remove_upstream()` undoes it.

        Returns:
            The new binding and the environment the sandbox stored.

        Raises:
            UnknownCustomLibraryError: Some declared stored library is not this
                organization's. Rendered as 400.
            VenvNameTakenError: The organization already has a venv of this name.
                Rendered as 400.
        """
        self._assert_custom_libraries_owned(data, org_id)
        payload = {**_without_scope(data), "scope": sandbox_scope(org_id)}
        with transaction.atomic():
            self._lock_names(org_id)
            self._assert_name_free(payload.get("name"), org_id)
            with self.client_class() as client:
                venv = client.create(payload)

            if created_venv_ids is not None:
                created_venv_ids.append(venv["id"])

            # TODO: bind the venv and the binding in one transaction -- if this write
            # fails the upstream venv is orphaned (compensation/atomic deferred).
            binding = SandboxVenvBinding.objects.create(
                org_id=org_id,
                created_by=created_by,
                resource_id=str(venv["id"]),
            )
        return binding, venv

    def update(self, binding: SandboxVenvBinding, data: dict) -> dict:
        """Apply a partial change to the environment this binding points at.

        Raises:
            UnknownCustomLibraryError: Some declared stored library is not this
                organization's. Rendered as 400.
            VenvNameTakenError: The new name is another venv's of the organization.
                Rendered as 400.
        """
        self._assert_custom_libraries_owned(data, binding.org_id)
        payload = _without_scope(data)
        with transaction.atomic():
            if "name" in payload:
                self._lock_names(binding.org_id)
                self._assert_name_free(
                    payload["name"], binding.org_id, except_resource_id=binding.resource_id
                )
            with self.client_class() as client:
                return client.update(binding.resource_id, payload)

    def set_default(self, binding: SandboxVenvBinding) -> bool:
        """Make this venv its organization's default, taking the mark off the previous one.

        Returns:
            Whether the mark moved: False when the venv already was the default, or was
            moved to the recycle bin meanwhile.

        Raises:
            FailedVenvCannotBeDefaultError: The venv's build failed and it is not the default
                yet. Rendered as 409.
        """
        # Repeating the call on the current default changes nothing, whatever its build.
        if binding.is_default:
            return False
        if self.retrieve(binding).get("status") == VENV_FAILED_STATUS:
            raise FailedVenvCannotBeDefaultError()
        with transaction.atomic():
            # One row per organization, so two venvs made the default at once take turns.
            self._lock_names(binding.org_id)
            if not SandboxVenvBinding.objects.filter(pk=binding.pk, is_default=False).exists():
                return False
            # The previous default first: the constraint allows one marked venv per organization.
            SandboxVenvBinding.objects.filter(org_id=binding.org_id, is_default=True).update(
                is_default=False
            )
            SandboxVenvBinding.objects.filter(pk=binding.pk).update(is_default=True)
        binding.is_default = True
        return True

    def clear_default(self, binding: SandboxVenvBinding) -> bool:
        """Take the default mark off this venv.

        Returns:
            Whether the venv carried the mark.
        """
        changed = SandboxVenvBinding.objects.filter(pk=binding.pk, is_default=True).update(
            is_default=False
        )
        binding.is_default = False
        return bool(changed)

    def name(self, binding: SandboxVenvBinding) -> str | None:
        """The venv's name as the sandbox stores it; None when it could not be asked."""
        with self.client_class() as client:
            return _name_or_none(client, binding.resource_id)

    @staticmethod
    def default_resource_id(org_id: int | None) -> int | None:
        """The sandbox's id of the organization's default venv, or None when it has none."""
        if org_id is None:
            return None
        resource_id = (
            SandboxVenvBinding.objects.filter(org_id=org_id, is_default=True)
            .values_list("resource_id", flat=True)
            .first()
        )
        return int(resource_id) if resource_id is not None else None

    def delete(self, binding: SandboxVenvBinding, user) -> None:
        """Move an environment no live code runs in to the recycle bin.

        Only live tools and nodes count: the code of binned ones, and code no tool or
        node owns, keeps its link and never blocks. The venv stays in the sandbox, in a
        scope of its own (`recycle_bin_scope`), so no lookup of the organization finds it,
        and its build is called off.

        Raises:
            VenvInUseError: A live tool or node runs in it. Rendered as 409.
        """
        with transaction.atomic(), self.client_class() as client:
            # Locked first, so a tool saved against this venv meanwhile is seen below.
            SandboxVenvBinding.all_objects.select_for_update().get(pk=binding.pk)
            live_owners = self._live_owner_names(
                list(binding.python_codes.values_list("pk", flat=True))
            )
            if live_owners:
                raise VenvInUseError(
                    f"This environment is still used by {self._name_list(live_owners)}. "
                    "Move them to another environment before deleting it."
                )
            # Not a field: the binding has no name of its own, and the user action the bin
            # records reads one from here (`user_audit.targets.describe`).
            binding.name = _name_or_none(client, binding.resource_id)
            # A binned venv is no longer the default, and a restore does not make it one
            # again: the organization may have picked another default meanwhile.
            self.clear_default(binding)
            move_to_recycle_bin(binding, user)
            # Last, so a sandbox failure rolls the move back and the venv stays live.
            client.update(binding.resource_id, {"scope": recycle_bin_scope(binding)})
            # A deleted venv is not built: a restore sends its libraries again.
            client.stop_build(binding.resource_id)

    def names_of(self, bindings: QuerySet[SandboxVenvBinding]) -> dict[int, str]:
        """The sandbox's name of each venv `bindings` reaches, binned ones included, by binding id."""
        _page, pairs = self.list_page(bindings)
        return {binding.pk: venv.get("name") or "" for venv, binding in pairs}

    def missing_custom_libraries(
        self, bindings: QuerySet[SandboxVenvBinding]
    ) -> dict[int, list[str]]:
        """The custom libraries each venv installs that its organization no longer has, by binding id.

        Read for binned venvs: a restore brings them back without these.
        """
        _page, pairs = self.list_page(bindings)
        owned_by_org: dict[int, set[str]] = {}
        missing = {}
        for venv, binding in pairs:
            if binding.org_id not in owned_by_org:
                owned_by_org[binding.org_id] = self._owned_custom_library_names(binding.org_id)
            missing[binding.pk] = sorted(
                self._declared_custom_library_names({"libs": venv.get("libs")})
                - owned_by_org[binding.org_id]
            )
        return missing

    def restore_upstream(self, binding: SandboxVenvBinding) -> tuple[str, str | None]:
        """Bring a restored venv back into its organization upstream.

        Called last in the restore's transaction, once the binding is live again, so a
        failure of any earlier step leaves the sandbox untouched. One update: the
        organization's scope, a free name (`name-2`, `name-3`, ...: the sandbox's name
        rule has no `#`), and the libraries without the custom ones the organization no
        longer has. The libraries are also sent when the venv did not finish building:
        a build started while it was binned found no custom library in its scope, and a
        scope change alone does not build again.

        Returns:
            The name it comes back under, and its old name when it was renamed.
        """
        self._lock_names(binding.org_id)
        with self.client_class() as client:
            venv = client.retrieve(binding.resource_id)
            name = venv.get("name") or ""
            taken = self.names_in_org(binding.org_id, except_resource_id=binding.resource_id)
            free_name = _free_name(name, taken)
            payload: dict = {"scope": sandbox_scope(binding.org_id)}
            if free_name != name:
                payload["name"] = free_name
            libs = venv.get("libs") or []
            missing = self._declared_custom_library_names({"libs": libs}) - (
                self._owned_custom_library_names(binding.org_id)
            )
            if missing or venv.get("status") != VENV_BUILT_STATUS:
                payload["libs"] = [
                    {key: library.get(key) for key in _LIBRARY_WRITE_FIELDS if key in library}
                    for library in libs
                    if not (
                        library.get("is_custom") and canonicalize_name(library["name"]) in missing
                    )
                ]
            client.update(binding.resource_id, payload)
        return free_name, (name if free_name != name else None)

    def remove_binned(self, binding: SandboxVenvBinding) -> None:
        """Remove a binned venv from the sandbox, before its binding is purged.

        A venv the sandbox no longer has counts as removed. Any other failure is raised,
        so the purge rolls back and the venv stays in the bin.
        """
        with self.client_class() as client:
            try:
                client.remove(binding.resource_id)
            except ClientNotFoundError:
                logger.info("Venv {} was already gone from the sandbox", binding.resource_id)

    def remove_upstream(self, venv_ids: Iterable[int]) -> None:
        """Delete environments a caller created upstream, after that caller rolled back.

        The rollback already took their bindings with it. Left alone, the sandbox
        would keep an environment no organization can see, use, or delete through
        the API -- only directly in its database.

        Best effort by design: the caller has already failed and must be told about
        that failure, not about a failed cleanup.
        """
        venv_ids = list(venv_ids)
        if not venv_ids:
            return
        with self.client_class() as client:
            for venv_id in venv_ids:
                try:
                    client.remove(str(venv_id))
                except Exception:
                    logger.exception(
                        "Could not remove venv {} created by work that rolled back", venv_id
                    )

    def names_in_org(self, org_id: int, *, except_resource_id: str | None = None) -> set[str]:
        """The names of the organization's venvs, leaving out one of them if asked."""
        bindings = SandboxVenvBinding.objects.filter(org_id=org_id)
        if except_resource_id is not None:
            bindings = bindings.exclude(resource_id=except_resource_id)
        _page, pairs = self.list_page(bindings)
        return {venv.get("name") for venv, _binding in pairs}

    @staticmethod
    def _lock_names(org_id: int | None) -> None:
        """Hold the organization's row until the caller's transaction ends.

        The names live in the sandbox, so no constraint here can keep two of them
        apart: two requests checking the same name at once would both find it free.
        Locking the organization makes the check and the write one step per org.
        Setting the default takes the same lock, so two venvs made the default at once
        take turns.
        """
        if org_id is not None:
            list(Organization.objects.select_for_update().filter(pk=org_id).values_list("pk"))

    def _assert_name_free(
        self, name, org_id: int | None, *, except_resource_id: str | None = None
    ) -> None:
        """Refuse a venv name the organization already uses.

        Without an organization there is nothing the name has to be unique in. A name
        that is not a string is left for the sandbox to refuse.

        Raises:
            VenvNameTakenError: Another venv of the organization has this name.
        """
        if org_id is None or not isinstance(name, str):
            return
        if name in self.names_in_org(org_id, except_resource_id=except_resource_id):
            raise VenvNameTakenError(
                f"This organization already has a virtual environment named '{name}'."
            )

    def _assert_custom_libraries_owned(self, data: dict, org_id: int | None) -> None:
        """Refuse a venv that names a stored library the organization does not have.

        A stored library is named, not pointed at by id, and the sandbox knows
        nothing about organizations: left unchecked, a venv could name another
        organization's private package and have the build install it.

        Raises:
            UnknownCustomLibraryError: Some name is not this organization's.
        """
        declared = self._declared_custom_library_names(data)
        if not declared:
            return
        unknown = declared - self._owned_custom_library_names(org_id)
        if unknown:
            raise UnknownCustomLibraryError(
                f"This organization has no custom library named {self._name_list(sorted(unknown))}."
            )

    @staticmethod
    def _declared_custom_library_names(data: dict) -> set[str]:
        """The stored libraries a payload names, under the spelling the sandbox stores.

        An entry without the marking is a package index lookup and names no stored
        library, whatever it is called.
        """
        return {
            canonicalize_name(library["name"])
            for library in data.get("libs") or []
            if isinstance(library, dict) and library.get("is_custom") and library.get("name")
        }

    @staticmethod
    def _owned_custom_library_names(org_id: int | None) -> set[str]:
        """Every stored library this organization may name. Without an org, none."""
        if org_id is None:
            return set()
        bindings = SandboxCustomLibraryBinding.objects.filter(org_id=org_id)
        _page, pairs = CustomLibraryService().list_page(bindings)
        return {canonicalize_name(library["name"]) for library, _ in pairs if library.get("name")}

    @staticmethod
    def _live_owner_names(code_ids: list[int]) -> list[str]:
        """The live tools and nodes whose code runs in the venv, sorted.

        `objects` leaves out binned tools and the nodes of binned flows: they never keep
        a venv. Code no tool or node owns is in none of these lists.
        """
        if not code_ids:
            return []
        names = {
            *PythonCodeTool.objects.filter(python_code_id__in=code_ids).values_list(
                "name", flat=True
            ),
            *PythonNode.objects.filter(python_code_id__in=code_ids).values_list(
                "node_name", flat=True
            ),
            *WebhookTriggerNode.objects.filter(python_code_id__in=code_ids).values_list(
                "node_name", flat=True
            ),
            *ClassificationDecisionTableNode.objects.filter(
                Q(pre_python_code_id__in=code_ids) | Q(post_python_code_id__in=code_ids)
            ).values_list("node_name", flat=True),
        }
        return sorted(names)

    @staticmethod
    def _name_list(names: list[str]) -> str:
        shown = ", ".join(names[:MAX_NAMED_OWNERS])
        if len(names) > MAX_NAMED_OWNERS:
            shown = f"{shown} and {len(names) - MAX_NAMED_OWNERS} more"
        return shown


class CustomLibraryService:
    """The sandbox's custom libraries and their bindings, handled as one resource.

    A library's wheels have no binding of their own, so every wheel call takes the
    library's binding: that is what says the organization may reach them at all.
    """

    client_class = SandboxCustomLibraryClient

    def list_page(
        self,
        bindings: QuerySet[SandboxCustomLibraryBinding],
        *,
        limit: str | None = None,
        offset: str | None = None,
    ) -> tuple[dict, list[tuple[dict, SandboxCustomLibraryBinding]]]:
        """One page of the libraries `bindings` reaches, each paired with its binding.

        Returns:
            The page without its `result`, and the pairs that would have filled it.
            What a library looks like in an answer differs per caller, so the page
            comes back carrying only the counts and the links.
        """
        bindings_by_resource_id = {binding.resource_id: binding for binding in bindings}
        with self.client_class() as client:
            page = client.list(
                ids=list(bindings_by_resource_id),
                limit=limit,
                offset=offset,
            )

        pairs = pair_with_bindings(page, bindings_by_resource_id)
        return page, pairs

    def retrieve(self, binding: SandboxCustomLibraryBinding) -> dict:
        """The library this binding points at, as the sandbox reports it."""
        with self.client_class() as client:
            return client.retrieve(binding.resource_id)

    def create(
        self,
        file,
        *,
        org_id: int | None,
        created_by=None,
        created_library_ids: list[str] | None = None,
    ) -> tuple[SandboxCustomLibraryBinding, dict]:
        """Create the library upstream from a wheel, then the binding that owns it.

        No name is ever passed: the sandbox reads it off the wheel's own filename, so
        the registered name and the distribution it serves can never come apart.

        Args:
            created_library_ids: Collects the sandbox id the moment the library exists
                upstream, before the binding is written, so a caller that rolls back
                can remove it even when the binding insert is what failed.

        Returns:
            The new binding and the library the sandbox stored.
        """
        with self.client_class() as client:
            library = client.create(file, scope=sandbox_scope(org_id))
        if created_library_ids is not None:
            created_library_ids.append(str(library["id"]))

        # TODO: bind the library and the binding in one transaction -- if this write
        # fails the upstream library is orphaned (compensation/atomic deferred).
        binding = SandboxCustomLibraryBinding.objects.create(
            org_id=org_id,
            created_by=created_by,
            resource_id=str(library["id"]),
        )
        return binding, library

    def delete(self, binding: SandboxCustomLibraryBinding) -> str | None:
        """Delete a library no live venv installs, upstream and here. Permanent.

        Only live venvs count: a binned venv waits in a scope of its own upstream, so the
        sandbox's own check (a 409 while a venv still names the library) never sees it
        either. That check stays the backstop for a venv created during this delete.

        Returns:
            The library's name, read just before it is removed, since nothing can
            tell it afterwards; None when the sandbox could not be asked.

        Raises:
            CustomLibraryInUseError: A live venv installs it. Rendered as 409.
        """
        with self.client_class() as client:
            name = _name_or_none(client, binding.resource_id)
            if name is not None:
                users = self._live_venv_names_installing(binding.org_id, name)
                if users:
                    raise CustomLibraryInUseError(
                        f"This custom library is installed by {VenvService._name_list(users)}. "
                        "Remove it from them before deleting it."
                    )
            client.remove(binding.resource_id)
        binding.delete()
        return name

    @staticmethod
    def _live_venv_names_installing(org_id: int, library_name: str) -> list[str]:
        """The organization's live venvs that install the library `library_name`, sorted."""
        wanted = canonicalize_name(library_name)
        _page, pairs = VenvService().list_page(SandboxVenvBinding.objects.filter(org_id=org_id))
        return sorted(
            venv.get("name") or ""
            for venv, _binding in pairs
            if wanted in VenvService._declared_custom_library_names({"libs": venv.get("libs")})
        )

    def bindings_by_name(self, org_id: int) -> dict[str, SandboxCustomLibraryBinding]:
        """Every library of the organization, keyed by its canonical name.

        A venv names a custom library rather than pointing at it, and a name is unique
        only within one organization, so the lookup never leaves `org_id`.
        """
        bindings = SandboxCustomLibraryBinding.objects.filter(org_id=org_id)
        _page, pairs = self.list_page(bindings)
        return {
            canonicalize_name(library["name"]): binding
            for library, binding in pairs
            if library.get("name")
        }

    def remove_upstream(self, library_ids: Iterable[str]) -> None:
        """Delete libraries a caller created upstream, after that caller rolled back.

        The rollback already took their bindings with it. Remove the venvs that
        install them first: the sandbox refuses to delete a library a venv names.

        Best effort by design: the caller has already failed and must be told about
        that failure, not about a failed cleanup.
        """
        library_ids = list(library_ids)
        if not library_ids:
            return
        with self.client_class() as client:
            for library_id in library_ids:
                try:
                    client.remove(str(library_id))
                except Exception:
                    logger.exception(
                        "Could not remove custom library {} created by work that rolled back",
                        library_id,
                    )

    def name(self, binding: SandboxCustomLibraryBinding) -> str | None:
        """The library's name as the sandbox stores it; None when it could not be asked."""
        with self.client_class() as client:
            return _name_or_none(client, binding.resource_id)

    def list_wheels(self, binding: SandboxCustomLibraryBinding) -> list[dict]:
        """Every version of this library, as the sandbox reports them."""
        with self.client_class() as client:
            return client.list_wheels(binding.resource_id)

    def retrieve_wheel(self, binding: SandboxCustomLibraryBinding, wheel_id: str) -> dict:
        """One version of this library."""
        with self.client_class() as client:
            return client.retrieve_wheel(binding.resource_id, wheel_id)

    def download_wheel(
        self, binding: SandboxCustomLibraryBinding, wheel_id: str
    ) -> tuple[bytes, str | None]:
        """The wheel's bytes and the `content-disposition` the sandbox named it with."""
        with self.client_class() as client:
            return client.download_wheel(binding.resource_id, wheel_id)

    def upload_wheel(self, binding: SandboxCustomLibraryBinding, file) -> dict:
        """Store an uploaded wheel or source archive as a new version of this library."""
        with self.client_class() as client:
            return client.upload_wheel(binding.resource_id, file)

    def remove_wheel(self, binding: SandboxCustomLibraryBinding, wheel_id: str) -> None:
        """Delete one version of this library."""
        with self.client_class() as client:
            client.remove_wheel(binding.resource_id, wheel_id)
