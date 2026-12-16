"""Resolve an organization's default LLM configs, reading them only when first asked."""

from collections.abc import Iterable
from functools import cached_property

from ai_models.default_model_config import DefaultModelRole
from ai_models.models import DefaultModels, LLMConfig


class OrgDefaultModelResolver:
    """Hand out one organization's default LLM config of a role.

    The organization's `DefaultModels` row is read on the first `config_for` call, once,
    with the config of each role in `roles` joined to its model and provider; a resolver
    never asked costs no query. Build one per run (or per reply) so a changed default
    applies to the next run, never one per process.

    Only `roles` are joined: asking for another role still works, at the cost of one
    query for its config.
    """

    def __init__(self, org_id: int | None, roles: Iterable[DefaultModelRole]) -> None:
        self.org_id = org_id
        self._roles = tuple(roles)

    def config_for(self, role: DefaultModelRole, *, org_id: int | None) -> LLMConfig | None:
        """Return the default of `role` an entity of organization `org_id` runs on.

        Args:
            role: The role of the default, e.g. `DefaultModelRole.AGENT`.
            org_id: The organization the entity belongs to. An entity of another
                organization than the resolver's never takes its default: the result is
                None, as when the organization has no default of `role`.
        """
        if org_id != self.org_id or self._default_models is None:
            return None
        return getattr(self._default_models, role)

    @cached_property
    def _default_models(self) -> DefaultModels | None:
        return (
            DefaultModels.objects.select_related(
                *(f"{role}__model__llm_provider" for role in self._roles)
            )
            .filter(org_id=self.org_id)
            .first()
        )
