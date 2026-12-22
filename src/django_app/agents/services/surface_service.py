from __future__ import annotations

from django.core import exceptions as dj_exceptions
from django.db import transaction
from rbac.authorship import resolve_author
from tables.services.secrets.secret_use_service import SecretActor

from agents.exceptions import SurfaceValidationError
from agents.models.agent_models import AgentDefaultSurface, SurfacePlace
from agents.models.surface_models import Surface
from agents.services.surface_content_service import (
    CATALOG_SURFACE_CONTENT,
    SurfaceContentService,
)
from agents.validators.surface_validator import SurfaceValidator


class SurfaceService:
    @staticmethod
    def validate_surface_data(*, instance, org_id, attrs):
        """Validate surface attrs against the model and the shared-only labels rule.

        Mutates `attrs`: a surface that is or becomes owned gets `labels` set to [].

        Raises:
            SurfaceValidationError: The attrs fail model validation, or give labels
                to a surface that has an owner agent.
        """
        SurfaceService._enforce_labels_only_when_shared(
            attrs, current_owner_agent_id=instance.owner_agent_id if instance else None
        )

        if instance is not None:
            candidate = Surface(
                pk=instance.pk,
                org_id=instance.org_id,
                name=instance.name,
                instructions=instance.instructions,
            )
            candidate._state.adding = False
        else:
            candidate = Surface()

        for field_name in (
            "name",
            "instructions",
            "owner_agent",
        ):
            if field_name in attrs:
                setattr(candidate, field_name, attrs[field_name])

        candidate.org_id = org_id

        try:
            candidate.full_clean()
        except dj_exceptions.ValidationError as exc:
            if hasattr(exc, "message_dict"):
                raise SurfaceValidationError(detail=exc.message_dict) from exc
            raise SurfaceValidationError(detail=exc.messages) from exc

        return attrs

    @staticmethod
    @transaction.atomic
    def create_surface(*, org_id, validated_data):
        python_tools_data = validated_data.pop("python_tools", [])
        mcp_tools_data = validated_data.pop("mcp_tools", [])
        storage_items_data = validated_data.pop("storage_items", [])
        knowledge_data = validated_data.pop("knowledge", [])
        labels = validated_data.pop("labels", [])

        surface = Surface.objects.create(org_id=org_id, **validated_data)
        surface.labels.set(labels)

        SurfaceService._sync_python_tools(surface, python_tools_data)
        SurfaceService._sync_mcp_tools(surface, mcp_tools_data)
        SurfaceService._sync_storage_items(surface, storage_items_data)
        SurfaceService._sync_knowledge(surface, knowledge_data)

        return surface

    @staticmethod
    @transaction.atomic
    def update_surface(*, instance, validated_data, partial):
        instance = Surface.objects.select_for_update().get(pk=instance.pk)
        # The owner may have changed since validation; re-check against the locked row
        # so a concurrent owner change is a 400, not a constraint violation.
        SurfaceService._enforce_labels_only_when_shared(
            validated_data, current_owner_agent_id=instance.owner_agent_id
        )

        python_tools_data = validated_data.pop("python_tools", None)
        mcp_tools_data = validated_data.pop("mcp_tools", None)
        storage_items_data = validated_data.pop("storage_items", None)
        knowledge_data = validated_data.pop("knowledge", None)
        labels = validated_data.pop("labels", None)

        scalar_keys = list(validated_data.keys())

        for key, value in validated_data.items():
            setattr(instance, key, value)

        if partial:
            if scalar_keys:
                instance.save(update_fields=scalar_keys)
        else:
            instance.save()

        if labels is not None:
            instance.labels.set(labels)

        if python_tools_data is not None or not partial:
            SurfaceService._sync_python_tools(instance, python_tools_data or [])

        if mcp_tools_data is not None or not partial:
            SurfaceService._sync_mcp_tools(instance, mcp_tools_data or [])

        if storage_items_data is not None or not partial:
            SurfaceService._sync_storage_items(instance, storage_items_data or [])

        if knowledge_data is not None or not partial:
            SurfaceService._sync_knowledge(instance, knowledge_data or [])

        return instance

    @staticmethod
    def clone_surface(source: Surface, *, name: str, owner_agent, user, file_access) -> Surface:
        """Create a copy of `source` named `name` and owned by `owner_agent`, with its content.

        Tools, storage files and knowledge collections are re-linked, not cloned, so
        no code is copied; a storage file keeps only the flags `user` may hand out
        (`file_access`, the copy's `_FileAccessCopy`, which collects what it drops). The
        clone gets no labels: only shared surfaces carry them. The caller picks a free
        `name` and records the last edit.
        """
        clone = Surface.objects.create(
            org_id=source.org_id,
            name=name,
            instructions=source.instructions,
            owner_agent=owner_agent,
            created_by=resolve_author(user),
        )
        SurfaceContentService.copy_content(
            source,
            clone,
            CATALOG_SURFACE_CONTENT,
            org_id=source.org_id,
            actor=SecretActor.for_user(user, source.org_id),
            file_access=file_access.from_source(source.name),
        )
        return clone

    @staticmethod
    def _enforce_labels_only_when_shared(attrs, *, current_owner_agent_id):
        """Allow labels only on shared surfaces; clear them on one that is or becomes owned."""
        if "owner_agent" in attrs:
            owner_agent = attrs["owner_agent"]
        else:
            owner_agent = current_owner_agent_id
        if owner_agent is None:
            return
        if attrs.get("labels"):
            raise SurfaceValidationError(
                detail={"labels": ["Only shared surfaces can have labels."]}
            )
        attrs["labels"] = []

    @staticmethod
    def _sync_python_tools(surface, items):
        SurfaceContentService.sync_python_tools(surface, items, CATALOG_SURFACE_CONTENT)

    @staticmethod
    def _sync_mcp_tools(surface, items):
        SurfaceContentService.sync_mcp_tools(surface, items, CATALOG_SURFACE_CONTENT)

    @staticmethod
    def _sync_storage_items(surface, items):
        SurfaceValidator.validate_storage_items_org(items, surface.org_id)
        SurfaceContentService.sync_storage_items(surface, items, CATALOG_SURFACE_CONTENT)

    @staticmethod
    def _sync_knowledge(surface, items):
        SurfaceContentService.sync_knowledge(surface, items, CATALOG_SURFACE_CONTENT)


class AgentDefinitionSurfaceService:
    @staticmethod
    def get_default_surfaces(agent_definition):
        explicit = list(agent_definition.default_surfaces.all())
        explicit_surface_ids = {ads.surface_id for ads in explicit}
        result = [{"surface": ads.surface_id, "place": ads.place} for ads in explicit]

        for surface in agent_definition.owned_surfaces.all():
            if surface.id not in explicit_surface_ids:
                result.append({"surface": surface.id, "place": SurfacePlace.ALL})

        return result

    @staticmethod
    @transaction.atomic
    def set_default_surfaces(*, agent_definition, items):
        AgentDefaultSurface.objects.filter(agent_definition=agent_definition).delete()

        AgentDefaultSurface.objects.bulk_create(
            [
                AgentDefaultSurface(
                    agent_definition=agent_definition,
                    surface=item["surface"],
                    place=item["place"],
                )
                for item in items
            ]
        )
