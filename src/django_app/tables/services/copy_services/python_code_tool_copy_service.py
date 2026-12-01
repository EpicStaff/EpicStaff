from django.db import transaction
from django.db.models import Q
from rbac.access.entity_permissions.reference_guard import EntityReferenceGuard
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.authorship import record_last_edit, resolve_author
from tables.models import Label
from tables.models.python_models import PythonCodeTool
from tables.serializers.utils.description_sanitizer import sanitize_description
from tables.services.copy_services.base_copy_service import BaseCopyService
from tables.services.copy_services.helpers import copy_python_code, next_copy_name
from tables.services.secrets.secret_use_service import SecretActor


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
    ) -> PythonCodeTool:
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

            new_tool = PythonCodeTool.objects.create(
                name=new_name,
                description=sanitize_description(tool.description),
                variables=tool.variables,
                python_code=new_code,
                org_id=target_org_id,
                created_by=resolve_author(user),
            )
            record_last_edit(new_tool, user)

        new_tool.labels.set(tool.labels.filter(scope=Label.Scope.TOOL, org_id=target_org_id))
        return new_tool
