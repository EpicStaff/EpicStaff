from import_export.constants import SECRET_NAMES_KEY
from rest_framework import serializers

from tables.models import PythonCode
from tables.validators.execution_timeout_validator import normalize_imported_execution_timeout
from tables.validators.python_entrypoint_validator import validate_python_entrypoint


class SecretNameField(serializers.CharField):
    """One secret name from an import file: text only, kept exactly as written.

    Not checked as a secret name here: a name the organization cannot hold is reported by
    the import (`SecretDeclarationBinder`, `invalid_name`) and the rest of the file still
    imports. Anything but text is refused, where a plain CharField would turn a number
    into a name.
    """

    def __init__(self, **kwargs):
        super().__init__(allow_blank=True, trim_whitespace=False, **kwargs)

    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail("invalid")
        return super().to_internal_value(data)


class PythonCodeImportSerializer(serializers.ModelSerializer):
    """Python code as it travels in an import/export file.

    Libraries are not here: they belong to the venv, which travels as its own
    `Venv` entry, and the code only names which one it runs in.

    The secrets the code may read travel as `secret_names`, the sorted names of its live,
    non-system secrets: ids mean nothing in another organization and values never leave
    this one. On import the names are only validated here; `save()` stores no binding,
    and the strategy binds the saved code through the import's `SecretDeclarationBinder`.
    """

    # The field's name is SECRET_NAMES_KEY; a declared field cannot take it from a constant.
    secret_names = serializers.ListField(child=SecretNameField(), required=False, write_only=True)

    code = serializers.CharField(allow_blank=True)
    entrypoint = serializers.CharField(
        allow_blank=True, required=False, validators=[validate_python_entrypoint]
    )
    # A plain integer on purpose, not a related field: the value is the exporting
    # system's binding pk, so resolving it against this database would validate --
    # and could import -- another organization's environment. The strategies remap
    # it through the IDMapper before this serializer ever sees a local id.
    venv = serializers.IntegerField(source="venv_id", required=False, allow_null=True)

    class Meta:
        model = PythonCode
        exclude = ["id", "secrets"]

    def validate_execution_timeout(self, value: int) -> int:
        return normalize_imported_execution_timeout(value)

    def to_internal_value(self, data):
        result = super().to_internal_value(data)
        if not result.get("entrypoint"):
            result["entrypoint"] = "main"
        return result

    def to_representation(self, instance: PythonCode) -> dict:
        data = super().to_representation(instance)
        # `secrets` reads through Secret.objects: binned and system secrets stay out.
        data[SECRET_NAMES_KEY] = sorted(instance.secrets.values_list("name", flat=True))
        return data

    def create(self, validated_data: dict) -> PythonCode:
        # Not a column: the import binds the names once the code is saved.
        validated_data.pop(SECRET_NAMES_KEY, None)
        return super().create(validated_data)
