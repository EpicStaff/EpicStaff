from rest_framework import serializers

from tables.models import PythonCode
from tables.validators.execution_timeout_validator import normalize_imported_execution_timeout
from tables.validators.python_entrypoint_validator import validate_python_entrypoint


class PythonCodeImportSerializer(serializers.ModelSerializer):
    """Python code as it travels in an import/export file.

    Libraries are not here: they belong to the venv, which travels as its own
    `Venv` entry, and the code only names which one it runs in.
    """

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
