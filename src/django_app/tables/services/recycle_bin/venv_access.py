"""A restore never brings back Python code that runs in a venv in the recycle bin.

Nothing live may point at a binned item, and a binned venv is in no scope of its
organization upstream, so the code could not find its custom libraries. The venv comes
back first. Code whose venv was purged has no venv any more (SET_NULL) and comes back
in the default environment.
"""

import uuid
from functools import reduce
from operator import or_

from django.db.models import Model, Q
from proxies.sandbox.errors import VenvInRecycleBinError
from proxies.sandbox.models import SandboxVenvBinding
from proxies.sandbox.services import VenvService
from tables.models import GraphVersion, PythonCode
from tables.services.secrets.python_code_sites import PYTHON_CODE_SITES


def assert_code_venvs_live(root: Model, batch: uuid.UUID) -> None:
    """Refuse a restore of `root` whose batch holds code that runs in a binned venv.

    Raises:
        VenvInRecycleBinError: Some code the restore brings back runs in a binned venv.
            Rendered as 409, naming the venv.
    """
    # A version binned with its flow shares the flow's batch, but restoring it brings
    # back only the version: no code.
    if isinstance(root, GraphVersion):
        return
    in_batch = reduce(
        or_,
        (
            Q(
                pk__in=site.model.all_objects.filter(soft_delete_batch=batch, active=False).values(
                    f"{site.code_field}_id"
                )
            )
            for site in PYTHON_CODE_SITES
        ),
    )
    venv_id = (
        PythonCode.objects.filter(in_batch, venv__active=False)
        .values_list("venv_id", flat=True)
        .first()
    )
    if venv_id is None:
        return
    name = VenvService().names_of(SandboxVenvBinding.all_objects.filter(pk=venv_id)).get(venv_id)
    raise VenvInRecycleBinError(f"Restore the virtual environment '{name}' first.")
