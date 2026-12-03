from django.conf import settings
from django.db import models
from rbac.models.org_scoped import OrgScopedModel


class OrganizationModelPolicy(OrgScopedModel):
    """Per-organization row listing the catalog LLM and embedding models the organization may use.

    A superadmin sets the granted lists and the custom-models switch; the organization sets the
    enabled lists. A list is `None` (unrestricted) or a list of
    `{"provider": <canonical catalog provider name>, "model": <catalog model name>}` entries;
    an empty list allows no catalog model of that kind. A missing row means unrestricted with
    custom models allowed.
    """

    granted_llm_models = models.JSONField(null=True, blank=True, default=None)
    granted_embedding_models = models.JSONField(null=True, blank=True, default=None)
    enabled_llm_models = models.JSONField(null=True, blank=True, default=None)
    enabled_embedding_models = models.JSONField(null=True, blank=True, default=None)
    custom_models_allowed = models.BooleanField(default=True)
    # Not auto_now: the writer stamps it together with updated_by, so both describe the same change.
    updated_at = models.DateTimeField(null=True, blank=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta(OrgScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["org"], name="unique_organizationmodelpolicy_per_org"),
        ]

    @classmethod
    def for_org(cls, org_id: int) -> "OrganizationModelPolicy | None":
        """Return the organization's policy row, or `None` when it has none; never creates one."""
        return cls.objects.filter(org_id=org_id).first()

    def __str__(self):
        return "Organization Model Policy"
