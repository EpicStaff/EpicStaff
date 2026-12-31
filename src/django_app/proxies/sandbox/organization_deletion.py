"""The sandbox's part in deleting an organization.

The organization's venv and custom library bindings go with the cascade, but the venvs,
wheels and library files they point at live in the sandbox, which the cascade never
reaches. Once the delete commits, the sandbox is asked to remove them: a failure is logged
and never undoes the delete.
"""

from foundation.transport.http import ClientError
from loguru import logger
from rbac.governance.organization_deletion import OrganizationDeletionCounts, PostCommitCleanup
from rbac.models import Organization

from proxies.sandbox.clients import SandboxCustomLibraryClient, SandboxVenvClient
from proxies.sandbox.models import SandboxCustomLibraryBinding, SandboxVenvBinding


class SandboxOrganizationDeletion:
    """Removes a deleted organization's venvs and custom libraries from the sandbox once the delete commits."""

    def resource_names(self) -> dict[str, str]:
        # A binding is the organization's only record of a sandbox venv or custom library,
        # the row its lists show.
        return {
            "proxies.SandboxVenvBinding": "venvs",
            "proxies.SandboxCustomLibraryBinding": "custom_libraries",
        }

    def excluded_resource_labels(self) -> frozenset[str]:
        return frozenset()

    def count_external_artifacts(self, organization: Organization) -> dict[str, int]:
        # Each venv and library is already reported through its binding.
        return {}

    def count(self, organization: Organization) -> OrganizationDeletionCounts:
        # The sweep deletes no row; the bindings go with the cascade.
        return OrganizationDeletionCounts()

    def sweep(self, organization: Organization) -> PostCommitCleanup | None:
        """Delete no row; return the removal of the organization's venvs and libraries from the sandbox, to run once the delete commits."""
        # Captured now: the cascade that follows deletes the bindings and clears organization.pk.
        organization_id = organization.pk
        # all_objects: binned venvs are still in the sandbox, waiting to be restored.
        venv_ids = list(
            SandboxVenvBinding.all_objects.filter(org=organization).values_list(
                "resource_id", flat=True
            )
        )
        library_ids = list(
            SandboxCustomLibraryBinding.objects.filter(org=organization).values_list(
                "resource_id", flat=True
            )
        )
        if not venv_ids and not library_ids:
            return None

        def remove_from_sandbox() -> None:
            # Venvs first: the sandbox refuses to remove a library while a venv still names it.
            self._remove(SandboxVenvClient, "venv", organization_id, venv_ids)
            self._remove(SandboxCustomLibraryClient, "custom library", organization_id, library_ids)

        return remove_from_sandbox

    @staticmethod
    def _remove(
        client_class: type[SandboxVenvClient | SandboxCustomLibraryClient],
        kind: str,
        organization_id: int,
        resource_ids: list[str],
    ) -> None:
        if not resource_ids:
            return
        with client_class() as client:
            for resource_id in resource_ids:
                try:
                    client.remove(resource_id)
                except ClientError as error:
                    logger.error(
                        "Could not remove {} {} of deleted organization {} from the sandbox: "
                        "{!r}. Nothing retries it",
                        kind,
                        resource_id,
                        organization_id,
                        error,
                    )
