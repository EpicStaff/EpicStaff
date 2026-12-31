from rest_framework import serializers
from tables.serializers.utils.soft_delete_fields import ExcludeSoftDeleteFieldsMixin

from tools.models import McpTool


class McpToolImportSerializer(ExcludeSoftDeleteFieldsMixin, serializers.ModelSerializer):
    # `auth` holds a bearer/OAuth secret. write_only keeps it out of
    # `serializer(instance).data`, so it is never included in an export
    # payload. It still accepts a value on import/create so
    # existing create flows are unaffected. The strategy exports the name of the
    # tool's `auth_secret` instead (`LinkedSecretsStrategy`), as for the configs' keys.
    auth = serializers.CharField(write_only=True, required=False, allow_null=True, allow_blank=True)

    class Meta:
        model = McpTool
        exclude = ["labels", "created_by", "auth_secret", "created_at", "updated_at"]
