from typing import TYPE_CHECKING

from import_export.constants import SECRET_NAMES_KEY
from import_export.enums import EntityType
from import_export.id_mapper import IDMapper, SecretBinder
from proxies.import_export.python_code_venv import remap_python_code_venv

from tables.import_export.serializers.python_code import PythonCodeImportSerializer
from tables.models.label_models import Label

if TYPE_CHECKING:
    from tables.models import PythonCode
    from tables.services.secrets.declaration_binder import SecretBindingOwner


def attach_labels(instance, id_mapper: IDMapper, label_ids: list, scope: str) -> None:
    """Attach previously-exported labels of `scope` to a freshly-imported instance.

    The ids map to labels the LabelStrategy matched or created in the importing org.
    An id with no Label entry in the file, or a label of another scope, is left off:
    both only come from a crafted file.
    """
    new_label_ids = [
        new_id
        for old_id in label_ids
        if (new_id := id_mapper.get_or_none(EntityType.LABEL, old_id)) is not None
    ]
    if new_label_ids:
        instance.labels.add(*Label.objects.filter(id__in=new_label_ids, scope=scope))


def chosen_secret_binder(id_mapper: IDMapper) -> SecretBinder:
    """Return the import's `secret_binder`, refusing an import for which nobody chose one.

    Raises:
        RuntimeError: `id_mapper` has none: the caller forgot to choose one, and going on
            would silently drop the secrets the file names.
    """
    if id_mapper.secret_binder is None:
        raise RuntimeError(
            "IDMapper.secret_binder is not set: give the import a SecretDeclarationBinder, "
            "or NoSecretBinding when the caller re-links the secrets itself."
        )
    return id_mapper.secret_binder


def create_imported_python_code(
    python_code_data: dict, id_mapper: IDMapper, *, owner: "SecretBindingOwner"
) -> "PythonCode":
    """Save one code object of the file and bind it to the secrets it names.

    The one way every import strategy stores a PythonCode, so every code site binds
    alike. The venv is remapped to this system's binding first (see
    `remap_python_code_venv`). The secrets are bound by `id_mapper.secret_binder`: an
    import's `SecretDeclarationBinder`, or `NoSecretBinding` where the caller re-links
    the code's secrets itself (a version restore).

    Raises:
        ValidationError: The code object is invalid.
        ValueError: The code names a venv the file does not carry.
        RuntimeError: Nobody chose the import's `secret_binder` (`chosen_secret_binder`).
    """
    secret_binder = chosen_secret_binder(id_mapper)
    serializer = PythonCodeImportSerializer(
        data=remap_python_code_venv(python_code_data, id_mapper)
    )
    serializer.is_valid(raise_exception=True)
    python_code = serializer.save()
    secret_binder.bind(
        python_code, serializer.validated_data.get(SECRET_NAMES_KEY, []), owner=owner
    )
    return python_code
