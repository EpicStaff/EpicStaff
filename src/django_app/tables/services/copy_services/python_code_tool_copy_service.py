import re

from django.db import transaction
from django.db.models import Q
from proxies.sandbox.errors import VenvNameTakenError
from proxies.sandbox.models import SandboxVenvBinding
from proxies.sandbox.services import VenvService
from rbac.access.entity_permissions.reference_guard import EntityReferenceGuard
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.authorship import record_last_edit, resolve_author
from tables.models import Label
from tables.models.python_models import PythonCodeTool
from tables.serializers.utils.description_sanitizer import sanitize_description
from tables.services.copy_services.base_copy_service import BaseCopyService, _CopyResult
from tables.services.copy_services.helpers import copy_python_code, next_copy_name
from tables.services.secrets.secret_use_service import SecretActor

# A venv name holds only these characters (the sandbox's Venv.name pattern).
_VENV_NAME_FORBIDDEN = re.compile(r"[^A-Za-z0-9 _-]+")
# Leaves room for the " <n>" a taken name gets within the 255 a venv name may have.
_VENV_NAME_BASE_LENGTH = 240
# How many names a copy's venv tries before the copy fails: the base name, then " 2"...
_VENV_NAME_ATTEMPTS = 20


def venv_name_for_copy(copy_name: str) -> str:
    """Return the name of the venv a copy's libraries get: the copy's name, as a venv name.

    Characters a venv name cannot hold (`#` in "PostgreSQL Search Tool #2") become
    spaces, and runs of spaces collapse to one.
    """
    cleaned = " ".join(_VENV_NAME_FORBIDDEN.sub(" ", copy_name).split())
    return cleaned[:_VENV_NAME_BASE_LENGTH].strip() or "Tool"


class PythonCodeToolCopyService(BaseCopyService):
    """Copy a python tool with its code, variables and tool labels.

    The copy's code declares the secrets the source's does, each a reference made anew:
    one the acting user may not use refuses the copy before anything is written, naming
    it. `copy_python_code` then holds a plugin's service account to the secrets it may
    reference.
    """

    def copy(
        self,
        tool: PythonCodeTool,
        name: str | None = None,
        org_id: int | None = None,
        user=None,
    ) -> _CopyResult:
        """Copy `tool` into `org_id` (its own org by default) as a custom tool.

        A copy of a built-in tool that declares libraries gets its own venv with them:
        the copy no longer runs in the built-in tools' venv, so without one its code
        would fail on import. The venv is created in the sandbox before the copy is
        stored, and removed from it again when the copy fails.

        Raises:
            VenvNameTakenError: Every name the copy's venv may take is taken.
        """
        target_org_id = org_id if org_id is not None else tool.org_id
        base_name = name if name else tool.name
        # A copy without an acting user is internal and checks nothing.
        if user is not None:
            EntityReferenceGuard(
                EntityPermissionResolver.for_user(user, target_org_id)
            )._assert_may_copy(
                "python_tool",
                {"secret": [secret.pk for secret in tool.python_code.linked_secrets()]},
            )
        created_venv_ids: list[int] = []

        try:
            with transaction.atomic():
                new_name = next_copy_name(
                    PythonCodeTool,
                    org_id=target_org_id,
                    base_name=base_name,
                    also_taken=Q(built_in=True),
                )
                new_code = copy_python_code(
                    tool.python_code,
                    actor=SecretActor.for_user(user, target_org_id),
                )
                if tool.built_in and tool.libraries:
                    new_code.venv = self._create_libraries_venv(
                        tool,
                        copy_name=new_name,
                        org_id=target_org_id,
                        user=user,
                        created_venv_ids=created_venv_ids,
                    )
                    new_code.save(update_fields=["venv"])

                new_tool = PythonCodeTool.objects.create(
                    name=new_name,
                    description=sanitize_description(tool.description),
                    variables=tool.variables,
                    use_storage=tool.use_storage,
                    python_code=new_code,
                    org_id=target_org_id,
                    created_by=resolve_author(user),
                )
                record_last_edit(new_tool, user)
        except Exception:
            VenvService().remove_upstream(created_venv_ids)
            raise

        new_tool.labels.set(tool.labels.filter(scope=Label.Scope.TOOL, org_id=target_org_id))
        return _CopyResult(new_tool)

    @staticmethod
    def _create_libraries_venv(
        tool: PythonCodeTool,
        *,
        copy_name: str,
        org_id: int | None,
        user,
        created_venv_ids: list[int],
    ) -> SandboxVenvBinding:
        """Create the venv a copy of `tool` runs in, under the first free name."""
        base_name = venv_name_for_copy(copy_name)
        taken_error: VenvNameTakenError | None = None
        for attempt in range(1, _VENV_NAME_ATTEMPTS + 1):
            venv_name = base_name if attempt == 1 else f"{base_name} {attempt}"
            try:
                binding, _ = VenvService().create(
                    {"name": venv_name, "libs": tool.libraries},
                    org_id=org_id,
                    created_by=resolve_author(user),
                    created_venv_ids=created_venv_ids,
                )
            except VenvNameTakenError as error:
                taken_error = error
                continue
            return binding
        raise taken_error
