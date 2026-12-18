"""Read and change an organization's model allowlist from the admin surface."""

from typing import Any

from django.db import transaction
from django.utils import timezone
from loguru import logger
from rbac.authorship import resolve_author
from rbac.exceptions import OrganizationNotFoundError
from rbac.governance.cross_org_base import CrossOrgResourceService
from rbac.models import Organization
from rbac.models.enums import Permission, ResourceType
from rbac.validation.base import BaseRBACValidator, FieldError
from rest_framework.settings import api_settings
from src.shared.models import UserAction
from user_audit.context import mark_request_handled
from user_audit.recorder import record_user_action

from ai_models.domain.specs import ModelKind
from ai_models.models import OrganizationModelPolicy
from ai_models.repository import CatalogRepository
from ai_models.services.model_access import LIST_FIELD

_SWITCH_FIELDS = ("custom_models_allowed", "system_one_llm_allowed")
_POLICY_FIELDS = (*LIST_FIELD.values(), *_SWITCH_FIELDS)


class OrganizationModelPolicyService(CrossOrgResourceService, BaseRBACValidator):
    """Read and change which catalog models an organization may use.

    Authorized like `OrganizationRetentionService`: the ORGANIZATIONS bits in the target
    organization; an organization the actor cannot see raises OrganizationNotFoundError
    (404), a visible one without the bit raises PermissionDenied (403). A missing policy
    row reads as unrestricted with both switches on and is created on the first write.
    A refused PATCH raises one FormValidationError naming each rejected field once; a
    submitted entry is never echoed back.
    """

    rbac_resource_type = ResourceType.ORGANIZATIONS
    not_found_exception = OrganizationNotFoundError

    def __init__(self, repository: CatalogRepository | None = None) -> None:
        self._repository = repository or CatalogRepository.default()

    def get_policy(self, actor, org_id: int) -> OrganizationModelPolicy:
        """Return the organization's policy, or an unsaved default one when it has no row.

        Raises:
            OrganizationNotFoundError: The organization does not exist (only a superadmin
                skips the resolver's lookup, so only their request can name one).
        """
        self._authorize(actor, org_id, Permission.READ)
        policy = (
            OrganizationModelPolicy.objects.select_related("updated_by")
            .filter(org_id=org_id)
            .first()
        )
        if policy is not None:
            return policy
        self._organization(org_id)
        return OrganizationModelPolicy(org_id=org_id)

    @transaction.atomic
    def update_policy(self, actor, org_id: int, data: Any) -> OrganizationModelPolicy:
        """Validate and store the sent fields, and stamp `actor` as the last editor.

        Anyone with ORGANIZATIONS.UPDATE in the organization (or a superadmin) may write
        every field. Each entry is stored under the catalog's canonical provider and model
        name, once.

        Args:
            data: The raw PATCH body; unsent fields are left unchanged.

        Raises:
            OrganizationNotFoundError: The organization does not exist or is not visible.
            FormValidationError: No policy field was sent, a value has the wrong shape, or
                an entry is not in the catalog.
        """
        self._authorize(actor, org_id, Permission.UPDATE)
        values = self._validated_values(self._sent_fields(data))
        organization = self._organization(org_id)
        # The row lock keeps a concurrent edit from interleaving with the change check below.
        policy, _ = OrganizationModelPolicy.objects.select_for_update().get_or_create(
            org_id=org_id, defaults={"created_by": resolve_author(actor)}
        )

        changed = any(getattr(policy, field) != value for field, value in values.items())
        for field, value in values.items():
            setattr(policy, field, value)
        policy.updated_at = timezone.now()
        policy.updated_by = actor
        policy.save(update_fields=[*values, "updated_at", "updated_by"])
        logger.info(
            "Organization model policy updated org_id={} actor_id={} fields={}",
            org_id,
            actor.pk,
            sorted(values),
        )
        if changed:
            record_user_action(action=UserAction.UPDATED, org_id=org_id, target=organization)
        else:
            mark_request_handled()
        return policy

    def selectable_models(self, actor, org_id: int, kind: ModelKind) -> list[dict]:
        """Return every catalog model of `kind`, grouped by provider, for the allowed-models editor.

        Deprecated models are included, so a listed entry whose model was deprecated later
        is still shown and survives the editor's save. Each item is
        `{"provider", "label", "models"}`; a provider with no model is left out.
        """
        self._authorize(actor, org_id, Permission.READ)
        self._organization(org_id)
        selectable = []
        for provider in self._repository.providers(kind, include_deprecated=True):
            names = [
                model.name
                for model in self._repository.models(kind, provider.name, include_deprecated=True)
            ]
            if names:
                selectable.append(
                    {"provider": provider.name, "label": provider.label, "models": names}
                )
        return selectable

    def catalog_counts(self) -> dict[str, int]:
        """Return how many models the catalog holds per kind, as `selectable_models` lists them."""
        return {
            str(kind): sum(
                len(self._repository.models(kind, provider.name, include_deprecated=True))
                for provider in self._repository.providers(kind, include_deprecated=True)
            )
            for kind in LIST_FIELD
        }

    def _authorize(self, actor, org_id: int, action: Permission) -> None:
        effective = self.resolve_for_write(actor, org_id, action=action)
        self.assert_can(effective, action)

    @staticmethod
    def _organization(org_id: int) -> Organization:
        organization = Organization.objects.filter(pk=org_id).first()
        if organization is None:
            raise OrganizationNotFoundError()
        return organization

    def _sent_fields(self, data: Any) -> dict[str, Any]:
        if not isinstance(data, dict) or not any(field in data for field in _POLICY_FIELDS):
            self._raise_if_any(
                [
                    FieldError(
                        api_settings.NON_FIELD_ERRORS_KEY,
                        f"Send at least one of: {', '.join(_POLICY_FIELDS)}.",
                    )
                ]
            )
        return {field: data[field] for field in _POLICY_FIELDS if field in data}

    def _validated_values(self, sent: dict[str, Any]) -> dict[str, Any]:
        errors: list[FieldError] = []
        values: dict[str, Any] = {}
        for field in _SWITCH_FIELDS:
            if field in sent:
                if isinstance(sent[field], bool):
                    values[field] = sent[field]
                else:
                    errors.append(FieldError(field, "Must be true or false."))
        for kind, field in LIST_FIELD.items():
            if field in sent:
                values[field], field_errors = self._canonical_entries(kind, field, sent[field])
                errors.extend(field_errors)
        self._raise_if_any(errors)
        return values

    def _canonical_entries(
        self, kind: ModelKind, field: str, value: Any
    ) -> tuple[list[dict] | None, list[FieldError]]:
        if value is None:
            return None, []
        if not isinstance(value, list):
            return None, [FieldError(field, "Must be null or a list of {provider, model}.")]
        entries: list[dict] = []
        has_unknown_entry = False
        for entry in value:
            catalog_model = None
            if (
                isinstance(entry, dict)
                and isinstance(entry.get("provider"), str)
                and isinstance(entry.get("model"), str)
            ):
                catalog_model = self._repository.model(kind, entry["provider"], entry["model"])
            if catalog_model is None:
                has_unknown_entry = True
                continue
            canonical = {"provider": catalog_model.provider, "model": catalog_model.name}
            if canonical not in entries:
                entries.append(canonical)
        if not has_unknown_entry:
            return entries, []
        # Once per field: the entry is not echoed, so a repeat would say nothing new.
        return entries, [FieldError(field, f"Not a catalog {kind} model.")]
