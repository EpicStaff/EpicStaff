from django.utils.functional import SimpleLazyObject
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.resolver import PermissionResolver
from rbac.authorship import AuthorSummarySerializerMixin
from rbac.scoping.fields import (
    OrgScopedUniqueTogetherValidator,
    resolve_active_org_id,
)
from rbac.serializers.entity_permission_fields import EntityActionsAllowedSerializerMixin
from rest_framework import serializers
from tables.models import Secret
from tables.serializers.utils.reference_names import _rendered_objects, _shown_id
from tables.services.secrets import secret_service, secret_usage_service

_permission_resolver = PermissionResolver()


def _effective_for(*, context):
    """The requesting user's resolved permissions in the active org."""
    request = context["request"]
    return _permission_resolver.resolve(user=request.user, org_id=resolve_active_org_id(request))


class SecretUsageCountListSerializer(serializers.ListSerializer):
    """Prepares one usage-count map for a list response; nothing else does."""

    def to_representation(self, data):
        org_id = self.context["view"].get_active_org_id()
        effective = _effective_for(context=self.context)
        self.context["usage_counts"] = SimpleLazyObject(
            lambda: secret_usage_service.counts(org_id=org_id, effective=effective)
        )
        return super().to_representation(data)


class SecretSerializer(
    EntityActionsAllowedSerializerMixin, AuthorSummarySerializerMixin, serializers.ModelSerializer
):
    # Write-only and required: this serializer only creates, so there is no "omit to
    # keep the existing one" case. A value changes through SecretValueSerializer.
    value = serializers.CharField(write_only=True)
    usage_count = serializers.SerializerMethodField()

    class Meta:
        model = Secret
        list_serializer_class = SecretUsageCountListSerializer
        fields = [
            "id",
            "name",
            "value",
            "tail",
            "is_placeholder",
            "metadata",
            "org",
            "created_by",
            "created_at",
            "updated_at",
            "usage_count",
        ]
        read_only_fields = [
            "id",
            "tail",
            "is_placeholder",
            "org",
            "created_by",
            "created_at",
            "updated_at",
        ]
        validators = [
            OrgScopedUniqueTogetherValidator(
                queryset=Secret.objects.all(),
                fields=["name"],
                error_field="name",
                message="A secret with this name already exists in this organization.",
            )
        ]

    def create(self, validated_data):
        text = validated_data.pop("value")
        return secret_service.create(text=text, **validated_data)

    def get_usage_count(self, secret) -> dict:
        """Readable and hidden counts of resources referencing this secret."""
        counts = self.context.get("usage_counts")
        if counts is None:
            counts = {
                secret.pk: secret_usage_service.count_for(
                    secret=secret, effective=_effective_for(context=self.context)
                )
            }
        return {
            "readable": counts[secret.pk].readable,
            "hidden": counts[secret.pk].hidden,
        }


class SecretValueSerializer(serializers.Serializer):
    """The new value of an existing secret, validated like the value it was created with.

    The size limit is the encryption's, as on create (SecretTooLargeError).
    """

    value = serializers.CharField(write_only=True)


class SecretNameSerializer(serializers.ModelSerializer):
    """A secret's identity without any part of its value; its id only to a reader who may View it."""

    class Meta:
        model = Secret
        fields = ["id", "name"]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["id"] = _shown_id(
            self,
            kind_for("secret"),
            instance.pk,
            lambda: (secret.pk for secret in _rendered_objects(self) or []),
        )
        return data
