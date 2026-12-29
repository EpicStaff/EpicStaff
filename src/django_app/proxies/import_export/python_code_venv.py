"""The venv a python code entry runs in, as an export writes it and an import maps it.

Called by every strategy whose entity owns python code (python code tools and the python,
webhook trigger and classification decision table nodes).
"""

from import_export.enums import EntityType
from import_export.id_mapper import IDMapper

from proxies.sandbox.models import SandboxVenvBinding


def python_code_venv_ids(*python_codes, org_id: int | None = None) -> set[int]:
    """The environments `python_codes` run in; empty for code on the default one.

    `None` entries are skipped, so a node whose pre/post code is unset can be passed
    straight in. With an `org_id` a binding is dropped unless it is that org's: rows
    reachable from an org's own entity can point at another tenant's environment (a
    built-in tool is one row shared by every organization), and the export must not
    carry its name or library list.
    """
    venv_ids = {
        python_code.venv_id
        for python_code in python_codes
        if python_code is not None and python_code.venv_id
    }
    if not venv_ids or org_id is None:
        return venv_ids
    return set(
        SandboxVenvBinding.objects.filter(pk__in=venv_ids, org_id=org_id).values_list(
            "pk", flat=True
        )
    )


def remap_python_code_venv(python_code_data: dict | None, id_mapper: IDMapper) -> dict | None:
    """Point exported python code at this system's venv binding, not the source's.

    The file carries the exporting system's binding pk, which means nothing here and
    could name another organization's environment -- the column is a real foreign key,
    so the database would accept it. Only an id the file also declares under `Venv`
    resolves, which leaves nothing else the code can be pointed at.

    Raises:
        ValueError: The code names a venv the file does not carry.
    """
    if not python_code_data or not python_code_data.get("venv"):
        return python_code_data
    return {
        **python_code_data,
        "venv": id_mapper.get(EntityType.VENV, python_code_data["venv"]),
    }
